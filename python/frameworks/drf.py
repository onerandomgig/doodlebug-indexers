"""Django REST framework ViewSets, through a router or `as_view({"get": "list"})`. Used by django.py, which
mounts a router's `urls` where the URL configuration includes them.

`router.register("orders", OrderViewSet)` serves the standard actions the ViewSet has: list and create at
`orders/`, retrieve, update, partial_update and destroy at `orders/{pk}/` (`{slug}` with
`lookup_field = "slug"`), each one the class or its bases in the repository define, or that its base
provides (ModelViewSet all six, ReadOnlyModelViewSet list and retrieve, each mixin its own). An `@action`
adds `orders/{pk}/<url_path>/` (detail) or `orders/<url_path>/`, for the methods it names.
"""
import ast

from frameworks.shared import Made, call_name, function_api
from program import argument, keyword, names_of

ACTIONS = [("list", "GET", False), ("create", "POST", False), ("retrieve", "GET", True), ("update", "PUT", True),
           ("partial_update", "PATCH", True), ("destroy", "DELETE", True)]
PROVIDES = {
    "ModelViewSet": {"list", "create", "retrieve", "update", "partial_update", "destroy"},
    "ReadOnlyModelViewSet": {"list", "retrieve"},
    "ListModelMixin": {"list"}, "CreateModelMixin": {"create"}, "RetrieveModelMixin": {"retrieve"},
    "UpdateModelMixin": {"update", "partial_update"}, "DestroyModelMixin": {"destroy"},
}
STEPS = ["get_queryset", "get_object", "get_serializer_class", "perform_create", "perform_update", "perform_destroy"]


def is_router(dotted):
    return dotted.split(".")[-1].endswith("Router")


class Routers:
    """The repository's routers and what is registered on each."""

    def __init__(self, program):
        self.program = program
        self.made = Made(program, is_router)
        self.registered = {}  # router -> [(file, register call)]
        for file, text in enumerate(program.texts):
            for node in ast.walk(text.tree) if text.tree else []:
                if isinstance(node, ast.Call) and call_name(node) == "register" and isinstance(node.func, ast.Attribute):
                    scope = None
                    router = self.made.held_by(file, scope, node.func.value)
                    if router is not None:
                        self.registered.setdefault(router, []).append((file, node))

    def held_by(self, file, node):
        return self.made.held_by(file, None, node)

    def routes(self, router, prefix):
        program = self.program
        found = []
        trailing = keyword(self.made.calls[router][2], "trailing_slash")
        slash = "" if isinstance(trailing, ast.Constant) and trailing.value is False else "/"
        for file, call in self.registered.get(router, []):
            route = program.string(file, argument(call, 0, "prefix"))
            hit = program.symbols.lookup(program.paths[file], names_of(argument(call, 1, "viewset")) or [])
            if route is None or not hit or hit[0] != "class":
                continue
            base = "/" + (prefix + route).strip("/")
            found += viewset(program, hit[1], base, slash, file, call)
        return found


def lookup_name(program, type_index):
    for name in ("lookup_url_kwarg", "lookup_field"):
        hit = program.symbols.in_class(type_index, [name])
        if hit and hit[0] == "value":
            value = program.string(program.index[hit[1]], hit[2])
            if value:
                return value
    return "pk"


def provided(program, type_index):
    """The standard actions a ViewSet has: its own and those its REST framework bases provide."""
    names = {name.split(".")[-1] for kind, name in program.symbols.ancestry(type_index) if kind == "external"}
    found = set().union(*(PROVIDES.get(n, set()) for n in names))
    for action, _method, _detail in ACTIONS:
        hit = program.symbols.in_class(type_index, [action])
        if hit and hit[0] == "function":
            found.add(action)
    return found


def action_steps(program, type_index, action):
    """The functions an action runs first: its own def, or the hooks a provided action calls."""
    hit = program.symbols.in_class(type_index, [action])
    if hit and hit[0] == "function":
        return [hit[1]]
    steps = []
    for name in STEPS:
        found = program.symbols.in_class(type_index, [name])
        if found and found[0] == "function":
            steps.append(found[1])
    return steps or [program.init_of(type_index)]


def viewset(program, type_index, base, slash, file, call):
    holder = program.top_level(file)
    lookup = "{" + lookup_name(program, type_index) + "}"
    have = provided(program, type_index)
    found = []

    def add(method, path, steps):
        found.append(function_api(program, method, path, steps[0], line=call.lineno, end_line=call.end_lineno,
                                  holder=holder, edges=[[s, call.lineno, "call"] for s in steps]))

    for action, method, detail in ACTIONS:
        if action in have:
            add(method, base + ("/" + lookup if detail else "") + slash, action_steps(program, type_index, action))
    for owner in program.symbols.lineage(type_index):
        for name, fid in program.symbols.methods.get(owner, {}).items():
            decorator = extra_action(program.functions[fid]["node"])
            if decorator is None:
                continue
            detail = keyword(decorator, "detail")
            url_path = program.string(file, keyword(decorator, "url_path")) or name
            methods = program.strings(program.functions[fid]["file"], keyword(decorator, "methods")) or ["get"]
            at = base + ("/" + lookup if isinstance(detail, ast.Constant) and detail.value else "") + "/" + url_path + slash
            for method in methods:
                add(method.upper(), at, [fid])
    return found


def extra_action(node):
    if node is None:
        return None
    return next((d for d in node.decorator_list if isinstance(d, ast.Call) and call_name(d) == "action"), None)


def as_view_actions(program, file, view):
    """`OrderViewSet.as_view({"get": "list", "post": "create"})` as [("GET", "list"), ...], or []."""
    mapping = argument(view, 0, "actions")
    if not isinstance(mapping, ast.Dict):
        return []
    found = []
    for key, value in zip(mapping.keys, mapping.values):
        method, action = program.string(file, key), program.string(file, value)
        if method and action:
            found.append((method.upper(), action))
    return found


def mapped_actions(program, type_index, path, file, call, actions):
    holder = program.top_level(file)
    found = []
    for method, action in actions:
        steps = action_steps(program, type_index, action)
        found.append(function_api(program, method, path, steps[0], line=call.lineno, end_line=call.end_lineno,
                                  holder=holder, edges=[[s, call.lineno, "call"] for s in steps]))
    return found

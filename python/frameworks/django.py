"""Django: the apps (each one a module), the URL configuration's routes, and management commands.

Settings are read from any file's top level: INSTALLED_APPS and lists named like LOCAL_APPS give the apps,
ROOT_URLCONF the first URL configuration. Its `urlpatterns` are followed through `include()`, by module
name, module or list, and through a REST framework router's `urls`, each `path()` and `re_path()` adding
its route in front. Without ROOT_URLCONF, each urls.py nothing includes is a start.

A view is a function (any method, unless `require_http_methods`, `require_GET` or `@api_view` says
which), or a class's `as_view()`: one use case for each of get, post, put, patch and delete the class or
its bases in the repository define. A generic view that defines none, such as a ListAPIView with only
`get_queryset`, serves the methods its base names; its first steps are the hooks it defines.
REST framework ViewSets come from drf.py. A management command, `<app>/management/commands/<name>.py`,
is run by hand or at start-up: it is a Start-up use case named `manage.py <name>`, whose step is `handle`.
An AppConfig's `ready()` runs as Django starts, so it is an entry for atlas/background.py.
"""
import ast
import re
from pathlib import PurePosixPath

from frameworks import drf
from frameworks.shared import HTTP_METHODS, background, call_name, function_api
from program import argument, names_of
from symbols import top_statements

DECORATED_METHODS = {"require_GET": ["GET"], "require_POST": ["POST"], "require_safe": ["GET", "HEAD"]}
# What a generic view serves when it defines no handler of its own, by its base's name.
GENERIC = {
    "TemplateView": ["GET"], "ListView": ["GET"], "DetailView": ["GET"], "RedirectView": ["GET"],
    "ArchiveIndexView": ["GET"], "YearArchiveView": ["GET"], "MonthArchiveView": ["GET"], "DayArchiveView": ["GET"],
    "FormView": ["GET", "POST"], "CreateView": ["GET", "POST"], "UpdateView": ["GET", "POST"],
    "DeleteView": ["GET", "POST"], "LoginView": ["GET", "POST"], "LogoutView": ["POST"],
    "ListAPIView": ["GET"], "RetrieveAPIView": ["GET"], "CreateAPIView": ["POST"], "DestroyAPIView": ["DELETE"],
    "UpdateAPIView": ["PUT", "PATCH"], "ListCreateAPIView": ["GET", "POST"],
    "RetrieveUpdateAPIView": ["GET", "PUT", "PATCH"], "RetrieveDestroyAPIView": ["GET", "DELETE"],
    "RetrieveUpdateDestroyAPIView": ["GET", "PUT", "PATCH", "DELETE"],
}
# Methods a generic view or a ViewSet calls on itself while serving a request.
HOOKS = ["get_queryset", "get_object", "get_serializer_class", "get_serializer", "filter_queryset", "perform_create",
         "perform_update", "perform_destroy", "form_valid", "form_invalid", "get_context_data", "get_success_url",
         "get_form_class", "get_template_names", "dispatch"]


# ---------- settings ----------

def setting(program, name):
    """Every top-level value a setting is given, in any file, as (file, node)."""
    found = []
    for file, text in enumerate(program.texts):
        if text.tree is None:
            continue
        for node in top_statements(text.tree.body):
            if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)) and node.value is not None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if any(isinstance(t, ast.Name) and (t.id == name or name == "*_APPS" and t.id.endswith("_APPS")
                                                    or name == "*_APPS" and t.id == "INSTALLED_APPS") for t in targets):
                    found.append((file, node.value))
    return found


def app_packages(program):
    """The dotted packages of the repository's own installed apps: "shop.orders" for "shop.orders.apps.OrdersConfig"."""
    files = program.symbols.files
    found = []
    for _file, value in setting(program, "*_APPS"):
        for node in ast.walk(value):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                parts = node.value.split(".")
                while parts and ".".join(parts) not in files:
                    parts.pop()
                if parts and files[".".join(parts)].endswith("__init__.py") and ".".join(parts) not in found:
                    found.append(".".join(parts))
                elif parts and ".".join(parts[:-1]) in files and parts[-1] == "apps":
                    found.append(".".join(parts[:-1]))
    return found


def app_folders(program):
    """The folders of the repository's own Django apps, which are modules."""
    files = program.symbols.files
    return [str(PurePosixPath(files[p]).parent) for p in app_packages(program)]


# ---------- URL configurations ----------

def route_text(program, file, node):
    """A route as written: a string, or an f-string such as f"{prefix}admin/", where each part found as a
    string is read and a part only known when the program runs (a prefix from settings) counts as empty. A
    route that is only such a name, path(prefix, include(...)), is that empty prefix too."""
    if isinstance(node, ast.JoinedStr):
        parts = []
        for part in node.values:
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                parts.append(part.value)
            elif isinstance(part, ast.FormattedValue):
                parts.append(program.string(file, part.value) or "")
        return "".join(parts)
    found = program.string(file, node)
    if found is None and isinstance(node, (ast.Name, ast.Attribute)):
        return ""
    return found


def django_path(route, regex):
    """A route as written in `path()` (`<int:pk>/`) or `re_path()` (`^(?P<pk>\\d+)/$`), with {pk} for parameters."""
    if regex:
        route = route.lstrip("^").rstrip("$")
        route = re.sub(r"\(\?P<(\w+)>[^)]*\)", r"{\1}", route)
        route = route.replace("\\.", ".").replace("/?", "/").replace("\\/", "/")
        return re.sub(r"[\\^$?*+]", "", route)
    return re.sub(r"<(?:[^:<>]+:)?(\w+)>", r"{\1}", route)


class Routes:
    def __init__(self, program):
        self.program = program
        self.routers = drf.Routers(program)
        self.found = []
        self.visited = set()

    def configuration(self, file, prefix, depth=0):
        """The routes of a URL configuration file, under `prefix`."""
        if depth > 12 or (file, prefix) in self.visited:
            return
        self.visited.add((file, prefix))
        for node in pattern_values(self.program, file):
            self.patterns(file, node, prefix, depth)

    def patterns(self, file, node, prefix, depth):
        """A value that holds patterns: a list, a sum of lists, a name for one, or a router's `urls`."""
        program = self.program
        if isinstance(node, (ast.List, ast.Tuple)):
            for item in node.elts:
                if isinstance(item, ast.Starred):
                    self.patterns(file, item.value, prefix, depth)
                elif isinstance(item, ast.Call):
                    self.pattern(file, item, prefix, depth)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            self.patterns(file, node.left, prefix, depth)
            self.patterns(file, node.right, prefix, depth)
        elif isinstance(node, ast.Attribute) and node.attr == "urls":
            router = self.routers.held_by(file, node.value)
            if router is not None:
                self.found += self.routers.routes(router, prefix)
        elif names_of(node):
            hit = program.symbols.lookup(program.paths[file], names_of(node))
            if hit and hit[0] == "value":
                self.patterns(program.index[hit[1]], hit[2], prefix, depth + 1)
            elif hit and hit[0] == "module":
                self.configuration(program.index[hit[1]], prefix, depth + 1)

    def pattern(self, file, call, prefix, depth):
        name = call_name(call)
        if name not in ("path", "re_path", "url"):
            return
        program = self.program
        route = route_text(program, file, argument(call, 0, "route"))
        view = argument(call, 1, "view")
        if route is None or view is None:
            return
        path = prefix + django_path(route, name != "path")
        if isinstance(view, ast.Call) and call_name(view) == "include":
            self.include(file, argument(view, 0), path, depth)
        elif isinstance(view, ast.Call) and call_name(view) == "as_view" and isinstance(view.func, ast.Attribute):
            hit = program.symbols.lookup(program.paths[file], names_of(view.func.value) or [])
            if hit and hit[0] == "class":
                self.found += class_view(program, hit[1], "/" + path, file, call)
                actions = drf.as_view_actions(program, file, view)
                if actions:
                    self.found += drf.mapped_actions(program, hit[1], "/" + path, file, call, actions)
        else:
            hit = program.symbols.lookup(program.paths[file], names_of(view) or [])
            if hit and hit[0] == "function":
                for method in view_methods(program, hit[1]):
                    self.found.append(function_api(
                        program, method, "/" + path, hit[1], line=call.lineno, end_line=call.end_lineno,
                        holder=program.top_level(file), edges=[[hit[1], call.lineno, "reference"]]))

    def include(self, file, target, prefix, depth):
        program = self.program
        if isinstance(target, ast.Tuple) and target.elts:  # include(("app.urls", "namespace"))
            target = target.elts[0]
        module = program.string(file, target) if not isinstance(target, (ast.List, ast.Attribute)) else None
        if module is not None:
            if module in program.symbols.files:
                self.configuration(program.index[program.symbols.files[module]], prefix, depth + 1)
            return
        self.patterns(file, target, prefix, depth + 1)


def pattern_values(program, file):
    """What a URL configuration's `urlpatterns` is given, in order: `urlpatterns = [...]`, `+= [...]`,
    `.extend([...])`. A call that wraps the list, `urlpatterns = wrap(urlpatterns)`, adds nothing."""
    text = program.texts[file]
    found = []
    for node in top_statements(text.tree.body if text.tree else []):
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Name) and t.id == "urlpatterns" for t in targets) and not isinstance(node.value, ast.Call):
                found.append(node.value)
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and call_name(node.value) in ("extend", "append") \
                and names_of(node.value.func) == ["urlpatterns", call_name(node.value)] and node.value.args:
            arg = node.value.args[0]
            found.append(arg if call_name(node.value) == "extend" else ast.List(elts=[arg]))
    return found


def view_methods(program, fid):
    """The methods a function view answers: from its decorators, or every one."""
    node = program.functions[fid]["node"]
    for decorator in node.decorator_list:
        name = call_name(decorator) if isinstance(decorator, ast.Call) else getattr(decorator, "id", getattr(decorator, "attr", ""))
        if name in DECORATED_METHODS:
            return DECORATED_METHODS[name]
        if name in ("require_http_methods", "api_view") and isinstance(decorator, ast.Call):
            methods = program.strings(program.functions[fid]["file"], argument(decorator, 0, "http_method_names"))
            return [m.upper() for m in methods] or ["GET"]
    return ["ANY"]


def hooks(program, type_index):
    """The repository's methods a generic view runs while serving a request."""
    found = []
    for name in HOOKS:
        hit = program.symbols.in_class(type_index, [name])
        if hit and hit[0] == "function":
            found.append(hit[1])
    return found


def class_view(program, type_index, path, file, call):
    """The use cases of a class-based view: one per handler method it has, or per method its generic base serves."""
    apis = []
    holder = program.top_level(file)
    for method in HTTP_METHODS:
        hit = program.symbols.in_class(type_index, [method])
        if hit and hit[0] == "function":
            apis.append(function_api(program, method.upper(), path, hit[1], line=call.lineno, end_line=call.end_lineno,
                                     holder=holder, edges=[[hit[1], call.lineno, "call"]]))
    if apis:
        return apis
    bases = {name.split(".")[-1] for kind, name in program.symbols.ancestry(type_index) if kind == "external"}
    methods = next((GENERIC[b] for b in bases if b in GENERIC), [])
    steps = hooks(program, type_index) or [program.init_of(type_index)]
    for method in methods:
        apis.append(function_api(program, method, path, steps[0], line=call.lineno, end_line=call.end_lineno,
                                 holder=holder, edges=[[s, call.lineno, "call"] for s in steps]))
    return apis


def find_routes(program):
    routes = Routes(program)
    starts = [program.string(f, value) for f, value in setting(program, "ROOT_URLCONF")]
    starts = [program.index[program.symbols.files[s]] for s in starts if s in program.symbols.files]
    if not starts:
        confs = [i for i, p in enumerate(program.paths) if PurePosixPath(p).name == "urls.py"]
        included = set()
        for file in confs:  # a urls.py another one includes by name is not a start
            for node in ast.walk(program.texts[file].tree or ast.Module(body=[])):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in program.symbols.files:
                    included.add(program.index[program.symbols.files[node.value]])
        starts = [f for f in confs if f not in included]
    for file in starts:
        routes.configuration(file, "")
    return routes.found


# ---------- management commands and start-up ----------

def commands(program):
    found = []
    for file, path in enumerate(program.paths):
        parts = PurePosixPath(path).parts
        if len(parts) < 3 or parts[-3:-1] != ("management", "commands") or parts[-1].startswith("_"):
            continue
        command = next((t for t, record in enumerate(program.types) if record["file"] == file
                        and record["name"] == "Command" and record["parent"] is None), None)
        handle = program.symbols.in_class(command, ["handle"]) if command is not None else None
        if handle and handle[0] == "function":
            found.append(background(program, handle[1], "Start-up", "manage.py " + parts[-1][:-3]))
    return found


def mark_ready(program):
    """AppConfig.ready() runs as Django starts."""
    for t, record in enumerate(program.types):
        if any(name.endswith("AppConfig") for kind, name in program.symbols.ancestry(t) if kind == "external"):
            hit = program.symbols.methods.get(t, {}).get("ready")
            if hit is not None:
                program.functions[hit].update(entry=True, layer="Wiring")


def find(program):
    mark_ready(program)
    return find_routes(program) + commands(program)


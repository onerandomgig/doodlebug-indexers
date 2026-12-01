"""Flask: `@app.route("/x", methods=["GET", "POST"])`, `@bp.get("/x")` and the like on an app made by
`Flask()` or a blueprint made by `Blueprint(name, __name__, url_prefix="/blog")`, also inside an app
factory such as `create_app()`, and `app.add_url_rule("/x", view_func=view)`, a MethodView's
`as_view()` included. A blueprint registered with `app.register_blueprint(bp, url_prefix=...)` serves
under that prefix (which replaces its own) and those on the way to the app. A route with no `methods`
answers GET. `<int:id>` is written `{id}`.
"""
import ast

from frameworks.shared import HTTP_METHODS, Made, angle_params, call_name, calls_in, function_api, is_from, joined, scopes
from frameworks.fastapi import decorated_routes, mounts
from program import argument, keyword, names_of

SHORTCUTS = {"get", "post", "put", "patch", "delete"}


def find(program):
    made = Made(program, is_from("flask", "Flask", "Blueprint"))
    if not made.calls:
        return []

    def own_prefix(router):
        file, _scope, call, _maker = made.calls[router]
        return program.string(file, keyword(call, "url_prefix")) or ""

    def methods(name, decorator, file):
        if name == "route":
            return [m.upper() for m in program.strings(file, keyword(decorator, "methods"))] or ["GET"]
        return [name.upper()]

    prefixes = mounts(program, made, "register_blueprint", "url_prefix", own_prefix, replaces=True)

    def path_of(prefix, route):
        return angle_params(joined(prefix, route))

    found = decorated_routes(program, made, SHORTCUTS | {"route"}, "rule", methods, path_of, prefixes)
    return found + url_rules(program, made, prefixes, path_of)


def url_rules(program, made, prefixes, path_of):
    """`app.add_url_rule(rule, endpoint, view_func, methods=...)`."""
    found = []
    for file, scope, statements in scopes(program):
        for call in calls_in(statements):
            if call_name(call) != "add_url_rule" or not isinstance(call.func, ast.Attribute):
                continue
            router = made.held_by(file, scope, call.func.value)
            rule = program.string(file, argument(call, 0, "rule"))
            view = argument(call, 2, "view_func")
            if router is None or rule is None or view is None:
                continue
            holder = scope if scope is not None else program.top_level(file)
            steps = view_steps(program, file, scope, view, program.strings(file, keyword(call, "methods")))
            for prefix in prefixes(router):
                for method, fid in steps:
                    found.append(function_api(program, method, path_of(prefix, rule), fid, line=call.lineno,
                                              end_line=call.end_lineno, holder=holder,
                                              edges=[[fid, call.lineno, "reference"]]))
    return found


def view_steps(program, file, scope, view, methods):
    """(method, function) pairs for a view function, or a MethodView's handlers through `as_view()`."""
    if isinstance(view, ast.Call) and call_name(view) == "as_view" and isinstance(view.func, ast.Attribute):
        names = names_of(view.func.value) or []
        hit = program.symbols.in_function(scope, names) if scope is not None else program.symbols.lookup(program.paths[file], names)
        if hit and hit[0] == "class":
            found = []
            for method in HTTP_METHODS:
                handler = program.symbols.in_class(hit[1], [method])
                if handler and handler[0] == "function":
                    found.append((method.upper(), handler[1]))
            return found
        return []
    names = names_of(view) or []
    hit = program.symbols.in_function(scope, names) if scope is not None else program.symbols.lookup(program.paths[file], names)
    if hit and hit[0] == "function":
        return [(m.upper(), hit[1]) for m in methods or ["GET"]]
    return []

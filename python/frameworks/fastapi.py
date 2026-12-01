"""FastAPI: `@app.get("/items/{id}")` and the like on an app made by `FastAPI()` or a router made by
`APIRouter(prefix="/items")`, and `@app.api_route(path, methods=[...])`. A router included with
`app.include_router(router, prefix="/api")` serves under the prefixes on the way to the app. A path or
prefix is what the code says: a string, a constant, or a settings attribute such as
`settings.API_V1_STR` whose class gives it a default. An include whose prefix is worked out at run time
adds nothing. The use case's first step is the decorated function, which FastAPI calls.
"""
import ast

from frameworks.shared import Made, call_name, calls_in, function_api, is_from, scopes
from program import argument, keyword

METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


def mounts(program, made, method_name, prefix_keyword, own_prefix, replaces=False):
    """Each router's prefixes, from the routers it is included in: router id -> [full prefix]. With `replaces`,
    a prefix given where it is included takes the place of the router's own (as Flask's url_prefix does)."""
    parents = {}  # child -> [(parent, prefix)]
    for file, scope, statements in scopes(program):
        for call in calls_in(statements):
            if call_name(call) != method_name or not isinstance(call.func, ast.Attribute) or not call.args:
                continue
            parent = made.held_by(file, scope, call.func.value)
            child = made.held_by(file, scope, call.args[0])
            if parent is not None and child is not None:
                parents.setdefault(child, []).append((parent, program.string(file, keyword(call, prefix_keyword)) or ""))

    def prefixes(router, seen=()):
        own = own_prefix(router)
        if router in seen or len(seen) > 8 or router not in parents:
            return [own]
        return [base + (prefix if replaces and prefix else prefix + own)
                for parent, prefix in parents[router] for base in prefixes(parent, seen + (router,))]

    return prefixes


def decorated_routes(program, made, route_names, path_keyword, default_methods, path_of, prefixes):
    """Functions decorated with a route on a made app or router, as use cases."""
    found = []
    for fid, f in enumerate(program.functions):
        node = f["node"]
        if node is None:
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
                continue
            name = call_name(decorator)
            if name not in route_names:
                continue
            router = made.held_by(f["file"], f["outer"], decorator.func.value)
            route = program.string(f["file"], argument(decorator, 0, path_keyword))
            if router is None or route is None:
                continue
            methods = default_methods(name, decorator, f["file"])
            for prefix in prefixes(router):
                for method in methods:
                    found.append(function_api(program, method, path_of(prefix, route), fid))
    return found


def find(program):
    made = Made(program, is_from("fastapi", "FastAPI", "APIRouter"))
    if not made.calls:
        return []

    def own_prefix(router):
        file, _scope, call, _maker = made.calls[router]
        return program.string(file, keyword(call, "prefix")) or ""

    def methods(name, decorator, file):
        if name == "api_route":
            return [m.upper() for m in program.strings(file, keyword(decorator, "methods"))] or ["GET"]
        return [name.upper()]

    prefixes = mounts(program, made, "include_router", "prefix", own_prefix)
    return decorated_routes(program, made, METHODS | {"api_route"}, "path", methods,
                            lambda prefix, route: (prefix + route) or "/", prefixes)

"""Routes registered by calling a method on an app or router, as Express, Fastify, Hono and Koa do, and the
paths the routers are mounted under. The adapters say which package makes their apps and which calls
register a route; this finds the calls and their mounts.

A call counts when what it is made on comes from the adapter's package: made by `express()`, `Router()`,
`Fastify()` or `new Hono()`, or a parameter typed as one, or the instance a Fastify plugin is given. A router
mounted under a path, `app.use("/api", router)`, `app.route("/api", sub)` or
`app.register(plugin, { prefix: "/api" })`, adds that path in front of its routes.

A path is what the checker knows of the argument: a string, or a constant whose type is one string.
A path worked out at run time is not known, and that route is left out.
"""
from collections import defaultdict

from frameworks.shared import api_for, colon_params, joined

METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "all"}
MOUNTS = ("use", "route", "register")


def package_of(origin):
    """The package an import names: "hono" for "hono/cors", "@koa/router" for itself."""
    parts = origin.split("/")
    return "/".join(parts[:2]) if origin.startswith("@") else parts[0]


def receiver_key(receiver):
    """Who routes are registered on: a variable's declaration, or parameter n of function f."""
    parameter = receiver.get("parameter")
    if parameter and parameter.get("fn") is not None:
        return ("parameter", parameter["fn"], parameter["index"])
    return ("variable", receiver["id"])


def paths_of(site):
    return [a["path"] for a in site["args"] if a.get("path") is not None]


def method_routes(site):
    """`app.get("/x", h)`, and `router.route("/x").get(h)` with the path on the chain: [(method, path)] or []."""
    method, receiver, paths = site["method"], site["receiver"], paths_of(site)
    if method not in METHODS:
        return []
    verb = method.upper() if method != "all" else "ANY"
    if receiver.get("routePath") is not None and not paths:
        return [(verb, receiver["routePath"])]
    return [(verb, paths[0])] if paths else []


def find_routes(routes, functions, files, packages, registered, mounted_by=("receiver",), own_prefix=None):
    """The operations registered on apps and routers that `packages` make. `registered(site)` gives the
    (method, path) pairs one call registers. `mounted_by` names the arguments that hand a router over, and
    `own_prefix(receiver)` the path a router puts in front of everything under it, as Koa's prefix does."""
    receivers = set()  # keys of receivers made by the framework
    for site in routes:
        origin = site["receiver"]["origin"]
        if origin is not None and package_of(origin) in packages:
            receivers.add(receiver_key(site["receiver"]))
    # A Fastify plugin registered on a framework receiver is given one as its first parameter.
    mounts = defaultdict(list)  # child receiver key -> [(parent receiver key, prefix)]
    for site in routes:
        parent = receiver_key(site["receiver"])
        if parent not in receivers or site["method"] not in MOUNTS:
            continue
        args = site["args"]
        prefix = next((a["path"] for a in args if a.get("path") is not None), "")
        prefix = next((a["options"].get("prefix") for a in args if isinstance(a.get("options", {}).get("prefix"), str)), prefix)
        if own_prefix and own_prefix(site["receiver"]):
            prefix = joined(own_prefix(site["receiver"]), prefix)
        for arg in args:
            handed = next((arg[key] for key in mounted_by if arg.get(key)), None)
            if handed:
                mounts[("variable", handed)].append((parent, prefix))
            elif arg.get("fn") is not None and site["method"] == "register":
                child = ("parameter", arg["fn"], 0)
                receivers.add(child)
                mounts[child].append((parent, prefix))
            elif arg.get("returnedBy") is not None:
                # `app.use("/api", makeRouter())`: the routers made inside makeRouter.
                for other in routes:
                    if other["holder"] == arg["returnedBy"]:
                        mounts[receiver_key(other["receiver"])].append((parent, prefix))

    def prefixes(key, seen=()):
        if key in seen or len(seen) > 6 or not mounts.get(key):
            return [""]
        return [joined(base, prefix) for parent, prefix in mounts[key] for base in prefixes(parent, seen + (key,))]

    operations = []
    for site in routes:
        key = receiver_key(site["receiver"])
        if key not in receivers and key not in mounts:
            continue
        for method, path in registered(site):
            for base in prefixes(key):
                full = colon_params(joined(base, path)) if path != "*" else joined(base, "*")
                operations.append(api_for(method, full, site, functions, files))
    return operations

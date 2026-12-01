"""Koa with `@koa/router` (or `koa-router`): `router.get("/x", handler)` and the rest, also named,
`router.get("name", "/x", handler)`, under the router's own prefix, `new Router({ prefix: "/api" })`, and the
path it is mounted at with `parent.use("/x", router.routes())`, after the parent's own prefix."""
from frameworks.routers import METHODS, find_routes, paths_of
from frameworks.shared import joined

PACKAGES = {"@koa/router", "koa-router"}


def registered(site):
    method, paths = site["method"], paths_of(site)
    if method not in METHODS or not paths:
        return []
    path = paths[1] if len(paths) >= 2 else paths[0]  # a named route gives its name first
    return [(method.upper() if method != "all" else "ANY", joined(own_prefix(site["receiver"]), path))]


def own_prefix(receiver):
    return receiver.get("prefix") or ""


def find(extracted, functions, files, modules):
    return find_routes(extracted["routes"], functions, files, PACKAGES, registered, mounted_by=("receiver", "routesOf"),
                       own_prefix=own_prefix)

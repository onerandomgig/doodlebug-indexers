"""Hono: `app.get("/x", handler)` and `app.on("GET", "/x", handler)` on an app made by `new Hono()`, under the
path a sub-app is mounted at with `app.route("/api", sub)`."""
from frameworks.routers import find_routes, method_routes, paths_of

PACKAGES = {"hono"}


def registered(site):
    paths = paths_of(site)
    if site["method"] == "on" and len(paths) >= 2:
        return [(paths[0].upper(), paths[1])]
    return method_routes(site)


def find(extracted, functions, files, modules):
    return find_routes(extracted["routes"], functions, files, PACKAGES, registered)

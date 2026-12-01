"""Fastify: `fastify.get("/x", handler)` and `fastify.route({ method, url, handler })` on an instance made by
`Fastify()` or given to a plugin, under the prefix the plugin is registered with,
`app.register(plugin, { prefix: "/api" })`."""
from frameworks.routers import find_routes, method_routes

PACKAGES = {"fastify"}


def registered(site):
    if site["method"] != "route":
        return method_routes(site)
    options = next((a["options"] for a in site["args"] if a.get("options")), None)
    if not options or not isinstance(options.get("url") or options.get("path"), str):
        return []
    methods = options.get("method")
    methods = methods if isinstance(methods, list) else [methods]
    return [(m.upper(), options.get("url") or options["path"]) for m in methods if isinstance(m, str)]


def find(extracted, functions, files, modules):
    return find_routes(extracted["routes"], functions, files, PACKAGES, registered)

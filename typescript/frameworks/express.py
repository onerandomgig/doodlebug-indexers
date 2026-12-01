"""Express: `app.get("/x", handler)`, `router.route("/x").post(handler)` and the rest, on an app or router
made by `express()` or `Router()`, under the path a router is mounted at with `app.use("/api", router)`."""
from frameworks.routers import find_routes, method_routes

PACKAGES = {"express"}


def find(extracted, functions, files, modules):
    return find_routes(extracted["routes"], functions, files, PACKAGES, method_routes)

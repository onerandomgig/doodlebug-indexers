"""Medusa serves and starts what it finds in fixed folders of a project's `src/`:

`api/**/route.ts`: its exported GET, POST and other named functions answer the folder's path, with `[id]`
a parameter, as in Next.js. `jobs/*.ts`: the default export runs on the schedule the file's `config` gives.
`subscribers/*.ts`: the default export runs when the event the file's `config` names is emitted.

Who calls a route is in its first folder, as Medusa lays them out: `/admin` is the admin dashboard's and
`/store` the storefront's. A project adds folders of its own for its other callers, such as `/partner` with
dozens of routes: a folder with at least AUDIENCE routes names who calls them. The rest are open to whoever
knows the address.

A job or a subscriber is a use case of kind `background`, titled by its file's name in words, since that
is what its author called it: `send-reminders.ts` is "Send reminders". The schedule and the event,
which the file's `config` holds, are not read."""
import re
from pathlib import PurePosixPath

from frameworks.nextjs import METHODS, inside, segment
from frameworks.shared import function_api, joined

ROUTE = re.compile(r"src/api/(.*/)?route\.[mc]?[tj]s")
STARTED = re.compile(r"src/(jobs|subscribers)/(?:.*/)?([^/]+)\.[mc]?[tj]s")
ACTOR = "Background"  # what starts both, as indexers/README.md names work no request starts
CALLERS = {"admin": "Admin", "store": "Shopper", "webhooks": "Webhook", "hooks": "Webhook"}
ANYONE = "Caller"
AUDIENCE = 5


def in_words(stem):
    words = re.sub(r"[-_.]+", " ", stem).strip()
    return words[:1].upper() + words[1:]


ROUTE_LINE = re.compile(r"^\s*(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+/\S*\s*")


def said(doc):
    """What a handler's comment says it does. Many open with the route itself, `POST /store/carts/:id`,
    which the use case already shows: that is dropped, and the first sentence of the rest is kept."""
    text = ROUTE_LINE.sub("", doc or "")
    text = re.sub(r"^\?\S+\s*", "", text)  # the query a route takes, written after it: `?from=&to=`
    text = re.sub(r"^(Body:\s*)?\{[^}]*\}\s*", "", text)  # and the body: `{ order_id }`
    text = text.lstrip(" \t—–-:")
    first = re.split(r"\.\s|\n\s*\n", text.strip(), maxsplit=1)[0]
    return " ".join(first.split()).rstrip(".")


def route(method, path, fid, functions, files):
    return dict(function_api(method, path, fid, functions, files), summary=said(functions[fid].get("doc")))


def first_folder(path):
    return path.strip("/").split("/")[0]


def name_callers(routes):
    """Give each route its `actor`."""
    size = {}
    for api in routes:
        size[first_folder(api["path"])] = size.get(first_folder(api["path"]), 0) + 1
    for api in routes:
        folder = first_folder(api["path"])
        audience = in_words(folder.removesuffix("s")) if size[folder] >= AUDIENCE and folder.isalpha() else ANYONE
        api["actor"] = CALLERS.get(folder, audience)


def find(extracted, functions, files, modules):
    folders = {m["id"]: m["path"] for m in modules}
    operations, routes = [], []
    for index, file in enumerate(extracted["files"]):
        at = inside(file["path"], folders[files[index]["module"]])
        exports = file["exports"]
        served = ROUTE.fullmatch(at)
        if served:
            parts = [segment(part) for part in (served[1] or "").strip("/").split("/") if part]
            path = joined(*[part for part in parts if part])
            routes += [route(method, path, exports[method], functions, files)
                       for method in METHODS if method in exports]
        started = STARTED.fullmatch(at)
        if started and "default" in exports:
            title = in_words(PurePosixPath(started[2]).name)
            operations.append(function_api(ACTOR.upper(), title, exports["default"], functions, files,
                                           kind="background", actor=ACTOR, title=title))
    name_callers(routes)
    return routes + operations

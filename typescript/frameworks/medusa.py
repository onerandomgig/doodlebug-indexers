"""Medusa serves and starts what it finds in fixed folders of a project's `src/`:

`api/**/route.ts`: its exported GET, POST and other named functions answer the folder's path, with `[id]`
a parameter, as in Next.js. `jobs/*.ts`: the default export runs on the schedule the file's `config` gives.
`subscribers/*.ts`: the default export runs when the event the file's `config` names is emitted.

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


def in_words(stem):
    words = re.sub(r"[-_.]+", " ", stem).strip()
    return words[:1].upper() + words[1:]


ROUTE_LINE = re.compile(r"^\s*(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+/\S*\s*")


def said(doc):
    """What a handler's comment says it does. Many open with the route itself, `POST /store/carts/:id`,
    which the use case already shows: that is dropped, and the first sentence of the rest is kept."""
    text = ROUTE_LINE.sub("", doc or "")
    first = re.split(r"\.\s|\n\s*\n", text.strip(), maxsplit=1)[0]
    return " ".join(first.split()).rstrip(".")


def route(method, path, fid, functions, files):
    return dict(function_api(method, path, fid, functions, files), summary=said(functions[fid].get("doc")))


def find(extracted, functions, files, modules):
    folders = {m["id"]: m["path"] for m in modules}
    operations = []
    for index, file in enumerate(extracted["files"]):
        at = inside(file["path"], folders[files[index]["module"]])
        exports = file["exports"]
        served = ROUTE.fullmatch(at)
        if served:
            parts = [segment(part) for part in (served[1] or "").strip("/").split("/") if part]
            path = joined(*[part for part in parts if part])
            operations += [route(method, path, exports[method], functions, files)
                           for method in METHODS if method in exports]
        started = STARTED.fullmatch(at)
        if started and "default" in exports:
            title = in_words(PurePosixPath(started[2]).name)
            operations.append(function_api(ACTOR.upper(), title, exports["default"], functions, files,
                                           kind="background", actor=ACTOR, title=title))
    return operations

"""Next.js serves a file's exports: `app/**/route.ts` its GET, POST and other named functions, and
`pages/api/**` its default export for every method. The use case's one edge is a call of that function.

`middleware.ts` (`proxy.ts` since Next.js 16), beside `app/` or in `src/`, runs before every request: its
exported `middleware` (or `proxy`, or default) function is a use case with the method MIDDLEWARE and the path
`/*`, as its `matcher` is not read. A server action, a function that starts with "use server" or is exported
from a file that does, is called by a form or a component through a POST that Next.js routes itself: it is a
use case of kind `action`, with the method ACTION and its own name as the path."""
import re
from pathlib import PurePosixPath

from frameworks.shared import function_api, joined

METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]


def segment(part):
    """One folder of a Next.js route as a path segment: [id] is {id}, (group) and @slot are nothing."""
    if part.startswith("(") and part.endswith(")") or part.startswith("@"):
        return None
    found = re.fullmatch(r"\[{1,2}(?:\.\.\.)?(\w+)\]{1,2}", part)
    return "{" + found[1] + "}" if found else part


def inside(path, module_folder):
    return PurePosixPath(path).relative_to(module_folder).as_posix() if module_folder else path


def route_of(path):
    """("app", route path) for an app-router route file, ("pages", path) for a pages API file, or None.
    `path` is the file's path inside its module."""
    app = re.fullmatch(r"(?:src/)?app/(.*/)?route\.[mc]?[tj]sx?", path)
    if app:
        parts = [segment(p) for p in (app[1] or "").strip("/").split("/") if p]
        return "app", joined(*[p for p in parts if p])
    pages = re.fullmatch(r"(?:src/)?pages/(api/.*)\.[mc]?[tj]sx?", path)
    if pages:
        parts = [segment(p) for p in pages[1].split("/")]
        if parts[-1] == "index":
            parts.pop()
        return "pages", joined(*[p for p in parts if p])
    return None


MIDDLEWARE = re.compile(r"(?:src/)?(?:middleware|proxy)\.[mc]?[tj]s")
MIDDLEWARE_EXPORTS = ["middleware", "proxy", "default"]


def find(extracted, functions, files, modules):
    folders = {m["id"]: m["path"] for m in modules}
    operations = []
    for index, file in enumerate(extracted["files"]):
        at = inside(file["path"], folders[files[index]["module"]])
        exports = file["exports"]
        if MIDDLEWARE.fullmatch(at):
            fid = next((exports[name] for name in MIDDLEWARE_EXPORTS if name in exports), None)
            if fid is not None:
                operations.append(function_api("MIDDLEWARE", "/*", fid, functions, files))
        found = route_of(at)
        if not found:
            continue
        kind, path = found
        handlers = [(m, exports[m]) for m in METHODS if m in exports] if kind == "app" else \
            [("ANY", exports["default"])] if "default" in exports else []
        operations += [function_api(method, path, fid, functions, files) for method, fid in handlers]
    return operations + server_actions(extracted, functions, files)


def server_actions(extracted, functions, files):
    actions = {fid for file in extracted["files"] if file.get("useServer") for fid in file["exports"].values()}
    actions |= {fid for fid, f in enumerate(functions) if f.get("useServer")}
    return [function_api("ACTION", functions[fid]["name"], fid, functions, files, kind="action")
            for fid in sorted(actions) if not functions[fid].get("topLevel")]

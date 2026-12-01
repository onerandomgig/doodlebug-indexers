"""What the framework adapters share: writing a path, and making one use case from a handler."""
import re

from facts import boundary


def colon_params(path):
    """`/users/:id` as `/users/{id}`, the way OpenAPI and the Kotlin indexer write a path parameter."""
    return re.sub(r":(\w+)(\{[^}]*\})?\??", r"{\1}", path)


def joined(*parts):
    return "/" + "/".join(p.strip("/") for p in parts if p and p.strip("/"))


def unique(items):
    return [list(e) for e in dict.fromkeys(tuple(i) for i in items)]


def first_sentence(doc):
    return (doc or "").split(". ")[0].rstrip(".")


def api_for(method, path, site, functions, files):
    """One operation registered by a call: the function that makes the call, and the calls its handler makes.
    A function written inside the registering call, such as `handler: async () => ...` in Fastify's options,
    is run by it."""
    holder = functions[site["holder"]]
    edges, boundaries, external = [], [], []
    for fid, f in enumerate(functions):
        if f["file"] == holder["file"] and site["start"] <= f["start"] and f["end"] <= site["end"] and fid != site["holder"]:
            edges.append([fid, f["line"], "call"])
    for call in holder["sites"]:
        if not (site["start"] <= call["start"] and call["end"] <= site["end"]):
            continue
        if call["target"] is not None:
            edges.append([call["target"], call["line"], call["kind"]])
        elif call["kind"] != "reference" and call["name"]:
            category = boundary(call["name"])
            if category:
                boundaries.append([category, call["name"], call["line"]])
            else:
                external.append([call["name"], call["line"], call["kind"]])
    return dict(method=method, path=path, name=f"{method} {path}", summary=handler_summary(site, functions),
                module=files[holder["file"]]["module"], fn=site["holder"], file=holder["file"],
                line=site["line"], endLine=site["endLine"],
                edges=unique(edges), boundaries=unique(boundaries), external=unique(external))


def handler_summary(site, functions):
    """The first sentence of the handler's own comment, when the handler is a function with one."""
    for arg in reversed(site["args"]):
        fn = arg.get("fn") if "fn" in arg else (arg.get("options") or {}).get("handler", {}).get("fn")
        if fn is not None:
            return first_sentence(functions[fn].get("doc"))
    return ""


def function_api(method, path, fid, functions, files, **more):
    """One operation whose handler is a whole function the framework calls itself, as Next.js calls a route
    file's GET and Nest a controller's method. That call is the use case's first step."""
    f = functions[fid]
    return dict(method=method, path=path, name=f"{method} {path}", summary=first_sentence(f.get("doc")),
                module=files[f["file"]]["module"], fn=fid, file=f["file"], line=f["line"], endLine=f["endLine"],
                edges=[[fid, f["line"], "call"]], boundaries=[], external=[], **more)

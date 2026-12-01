"""Tables of named handlers: `{ "chat.send": async (req) => ..., "chat.abort": abortChat }`, as a JSON-RPC,
WebSocket or IPC server keeps the messages it answers (entries.mjs messageTable). Each entry is a use case with
the method MESSAGE and its key as the path. Its handler's calls are the use case's, as a route's are."""
from frameworks.shared import api_for


def find(extracted, functions, files, modules):
    seen, operations = set(), []
    for site in extracted.get("messages", []):
        if site["key"] in seen:  # the same message in two tables, such as a test double: the first is kept
            continue
        seen.add(site["key"])
        operations.append(api_for("MESSAGE", site["key"], site, functions, files))
    return operations

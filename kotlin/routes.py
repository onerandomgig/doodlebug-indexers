"""Recover route paths from compiler-resolved Ktor calls and their enclosing mounts."""
import json
import re
from collections import defaultdict
from pathlib import Path

METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
LITERAL = r'"([^"\n]*)"'


def segment(path):
    """Ktor puts a slash between a route's parts, so `route("{...}")` is the segment "/{...}"."""
    return path if not path or path.startswith(("/", "$")) else "/" + path


def route_parts(edge, code, constants):
    target = edge["key"].split("(")[0]
    name = target.split(".")[-1]
    chunk = code[edge["start"]:edge["end"]]
    if target == "io.ktor.server.routing.Route.handle":
        # handle { ... } answers every method on the route it sits in, such as a catch-all route("{...}").
        return ("ANY", "")
    is_route = target.startswith("io.ktor.server.routing.") and (name == "route" or name.upper() in METHODS)
    is_socket = target.startswith("io.ktor.server.websocket.") and name == "webSocket"
    if is_route or is_socket:
        method = "prefix" if name == "route" else "GET" if is_socket else name.upper()
        argument = re.match(r'\w+\s*\(\s*((?:"[^"]*"|[\w.]+)(?:\s*\+\s*"[^"]*")*)', chunk)
        if not argument:
            return (method, "")
        expr = argument[1]
        bindings = constants | dict(re.findall(r'\bval\s+(\w+)\s*=\s*"([^"\n]*)"', code[:edge["start"]]))
        if expr.startswith('"'):
            path = "".join(re.findall(LITERAL, expr))
            path = re.sub(r'\$(\w+)', lambda m: bindings.get(m[1], m[0]), path)
        else:
            # A bare name is a constant nearby. A dotted one, such as LoginGuard.CHECK_PATH, belongs to that class.
            # Anything added after it, as in PROTECTED_RESOURCE_PATH + "/mcp", is part of the path too.
            name, *added = re.split(r'\s*\+\s*', expr)
            path = bindings.get(name, constants.get(name, "$" + name)) + "".join(part.strip('"') for part in added)
        branch = re.match(r'\s*\+\s*if\s*\((\w+)\)\s*"([^"]+)"\s*else\s*"([^"]+)"', chunk[argument.end():])
        if branch and re.search(r'for\s*\(\s*'+re.escape(branch[1])+r'\s+in\s+listOf\(true, false\)\)', code[:edge["start"]]):
            return (method, [segment(path + branch[2]), segment(path + branch[3])])
        return (method, segment(path))
    if name == "endpoint":
        match = re.match(r'endpoint\(\s*HttpMethod\.(\w+),\s*' + LITERAL, chunk)
        if match:
            return (match[1].upper(), match[2])
    return None


def find_contracts(source):
    """OpenAPI files in the repository's own resources, outside build output."""
    skipped = {"build", ".gradle", "node_modules", ".atlas-ir"}
    return [path for path in sorted(source.glob("**/src/main/resources/**/*.json"))
            if not skipped & set(path.relative_to(source).parts) and '"paths"' in path.read_text()[:20000]]


def module_holding(path, source, modules):
    """The module a file belongs to: the one whose directory is the longest match."""
    relative = path.relative_to(source).as_posix()
    inside = [m for m in modules if relative.startswith(m["path"] + "/")]
    return max(inside, key=lambda m: len(m["path"]))["id"] if inside else ""


def extract_apis(source, modules, files, functions, raw, ids, by_key):
    constants = defaultdict(dict)
    owned = {}  # "ClassName.CONSTANT" -> value, for paths written as a class's constant
    for f in files:
        declared = dict(re.findall(r'\bconst val (\w+)\s*=\s*"([^"\n]*)"', f["code"]))
        # A constant may be built from another in the same file, such as "$BASE/token".
        for name, value in declared.items():
            declared[name] = re.sub(r'\$\{?(\w+)\}?', lambda m: declared.get(m[1], m[0]), value)
        constants[f["package"]].update(declared)
        for owner in re.findall(r'\b(?:object|class|interface)\s+(\w+)', f["code"]):
            for name, value in declared.items():
                owned[owner + "." + name] = value
    calls = defaultdict(list)
    function_callsites = defaultdict(list)
    for edge in raw:
        calls[edge["owner"]].append(edge)
        if edge["local"] in ids:
            function_callsites[edge["local"]].append(edge)
    prefixes = defaultdict(list)
    handlers = []
    for owner, edges in calls.items():
        f = functions[ids[owner]]
        code = files[f["file"]]["code"]
        for edge in edges:
            parts = route_parts(edge, code, {**owned, **constants[files[f["file"]]["package"]]})
            if not parts:
                continue
            verb, path = parts
            if verb == "prefix":
                prefixes[owner].append((edge["start"], edge["end"], path))
            else:
                handlers.append((owner, edge, verb, path))

    def lexical(owner, pos):
        return "".join(path for a, b, path in sorted(prefixes[owner]) if a < pos < b)

    def mounts(owner, seen):
        if owner in seen or len(seen) > 7:
            return {""}
        callers = function_callsites.get(owner, [])
        if not callers:
            return {""}
        # Only route-installation functions can supply a path segment.
        result = set()
        for edge in callers:
            parent = edge["owner"]
            f = functions[ids[parent]]
            if not (f["layer"] == "REST API" or parent in prefixes):
                continue
            for base in mounts(parent, seen | {owner}):
                result.add(base + lexical(parent, edge["start"]))
        return result or {""}

    candidates = defaultdict(list)
    for owner, edge, method, path in handlers:
        paths = path if isinstance(path, list) else [path]
        if path == "$path":
            f = functions[ids[owner]]
            text = files[f["file"]]["code"][f["start"]:f["end"]]
            if re.search(r'fun\s+(?:Route\.)?\w+\(\s*path:\s*String', text):
                for site in function_callsites[owner]:
                    sf = functions[ids[site["owner"]]]
                    calltext = files[sf["file"]]["code"][site["start"]:site["end"]]
                    literal = re.match(r'\w+\(\s*' + LITERAL, calltext)
                    if literal: paths.append(literal[1])
        for base in mounts(owner, set()):
            for suffix in paths:
                full = (base + lexical(owner, edge["start"]) + suffix).rstrip("/") or "/"
                candidates[(method, full)].append((owner, edge))

    def handled_by(api, owner, handler):
        """Fill in where an operation is handled and what its handler calls."""
        f = functions[ids[owner]]
        code = files[f["file"]]["code"]
        api.update(fn=ids[owner], file=f["file"], line=handler["line"],
                   endLine=code.count("\n", 0, handler["end"]) + 1)
        for call in calls[owner]:
            if call is handler or not (handler["start"] <= call["start"] < handler["end"] and call["end"] <= handler["end"]):
                continue
            if call.get("edge"):
                api["edges"].append(call["edge"])
                if call.get("args"):
                    api.setdefault("edgeArgs", []).append([len(api["edges"]) - 1, call["args"]])
            if call.get("boundary"):
                api["boundaries"].append(call["boundary"])
            if not call.get("edge") and not call.get("boundary"):
                api["external"].append([call["key"].split("(")[0], call["line"], call["kind"]])

    def one_handler(choices):
        unique = {(o, e["start"], e["end"]): (o, e) for o, e in choices}
        return next(iter(unique.values())) if len(unique) == 1 else None

    operations = []
    contracts = find_contracts(source)
    for contract in contracts:
        for path, methods in json.loads(contract.read_text())["paths"].items():
            for method, spec in methods.items():
                method = method.upper()
                if method not in METHODS:
                    continue
                api = dict(method=method, path=path, name=spec.get("operationId", ""), summary=spec.get("summary", ""),
                           module=module_holding(contract, source, modules), edges=[], boundaries=[], external=[])
                handler = one_handler(candidates.get((method, path.rstrip("/") or "/"), []))
                if handler:
                    handled_by(api, *handler)
                operations.append(api)
    if not contracts:
        # With no contract to say what the operations are, each route the code registers is one.
        for (method, path), choices in candidates.items():
            handler = one_handler(choices)
            if not handler or "$" in path:
                continue
            api = dict(method=method, path=path, name=method + " " + path, summary="",
                       module=files[functions[ids[handler[0]]]["file"]]["module"], edges=[], boundaries=[], external=[])
            handled_by(api, *handler)
            operations.append(api)
    return sorted(operations, key=lambda a: (a["path"], a["method"]))

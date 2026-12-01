"""Every call site's target, from Pyright's "go to definition", and the names of calls out of the repository.

A call lands on a def in the repository (a call), on a class (a construct: its <init>), or outside it.
Pyright answers every overload of an overloaded function and every member of a union: overloads give way
to the implementation, and each member of a union is a call of its own. When the receiver's type is not
known, as for an untyped parameter or anything from a package the checkout has not installed, there is
no answer, and the call is kept as an external one, named from the import its receiver comes from:
`requests.get`, `httpx.Client.post` for `client = httpx.Client(); client.post()`, or as written.

Pyright reads an import it cannot find as a file of the same name near the importing one (`from graphql
import GraphQLError` in a folder beside a `graphql/` package). A call whose name comes through an import of
a module outside the repository is not taken to land in it.
"""
import ast
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from facts import boundary, external_module
from walk import chain as chain_of
from pyright import Server

MOST_TARGETS = 4  # members of a union followed from one call


def resolve_sites(program, roots):
    """Ask Pyright where each call site's callee is declared. Sets each site's `places`."""
    by_file = defaultdict(list)
    for f in program.functions:
        for site in f["sites"]:
            if "token" in site:
                by_file[f["file"]].append(site)
    server = Server(program.source, roots)
    try:
        for file, sites in sorted(by_file.items()):
            text = program.texts[file]
            answers = server.definitions(text.path, text.code, [s["token"] for s in sites])
            for site, places in zip(sites, answers):
                site["places"] = places
    finally:
        server.close()


def declarations(program):
    """(absolute path, line of the name) -> ("function", index) or ("class", index)."""
    root = program.source
    found = {}
    for t, record in enumerate(program.types):
        found[(str(root / program.paths[record["file"]]), record["node"].lineno)] = ("class", t)
    for fid, f in enumerate(program.functions):
        if f["node"] is not None:
            found[(str(root / program.paths[f["file"]]), f["node"].lineno)] = ("function", fid)
    return found


def is_overload(f):
    return f["node"] is not None and any(
        (isinstance(d, ast.Name) and d.id == "overload") or (isinstance(d, ast.Attribute) and d.attr == "overload")
        for d in f["node"].decorator_list)


def implementation(program, fid):
    """The def an @overload stands for: the one of the same name and class that is not an overload."""
    f = program.functions[fid]
    return next((i for i, g in enumerate(program.functions) if g["file"] == f["file"] and g["owner"] == f["owner"]
                 and g["name"] == f["name"] and not is_overload(g)), fid)


def targets(program, site, known):
    """The functions in the repository a site runs, as [(function, kind)]."""
    found = []
    for path, line, _col in site.get("places", []):
        hit = known.get((path, line))
        if hit and hit[0] == "class":
            found.append((program.init_of(hit[1]), "construct"))
        elif hit:
            fid = implementation(program, hit[1]) if is_overload(program.functions[hit[1]]) else hit[1]
            found.append((fid, "call"))
    return list(dict.fromkeys(found))[:MOST_TARGETS]


def comes_from_outside(program, holder, names):
    """True when the name a call starts with is imported from a module outside the repository."""
    if not names or names[0] in ("self", "cls") or names[0] in program.functions[holder]["locals"]:
        return False
    found = program.symbols.lookup(program.path_of(holder), names[:1])
    return bool(found and found[0] == "external")


@lru_cache(maxsize=None)
def stub_tree(path):
    try:
        return ast.parse(Path(path).read_text(errors="replace"))
    except (OSError, SyntaxError, ValueError):
        return None


def declared_name(path, line):
    """The qualified name of what is declared on a line of a library or stub file: `Session.execute`."""
    tree = stub_tree(path)
    names, body = [], tree.body if tree else []
    while True:
        inner = next((n for n in body if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                      and n.lineno <= line <= n.end_lineno), None)
        if inner is None:
            return ".".join(names)
        names.append(inner.name)
        if inner.lineno == line or not isinstance(inner, ast.ClassDef):
            return ".".join(names)
        body = inner.body


def outside_name(path, line, written):
    """A call resolved into a library or a stub: its module and qualified name, `json.dumps`, `str.join`."""
    module = external_module(path)
    declared = declared_name(path, line) or written
    return ".".join(p for p in (module, declared) if p)


def receiver_origin(program, holder, root):
    """Where a local variable or parameter comes from, one step back, as a dotted name outside the
    repository: `httpx.Client` for `client = httpx.Client()` or `client: httpx.Client`. None otherwise."""
    fn = program.functions[holder]
    node = fn["node"]
    if node is None:
        return None
    for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
        if arg.arg == root and arg.annotation is not None:
            return outside(program, holder, annotation_names(arg.annotation))
    for item in ast.walk(node):
        value = None
        if isinstance(item, ast.Assign) and any(isinstance(t, ast.Name) and t.id == root for t in item.targets):
            value = item.value
        elif isinstance(item, ast.withitem) and isinstance(item.optional_vars, ast.Name) and item.optional_vars.id == root:
            value = item.context_expr
        if isinstance(value, ast.Call):
            names = [n for n in (chain_of(value.func) or []) if n != "()"]
            origin = outside(program, holder, names)
            if origin:
                return origin
    return None


def annotation_names(node):
    if isinstance(node, ast.Subscript):  # Optional[Session], Annotated[Session, ...]
        node = node.slice.elts[0] if isinstance(node.slice, ast.Tuple) else node.slice
    if isinstance(node, ast.BinOp):
        node = node.left
    return [n for n in (chain_of(node) or []) if n != "()"]


def outside(program, holder, names):
    if not names:
        return None
    found = program.symbols.lookup(program.path_of(holder), names)
    if found and found[0] == "value" and isinstance(found[2], ast.Subscript):  # SessionDep = Annotated[Session, ...]
        inner = annotation_names(found[2])
        found = program.symbols.lookup(found[1], inner) if inner else None
    return found[1] if found and found[0] == "external" else None


def written_name(program, holder, chain):
    """An unresolved call's name: from the import its receiver comes from, else as written."""
    names = [n for n in chain if n not in ("()", "[]")]
    if not names:
        return ""
    if names[0] in ("self", "cls"):
        return ".".join(names[1:])
    fn = program.functions[holder]
    if names[0] in fn["locals"]:
        origin = receiver_origin(program, holder, names[0])
        return ".".join([origin] + names[1:]) if origin else ".".join(names)
    found = program.symbols.lookup(program.path_of(holder), names[:1])
    if found and found[0] == "external":
        return ".".join([found[1]] + names[1:])
    if found and found[0] == "value" and isinstance(found[2], ast.Call):  # env = environ.Env(): env.str is environ.Env.str
        made = program.symbols.lookup(found[1], [n for n in (chain_of(found[2].func) or []) if n != "()"])
        if made and made[0] == "external":
            return ".".join([made[1]] + names[1:])
    return ".".join(names)


def by_shape(program, fid, chain, instances):
    """A call Pyright could not place, on a class whose base is not installed (a Django model), that the
    file's own names still do: `Order.objects.overdue()` where `objects = OrderManager()`, or
    `order.close()` where `order = Order.objects.get(...)`. Pyright answers every other case."""
    names = [n for n in chain or [] if n not in ("()", "[]")]
    if len(names) != len(chain or []) or len(names) < 2:
        return []
    if names[0] in instances and names[0] != "self":
        hit = program.symbols.in_class(instances[names[0]], names[1:])
    elif len(names) >= 3:
        hit = program.symbols.in_function(fid, names)
    else:
        return []
    return [(hit[1], "call")] if hit and hit[0] == "function" else []


def read_calls(program, instances=lambda fid: {}):
    """Give each function its calls, boundaries and external calls, from the resolved sites.
    `instances(fid)` names the locals a function holds a model instance in, as name -> class."""
    known = declarations(program)
    root = str(program.source)
    for fid, f in enumerate(program.functions):
        calls, boundaries, external, handed = [], [], [], set(f.get("handed", ()))
        held = instances(fid)
        for site in f["sites"]:
            chain = site["chain"] or []
            found = [] if comes_from_outside(program, fid, chain) else targets(program, site, known)
            if not found and not site.get("places"):
                found = by_shape(program, fid, chain, held)
            if found:
                for target, kind in found:
                    calls.append((target, site["line"], kind))
                    if site["handed"]:
                        handed.add((site["line"], target))
                continue
            places = [p for p in site.get("places", []) if not p[0].startswith(root + "/")]
            name = outside_name(places[0][0], places[0][1], (chain or [""])[-1]) if places else written_name(program, fid, chain)
            if not name:
                continue
            category = boundary(name) or boundary(written_name(program, fid, chain))
            if category:
                boundaries.append((category, name, site["line"]))
            else:
                external.append((name, site["line"], "call"))
        for reference in f["references"]:
            hit = program.symbols.in_function(fid, [n for n in reference["chain"] or [] if n != "()"])
            if hit and hit[0] == "function" and hit[1] != fid:
                # A function passed by name is handed to its receiver, which runs it later.
                calls.append((hit[1], reference["line"], "reference"))
                handed.add((reference["line"], hit[1]))
        calls += [tuple(c) for c in f.get("added", [])]
        f["calls"] = [list(c) for c in dict.fromkeys(calls)]
        f["boundaries"] = [list(b) for b in dict.fromkeys(boundaries)]
        f["external"] = [list(e) for e in dict.fromkeys(external)]
        f["handedOverIds"] = handed


def implementations(program):
    """Each method's overrides: the methods of the same name in the repository's classes below its class."""
    below = defaultdict(set)
    for t in range(len(program.types)):
        for ancestor in program.symbols.lineage(t)[1:]:
            below[ancestor].add(t)
    methods = program.symbols.methods
    # A Protocol is met by shape: a class with every method it declares implements it.
    for p, record in enumerate(program.types):
        wanted = set(methods.get(p, {})) - {"__init__"}
        if record["kind"] == "interface" and wanted:
            for t in range(len(program.types)):
                if t != p and program.types[t]["kind"] != "interface" and wanted <= set(methods.get(t, {})):
                    below[p].add(t)
    for f in program.functions:
        f["implementations"] = []
    for owner, names in methods.items():
        for name, fid in names.items():
            if name == "__init__":
                continue
            program.functions[fid]["implementations"] = sorted(
                methods[t][name] for t in below.get(owner, ()) if name in methods.get(t, {}))

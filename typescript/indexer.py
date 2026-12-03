"""The TypeScript indexer. Give it a checked-out TypeScript repository and it returns the facts the viewer
draws: modules, files, classes, functions, the calls between them, and the HTTP operations it serves.

It reads the code with the TypeScript compiler's type checker (extract.mjs), so every call is the one the
checker resolved, not a guess from names. It needs Node.js; the compiler itself is pinned in package.json
and installed once (node.py). The repository's own packages are not installed: calls into them are named
from the imports they come through (resolve.mjs).
"""
from pathlib import Path
import json

from facts import LAYERS, finish, link_top_levels, read_files, read_functions, read_types, offsets
from models import handler_access, medusa_access, medusa_own_tables, model_access, schema_tables
from node import run_script
from packages import configs, find_modules, import_paths, is_test, public_api, source_files, tracked
from routes import extract_apis
# atlas/background.py asks these how start-up code runs; atlas/domain.py asks where SQL can be.
from runs import callback, repeats, sql_text  # noqa: F401
# atlas/changes.py asks this where functions and route handlers were in code a commit removed.
from regions import code_regions  # noqa: F401

LANGUAGE = "typescript"


def reads(files):
    """understands(), from the paths git tracks: a tsconfig.json and TypeScript sources outside node_modules."""
    has_config = any(p == "tsconfig.json" or p.endswith("/tsconfig.json") for p in files if "node_modules/" not in p)
    return has_config and bool(source_files(files))


def understands(source):
    """True for a git repository with a tsconfig.json and TypeScript sources outside node_modules."""
    try:
        return reads(tracked(source))
    except Exception:  # not a git repository
        return False


def extract(source, work, sources, files, paths):
    """Run extract.mjs over the checkout and return what it read."""
    request, out = work / "typescript-request.json", work / "typescript-facts.json"
    request.write_text(json.dumps(dict(root=str(source), files=sources, configs=configs(files), paths=paths, out=str(out))))
    run_script("extract.mjs", request)
    return json.loads(out.read_text())


def place_routes(routes, functions, files):
    """Route and tRPC procedure positions from UTF-16 units into the file's characters, as facts.py does for
    functions."""
    for site in routes:
        pos = offsets(files[functions[site["holder"]]["file"]]["code"])
        site["start"], site["end"] = pos(site["start"]), pos(site["end"])


def index(source, work):
    """Read the checkout in `source` and return the facts. `work` is scratch space."""
    source, work = Path(source).resolve(), Path(work).resolve()
    files = tracked(source)
    sources = [p for p in source_files(files) if not is_test((source / p).read_text(errors="replace"))]
    modules, file_modules, names = find_modules(source, files, sources)
    print("Step: Reading the code with the type checker", flush=True)
    extracted = extract(source, work, sources, files, import_paths(source, names))
    known = read_files(source, extracted, modules, file_modules)
    types = read_types(extracted, known)
    functions = read_functions(extracted, known, types)
    link_top_levels(extracted, functions)
    place_routes(extracted["routes"] + extracted["procedures"] + extracted.get("messages", []), functions, known)
    apis = extract_apis(extracted, functions, known, modules)
    schema, named = schema_tables(source, files, extracted["tables"])
    medusa_access(functions, named)
    medusa_own_tables(functions, schema, named)
    model_access(functions, named)
    handler_access(apis, functions, named)
    finish(functions)
    print(f"{len(modules)} modules, {len(types)} types, {len(functions)} functions, {len(apis)} routes, "
          f"{len(schema)} tables declared in code.", flush=True)
    public = public_api(source, modules, extracted["files"], sources)
    return dict(language=LANGUAGE, modules=modules, files=known, types=types, functions=functions, apis=apis,
                publicApi=public,
                schema=schema, duplicates=[], findings=[], layers=LAYERS)

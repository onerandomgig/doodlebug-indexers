"""The Go indexer. Give it a checked-out Go repository and it returns the facts the viewer draws:
modules, packages, types, functions, the calls between them, the operations it serves, and its tables.

It reads the code with Go's own type checker: the reader (reader/, built once by toolchain.py) loads
every module with go/packages, so every call is the function the checker resolved, not a guess from
names. Calls through an interface land on the interface's method, which lists the methods that
implement it; calls of a function value are followed with a VTA call graph from go/ssa. The framework
adapters in frameworks/ find the routes, gRPC services and scheduled jobs.
"""
from pathlib import Path
import json

from ddl import constant_access, schema
from facts import LAYERS, read_apis, read_files, read_functions, read_types
from gomods import find_modules, source_files, tracked
from toolchain import run_reader
# atlas/background.py asks these how start-up code runs; atlas/domain.py asks where SQL can be.
from runs import callback, repeats, sql_text  # noqa: F401
# atlas/changes.py asks this where functions and route handlers were in code a commit removed.
from regions import code_regions  # noqa: F401

LANGUAGE = "go"


def reads(files):
    """understands(), from the paths git tracks: a go.mod with Go sources in its module."""
    return bool(source_files(files))


def understands(source):
    """True for a git repository with a go.mod and Go sources in its module."""
    try:
        return reads(tracked(source))
    except Exception:  # not a git repository
        return False


def extract(source, work, modules, sources):
    """Run the reader over the checkout and return what it read."""
    request, out = work / "go-request.json", work / "go-facts.json"
    request.write_text(json.dumps(dict(root=str(source), out=str(out), modules=modules, files=sources)))
    vendored = any((source / m / "vendor" / "modules.txt").is_file() for m in modules)
    run_reader(request, vendored)
    return json.loads(out.read_text())


def index(source, work):
    """Read the checkout in `source` and return the facts. `work` is scratch space."""
    source, work = Path(source).resolve(), Path(work).resolve()
    files = tracked(source)
    sources = source_files(files)
    modules, file_modules, folders = find_modules(source, files, sources)
    print("Step: Reading the code with the type checker", flush=True)
    read = extract(source, work, folders, sources)
    known = read_files(source, read, modules, file_modules)
    types = read_types(read, known)
    functions = read_functions(read, known, types)
    apis = read_apis(read, functions, known)
    tables = schema(source, files, read["tables"])
    constant_access(functions, tables)
    for problem in read["problems"]:
        print("Note:", problem, flush=True)
    print(f"{len(modules)} modules, {len(types)} types, {len(functions)} functions, {len(apis)} routes, "
          f"{len(tables)} tables declared in code.", flush=True)
    return dict(language=LANGUAGE, modules=modules, files=known, types=types, functions=functions, apis=apis,
                schema=tables, duplicates=[], findings=[], layers=LAYERS)

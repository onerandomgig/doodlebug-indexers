"""The Python indexer. Give it a checked-out Python repository and it returns the facts the viewer draws:
modules, files, classes, functions, the calls between them, the HTTP operations it serves, its tables,
and the work it starts on its own.

It reads declarations with Python's own parser (walk.py) and asks Pyright's language server where every
call goes (resolve.py), so a call is the one the type checker resolved, not a guess from names. Code with
type hints resolves well; a call on an untyped value stays an external call, named as written. Pyright
needs Node.js and is installed once (pyright.py). The repository's own dependencies are not installed.
Framework adapters (frameworks/) find the routes, tasks and commands; models.py the tables.
"""
from pathlib import Path

import imports
from facts import LAYERS, file_layer
from frameworks import ADAPTERS, django
from models import Models, local_models, read_models
from program import Program
from resolve import implementations, read_calls, resolve_sites
from exported import public_api
from sources import find_modules, import_roots, package_of, reads as reads_files, source_files, tracked
from symbols import Symbols
from walk import FileWalk
# atlas/background.py asks these how start-up code runs; atlas/domain.py asks where SQL can be.
from runs import callback, repeats, sql_text  # noqa: F401
# atlas/changes.py asks this where functions and route handlers were in code a commit removed.
from regions import code_regions  # noqa: F401

LANGUAGE = "python"


def reads(files):
    """understands(), from the paths git tracks: mostly Python, with a package, pyproject.toml, setup.py or manage.py."""
    return reads_files(files)


def understands(source):
    try:
        return reads(tracked(source))
    except Exception:  # not a git repository
        return False


def index(source, work):
    """Read the checkout in `source` and return the facts. `work` is scratch space."""
    source = Path(source).resolve()
    files = tracked(source)
    roots = import_roots(source, files)
    program = Program(source, source_files(files), roots)
    for file in range(len(program.paths)):
        FileWalk(program, file).run()
    program.symbols = Symbols(program)
    modules, file_modules = find_modules(source, files, program.paths, django.app_folders(program))
    program.file_modules = file_modules
    imports.add_module_deps(program, modules, file_modules)
    apis = []
    for adapter in ADAPTERS:
        apis += adapter.find(program)
    imports.link_top_levels(program)  # after the adapters, which may give a file a top level
    print("Step: Resolving calls with Pyright", flush=True)
    resolve_sites(program, roots)
    models = Models(program)
    read_calls(program, lambda fid: local_models(models, fid))
    implementations(program)
    schema = read_models(program, files, models)
    by_id = {m["id"]: m for m in modules}
    out_files = []
    for path, text in zip(program.paths, program.texts):
        module = by_id[file_modules[path]]
        out_files.append(dict(path=path, module=module["id"], package=package_of(path, module),
                              layer=file_layer(path), code=text.code))
    finish(program, out_files)
    apis = sorted({(a["method"], a["path"], a["fn"], a["line"]): a for a in apis}.values(),
                  key=lambda a: (a["path"], a["method"]))
    print(f"{len(modules)} modules, {len(program.types)} types, {len(program.functions)} functions, {len(apis)} routes, "
          f"{len(schema)} tables declared in code.", flush=True)
    return dict(language=LANGUAGE, modules=modules, files=out_files, types=program.types,
                functions=program.functions, apis=apis, publicApi=public_api(program),
                schema=schema, duplicates=[], findings=[], layers=LAYERS)


def written_name(program, index):
    """The name a call to this function is written with, as atlas/background.py works it out."""
    f = program.functions[index]
    if f["name"] == "<init>" and f["owner"] is not None:
        return program.types[f["owner"]]["name"]
    return f["name"][5:-1] if f["name"].startswith(("<get-", "<set-")) else f["name"]


def finish(program, files):
    """Give each type and function its layer, and drop what only this indexer needed."""
    for t in program.types:
        t["layer"] = "Model" if t["kind"] in ("interface", "enum_class") else files[t["file"]]["layer"]
        t.pop("node", None)
    for f in program.functions:
        if f.get("topLevel"):
            f["layer"] = "Wiring"
        elif "layer" not in f:
            f["layer"] = program.types[f["owner"]]["layer"] if f["owner"] is not None else files[f["file"]]["layer"]
        handed = sorted({(line, written_name(program, target)) for line, target in f.pop("handedOverIds", ())})
        if handed:
            f["handedOver"] = [list(h) for h in handed]
        for key in ("node", "sites", "references", "locals", "added", "handed", "topLevel"):
            f.pop(key, None)

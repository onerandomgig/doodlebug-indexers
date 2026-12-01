"""Imports between the repository's files: which modules depend on which, and what runs on import.

Importing a file runs its top level, and importing `shop.orders.views` runs `shop/__init__.py` and
`shop/orders/__init__.py` first. So a file's top level calls the top levels of the files it imports
(through files that run no code of their own), and a file nothing imports is where the program starts:
its top level is an `entry`, as `main` is in Kotlin (atlas/background.py). Django loads settings, URL
configurations and apps by name, so those are such files.
"""
import ast

from symbols import top_statements


def imported_files(program, file, statements, packages=True):
    """The repository's files these import statements run, each with the statement's line, in order.
    Without `packages`, only the module each one names, not the packages on the way to it."""
    symbols = program.symbols
    path = program.paths[file]
    found = []
    for node in statements:
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = symbols.absolute(path, node.level, node.module)
            modules = [base] + [base + "." + alias.name for alias in node.names if alias.name != "*"]
        else:
            continue
        for module in modules:
            parts = module.split(".")
            for n in range(1 if packages else len(parts), len(parts) + 1):  # each package on the way runs first
                target = symbols.files.get(".".join(parts[:n]))
                if target is not None and target != path:
                    found.append((program.index[target], node.lineno))
    return found


def add_module_deps(program, modules, file_modules):
    by_id = {m["id"]: m for m in modules}
    for file, text in enumerate(program.texts):
        if text.tree is None:
            continue
        here = file_modules[text.path]
        statements = [n for n in ast.walk(text.tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
        for target, _line in imported_files(program, file, statements):
            other = file_modules[program.paths[target]]
            deps = by_id[here]["deps"]
            if other != here and all(d["name"] != other for d in deps):
                deps.append(dict(name=other, kind="implementation"))
    for module in modules:
        module["deps"].sort(key=lambda d: d["name"])


def link_top_levels(program):
    """A top level calls those of the modules it imports, once each. The packages on the way are left out:
    they count as imported, but an edge to each from every importer would outnumber the program's calls."""
    imports, named = {}, {}
    for file, text in enumerate(program.texts):
        statements = list(top_statements(text.tree.body)) if text.tree else []
        imports[file] = imported_files(program, file, statements)
        named[file] = imported_files(program, file, statements, packages=False)
    imported = {target for found in imports.values() for target, _line in found}
    for file, found in named.items():
        if file not in program.top_levels:
            continue
        top = program.functions[program.top_levels[file]]
        linked = set()
        for target, line in found:
            for reached in running(program, named, target, {file}):
                if reached not in linked:
                    linked.add(reached)
                    top.setdefault("added", []).append([program.top_levels[reached], line, "call"])
    for file, fid in program.top_levels.items():
        if file not in imported:
            program.functions[fid]["entry"] = True


def running(program, imports, file, seen):
    """The files with code of their own that importing `file` runs: itself, or those it imports in turn."""
    if file in seen:
        return []
    seen.add(file)
    if file in program.top_levels:
        return [file]
    return [found for target, _line in imports[file] for found in running(program, imports, target, seen)]

"""A Python library's public API: what its packages expose to someone who imports them, as
[{fn, name, package}] for atlas/entries.py's API use cases.

A package's public names are its `__init__.py`'s `__all__`, else every name it binds that does not start with
"_": `from langchain_openai.chat_models import ChatOpenAI` makes ChatOpenAI public. A name in `__all__` that is
only imported when first used, LangChain's `_dynamic_imports = {"ChatOpenAI": "chat_models"}`, is found from
that table. A public function is listed as itself; a public class by its public methods (ChatOpenAI.invoke).
A package inside a folder whose name starts with "_" is private, as Python means it.
"""
import ast
from pathlib import PurePosixPath


def public_api(program):
    symbols = program.symbols
    module_of = {path: dotted for dotted, path in symbols.files.items()}
    methods = {}
    for fid, f in enumerate(program.functions):
        if f["owner"] is not None and not f["name"].startswith(("_", "<")):
            methods.setdefault(f["owner"], []).append(fid)
    found, seen = [], set()

    def add(fid, name, package):
        if fid not in seen:
            seen.add(fid)
            found.append(dict(fn=fid, name=name, package=package))

    for file, path in enumerate(program.paths):
        if PurePosixPath(path).name != "__init__.py" or path not in module_of:
            continue
        package = module_of[path]
        if any(part.startswith("_") for part in package.split(".")):
            continue
        tree = program.texts[file].tree
        if tree is None:
            continue
        listed, lazy = all_names(tree), lazy_imports(tree)
        names = listed if listed is not None else [n for n in symbols.bindings.get(path, {}) if not n.startswith("_")]
        for name in names:
            hit = symbols.lookup(path, [name])
            if hit is None and name in lazy:
                module = resolve(package, lazy[name])
                hit = symbols.lookup(symbols.files[module], [name]) if module in symbols.files else None
            if not hit:
                continue
            if hit[0] == "function":
                add(hit[1], name, package)
            elif hit[0] == "class":
                for fid in methods.get(hit[1], []):
                    add(fid, f"{name}.{program.functions[fid]['name']}", package)
    return found


def all_names(tree):
    """`__all__ = ["a", "b"]` (or a tuple, or `+=`), or None when the module does not say."""
    names = None
    for node in tree.body:
        target = node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else \
            node.target if isinstance(node, (ast.AugAssign, ast.AnnAssign)) else None
        if isinstance(target, ast.Name) and target.id == "__all__" and isinstance(node.value, (ast.List, ast.Tuple)):
            strings = [e.value for e in node.value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            names = (names or []) + strings if isinstance(node, ast.AugAssign) else strings
    return names


def lazy_imports(tree):
    """A module-level dict of public name -> the module it is imported from when first used."""
    table = {}
    for node in tree.body:
        value = node.value if isinstance(node, (ast.Assign, ast.AnnAssign)) else None
        if isinstance(value, ast.Dict):
            for key, module in zip(value.keys, value.values):
                if isinstance(key, ast.Constant) and isinstance(key.value, str) \
                        and isinstance(module, ast.Constant) and isinstance(module.value, str):
                    table[key.value] = module.value
    return table


def resolve(package, module):
    """"chat_models" or ".chat_models" inside package langchain_openai is langchain_openai.chat_models."""
    if module.startswith("."):
        module = module.lstrip(".")
    return module if module.split(".")[0] == package.split(".")[0] else f"{package}.{module}"

"""The parts of a Python repository: its source files, where imports start from, and its modules.

A module is, deepest first: a Django app named in INSTALLED_APPS, a folder with its own pyproject.toml,
setup.cfg or setup.py when there are several, or a top-level package (a folder with an __init__.py
right under a place imports start from). A file belongs to the deepest module above it; files under
none belong to one module for the whole repository. A module depends on another when its files import
the other's (symbols.py reads the imports).
"""
from pathlib import PurePosixPath
import re
import subprocess

# Folders that hold no source the program runs: environments, build output, tests, migrations.
SKIPPED = {"node_modules", "venv", "env", "site-packages", "build", "dist", "__pycache__", "tests", "test",
           "testing", "migrations", "alembic", "docs", "fixtures", "vendor", "third_party", "htmlcov"}
TEST_FILE = re.compile(r"^(test_.*|.*_tests?|tests?|conftest)\.py$")
MARKERS = ("pyproject.toml", "setup.cfg", "setup.py")
# Files in another language an indexer reads, to tell a Python repository from one with a few scripts.


def tracked(source):
    done = subprocess.run(["git", "-C", str(source), "ls-files", "-z"], capture_output=True, check=True)
    return [p for p in done.stdout.decode("utf-8", "replace").split("\0") if p]


def skipped_folder(part):
    return part in SKIPPED or part.startswith(".")


def is_source(path):
    parts = PurePosixPath(path).parts
    if any(skipped_folder(part) for part in parts[:-1]):
        return False
    return parts[-1].endswith(".py") and not TEST_FILE.match(parts[-1])


def source_files(files):
    return sorted(path for path in files if is_source(path))


def folder(path):
    parent = PurePosixPath(path).parent.as_posix()
    return "" if parent == "." else parent


def is_package(files, home):
    return (PurePosixPath(home) / "__init__.py").as_posix() in files


def reads(files):
    """A repository with Python sources and a package marker, a Django manage.py or a package. It may hold
    other languages too, such as a web front end beside a Python back end: which indexer reads a repository is
    chosen by its main language (atlas/build.py indexer_for), not here."""
    sources = source_files(files)
    if not sources:
        return False
    known = set(files)
    marked = any(PurePosixPath(p).name in MARKERS + ("manage.py",) for p in files
                 if not any(skipped_folder(part) for part in PurePosixPath(p).parts[:-1]))
    return marked or any(is_package(known, folder(p)) for p in sources if folder(p))


def is_marker(source, path):
    """A pyproject.toml or setup.cfg, or a setup.py that packages something (not any file named setup.py)."""
    name = PurePosixPath(path).name
    if name not in MARKERS or any(skipped_folder(part) for part in PurePosixPath(path).parts[:-1]):
        return False
    return name != "setup.py" or re.search(r"\b(setuptools|distutils)\b", (source / path).read_text(errors="replace")) is not None


def import_roots(source, files):
    """The folders absolute imports start from: the top, each folder with a package marker or a manage.py,
    and a src/ beside a marker. Deepest first, so a package is named from the root nearest to it."""
    roots = {""}
    for path in files:
        if is_marker(source, path) or PurePosixPath(path).name == "manage.py" \
                and not any(skipped_folder(part) for part in PurePosixPath(path).parts[:-1]):
            roots.add(folder(path))
    for root in list(roots):
        src = (PurePosixPath(root) / "src").as_posix() if root else "src"
        if any(p.startswith(src + "/") and p.endswith("/__init__.py") for p in files):
            roots.add(src)
    return sorted(roots, key=lambda r: (-r.count("/") - (r != ""), r))


def dotted_names(sources, roots):
    """Each source file's module name (`shop.orders.views`), from the deepest root above it."""
    names = {}
    for path in sources:
        root = next(r for r in roots if r == "" or path.startswith(r + "/"))
        inside = PurePosixPath(path[len(root) + 1:] if root else path)
        parts = list(inside.with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        names[path] = ".".join(parts)
    return names


def top_packages(files, sources, roots):
    """Folders that are a package right under a root."""
    known = set(files)
    found = set()
    for path in sources:
        root = next(r for r in roots if r == "" or path.startswith(r + "/"))
        inside = PurePosixPath(path[len(root) + 1:] if root else path).parts
        if len(inside) > 1:
            top = (PurePosixPath(root) / inside[0]).as_posix() if root else inside[0]
            if is_package(known, top):
                found.add(top)
    return found


def marker_folders(source, files, sources):
    """Folders with their own pyproject.toml, setup.cfg or setup.py that hold sources, when there are several."""
    found = {folder(p) for p in files if is_marker(source, p)}
    found = {f for f in found if any(f == "" or s.startswith(f + "/") for s in sources)}
    return {f for f in found if f} if len(found) > 1 else set()


def owner(path, folders):
    inside = [f for f in folders if f and (path + "/").startswith(f + "/")]
    return max(inside, key=len) if inside else ""


def module_ids(folders, top_name):
    """Each folder's id: its path with any folder all of them share removed, as the other indexers do."""
    parts = {f: PurePosixPath(f).parts for f in folders if f}
    shared = 0
    while parts and all(len(p) > shared + 1 for p in parts.values()) and len({p[shared] for p in parts.values()}) == 1:
        shared += 1
    ids = {f: "/".join(p[shared:]) for f, p in parts.items()}
    if "" in folders:  # the files outside every package, named after the project unless a package has its name
        ids[""] = top_name if top_name not in ids.values() else "main"
    return ids


def project_name(source, files):
    """The name in the top pyproject.toml, or "main"."""
    if "pyproject.toml" in files:
        found = re.search(r'^\s*name\s*=\s*["\']([^"\']+)', (source / "pyproject.toml").read_text(errors="replace"), re.M)
        if found:
            return found[1]
    return "main"


def description(source, home):
    """The first plain paragraph of the module's README, or its package's docstring line."""
    for name in ("README.md", "README.rst", "README"):
        readme = source / home / name
        if readme.is_file():
            for paragraph in readme.read_text(errors="replace").split("\n\n"):
                text = " ".join(paragraph.split())
                if text and not text.startswith(("#", "|", "```", "<", "![", "=", "-", "..", "[!")):
                    return re.sub(r"[`*_]{1,3}([^`*_]+)[`*_]{1,3}", r"\1", text)
    return ""


def find_modules(source, files, sources, apps):
    """The modules, each {id, path, description, deps} (deps are added later), and each source file's module.
    `apps` are the Django apps' folders."""
    roots = import_roots(source, files)
    folders = set(apps) | marker_folders(source, files, sources) | top_packages(files, sources, roots)
    used = {owner(path, folders) for path in sources}
    ids = module_ids(used, project_name(source, files))
    modules = [dict(id=ids[home], path=home, description=description(source, home), deps=[])
               for home in sorted(used, key=lambda f: ids[f])]
    return modules, {path: ids[owner(path, folders)] for path in sources}


def package_of(path, module):
    """A file's package: its folder inside its module, as dotted words, starting with the module's name."""
    home = PurePosixPath(module["path"]) if module["path"] else PurePosixPath(".")
    inside = PurePosixPath(path).parent.relative_to(home) if module["path"] else PurePosixPath(path).parent
    return ".".join([module["id"].split("/")[-1]] + [p for p in inside.parts if p != "."])

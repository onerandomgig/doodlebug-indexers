"""The parts of a TypeScript repository: its source files, its packages (the modules) and their tsconfigs.

A module is a folder with a package.json, or one a tsconfig.json's `references` names, that holds
source files of its own. A file belongs to the deepest such folder above it. Files under none of them
belong to a module for the whole repository. A repository with one package is one module.
Workspaces need no reading of their own: each workspace is a folder with a package.json.
"""
from pathlib import Path, PurePosixPath
import json
import posixpath
import re
import subprocess

SOURCE = (".ts", ".tsx", ".mts", ".cts")
# Folders that hold no source of the repository's own, or only its tests and examples. Generated code,
# such as an API client made from an OpenAPI file, is read: it is what the program runs.
SKIPPED = {"node_modules", "dist", "build", "out", ".next", ".turbo", "coverage",
           "__tests__", "__mocks__", "test", "tests", "e2e", "fixtures", "vendor"}
TEST_FILE = re.compile(r"\.(test|spec|stories|e2e|pw|fixture)\.[mc]?tsx?$")
# A file that imports a test framework is a test, wherever it is kept.
TEST_IMPORT = re.compile(r"""^\s*import\b[^;]*?from\s+["'](@playwright/test|vitest|@jest/globals|node:test|@testing-library/[\w-]+)["']""", re.M)


def tracked(source):
    done = subprocess.run(["git", "-C", str(source), "ls-files", "-z"], capture_output=True, check=True)
    return [p for p in done.stdout.decode("utf-8", "replace").split("\0") if p]


def is_source(path):
    parts = PurePosixPath(path).parts
    if any(part in SKIPPED or part.startswith(".") for part in parts[:-1]):
        return False
    name = parts[-1]
    return name.endswith(SOURCE) and not name.endswith(".d.ts") and not TEST_FILE.search(name)


def source_files(files):
    return sorted(path for path in files if is_source(path))


def is_test(text):
    return TEST_IMPORT.search(text) is not None


def configs(files):
    """The repository's tsconfig files, shallowest first, outside the folders that are skipped."""
    found = [p for p in files if re.search(r"(^|/)tsconfig(\.[\w-]+)?\.json$", p)
             and not any(part in SKIPPED for part in PurePosixPath(p).parts[:-1])]
    return sorted(found, key=lambda p: (p.count("/"), p != PurePosixPath(p).with_name("tsconfig.json").as_posix(), p))


def read_json(path):
    """A package.json or tsconfig.json, which may have comments and trailing commas. {} when unreadable."""
    try:
        text = path.read_text()
    except OSError:
        return {}
    text = re.sub(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*[\s\S]*?\*/', lambda m: m[0] if m[0].startswith('"') else "", text)
    text = re.sub(r",(\s*[}\]])", r"\1", text)
    try:
        found = json.loads(text)
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def folder(path):
    """A path's folder in the repository: "" for its top."""
    parent = PurePosixPath(path).parent.as_posix()
    return "" if parent == "." else parent


def referenced(config, reference):
    """The folder a tsconfig `references` entry names, which may be the folder or a tsconfig in it."""
    target = posixpath.normpath(posixpath.join(folder(config) or ".", reference.get("path", "")))
    return folder(target) if target.endswith(".json") else ("" if target == "." else target)


def module_folders(source, files):
    """Folders that are a package or a referenced project, as paths in the repository ("" for its top)."""
    folders = {folder(p) for p in files if PurePosixPath(p).name == "package.json"
               and not any(part in SKIPPED for part in PurePosixPath(p).parts[:-1])}
    for config in configs(files):
        for reference in read_json(source / config).get("references", []):
            folders.add(referenced(config, reference))
    return folders


def owner(path, folders):
    """The deepest module folder above a file, or "" for the repository's top."""
    inside = [f for f in folders if f and (path + "/").startswith(f + "/")]
    return max(inside, key=len) if inside else ""


def plain(markdown):
    """A README paragraph as plain words."""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", markdown)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"[`*_]{1,3}([^`*_]+)[`*_]{1,3}", r"\1", text)
    return " ".join(text.split())


def description(home):
    about = read_json(home / "package.json").get("description")
    if about:
        return about
    readme = home / "README.md"
    paragraphs = readme.read_text(errors="replace").split("\n\n") if readme.is_file() else []
    return plain(next((p for p in paragraphs if p.strip() and not p.lstrip().startswith(("#", "|", "```", "<", "!["))), ""))


def module_ids(folders, top_name):
    """Each folder's id: its path with any folder all of them share removed, as the Kotlin indexer does."""
    parts = {f: PurePosixPath(f).parts for f in folders if f}
    shared = 0
    while parts and all(len(p) > shared + 1 for p in parts.values()) and len({p[shared] for p in parts.values()}) == 1:
        shared += 1
    ids = {f: "/".join(p[shared:]) for f, p in parts.items()}
    if "" in folders:
        # A root package (or the default "app") can have the same name as a child.
        root_id = top_name
        while root_id in ids.values():
            root_id += "-root"
        ids[""] = root_id
    return ids


def find_modules(source, files, sources):
    """The modules, each {id, path, description, deps}, and which module each source file is in."""
    folders = module_folders(source, files)
    used = {owner(path, folders) for path in sources}
    top = read_json(source / "package.json").get("name", "").split("/")[-1] or "app"
    ids = module_ids(used, top)
    names = {}
    for home in used:
        name = read_json(source / home / "package.json").get("name")
        if name:
            names[name] = home
    modules = []
    for home in sorted(used, key=lambda f: ids[f]):
        package = read_json(source / home / "package.json")
        deps = []
        for field, kind in (("dependencies", "implementation"), ("peerDependencies", "api"),
                            ("devDependencies", "compileOnly")):
            for name in package.get(field, {}) or {}:
                if name in names and names[name] != home:
                    deps.append(dict(name=ids[names[name]], kind=kind))
        config_path = (PurePosixPath(home) / "tsconfig.json").as_posix()
        for reference in read_json(source / config_path).get("references", []):
            target = referenced(config_path, reference)
            if target in ids and target != home and all(d["name"] != ids[target] for d in deps):
                deps.append(dict(name=ids[target], kind="implementation"))
        modules.append(dict(id=ids[home], path=home, description=description(source / home), deps=deps))
    file_modules = {path: ids[owner(path, folders)] for path in sources}
    return modules, file_modules, names


def import_paths(source, names):
    """How the repository's own packages are imported, as tsconfig `paths`, since a checkout has no
    node_modules for them: "@acme/core" is its src/index.ts (or index.ts), "@acme/core/x" is under src/."""
    paths = {}
    for name, home in names.items():
        home = source / home
        entries = [home / f for f in ("src/index.ts", "src/index.tsx", "index.ts", "index.tsx", "src/main.ts")]
        entry = next((str(e) for e in entries if e.is_file()), None)
        if entry:
            paths[name] = [entry]
        paths[name + "/*"] = [str(home / "src" / "*"), str(home / "*")]
    return paths


def package_of(path, home, module_id):
    """A file's package: its folder inside its module, as dotted words, starting with the module's name."""
    inside = PurePosixPath(path).parent.relative_to(home) if home else PurePosixPath(path).parent
    words = [module_id.split("/")[-1]] + [p for p in inside.parts if p != "."]
    return ".".join(words)


def folder_of(module_id, modules):
    return next(m["path"] for m in modules if m["id"] == module_id)


# ---------- a package's public API ----------

BUILT = re.compile(r"^(?:\./)?(?:dist|build|lib|out|esm|cjs)/")


def entry_sources(home, package, sources):
    """The source files a published package's entry points are built from: what `exports`, `module` and `main`
    name, from dist/index.js back to src/index.ts, else src/index.ts or index.ts. A private package (an app,
    a workspace tool) has none: nobody outside imports it."""
    if package.get("private"):
        return []
    named = []

    def add(value):
        if isinstance(value, str):
            named.append(value)
        elif isinstance(value, dict):  # conditions: {"import": ..., "types": ..., "default": ...}
            for condition in ("source", "types", "import", "module", "default", "require"):
                add(value.get(condition))
        elif isinstance(value, list):
            for item in value:
                add(item)

    exports = package.get("exports")
    if isinstance(exports, dict) and any(str(k).startswith(".") for k in exports):
        for key, value in exports.items():
            if key == "./package.json" or "*" in key:
                continue
            add(value)
    else:
        add(exports)
    for field in ("source", "module", "main", "types"):
        add(package.get(field))
    found = []
    for name in named + ["src/index.ts", "src/index.tsx", "index.ts"]:
        stem = re.sub(r"\.d\.ts$|\.(?:[mc]?js|jsx|tsx?)$", "", BUILT.sub("src/", name.removeprefix("./")))
        for path in (f"{stem}.ts", f"{stem}.tsx", f"{stem}/index.ts"):
            full = (PurePosixPath(home) / path).as_posix() if home else path
            if full in sources and full not in found:
                found.append(full)
                break
    return found


def public_api(source, modules, extracted_files, sources):
    """The functions each published package exports, as [{fn, name, package}]: what someone using the library
    calls. One exported under several names or by several entry points is listed once."""
    by_path = {f["path"]: f for f in extracted_files}
    source_set = set(sources)
    found, seen = [], set()
    for module in modules:
        package = read_json(source / module["path"] / "package.json")
        name = package.get("name") or module["id"]
        for path in entry_sources(module["path"], package, source_set):
            for exported, fn in sorted((by_path.get(path) or {}).get("exports", {}).items()):
                if fn not in seen:
                    seen.add(fn)
                    found.append(dict(fn=fn, name=exported, package=name))
    return found

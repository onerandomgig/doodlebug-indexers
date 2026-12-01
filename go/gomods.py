"""The parts of a Go repository: its source files and its modules.

A module is a folder with a go.mod. A file belongs to the deepest module above it; a file under none
is not read, since Go builds nothing outside a module. Inside a module, each package (a folder of
.go files) is the package level the viewer shows, named by its folders as dotted words.
Folders Go itself ignores are skipped: vendor, testdata, and any starting with _ or a dot.
"""
from pathlib import PurePosixPath
import re
import subprocess

SKIPPED = {"vendor", "testdata", "node_modules"}
# Code made by protoc for protocol buffers and gRPC: message types and stubs, read for their types but
# not shown. Other generated code, such as sqlc's queries, is what the program runs, and is read.
PROTOC = (".pb.go", ".pb.gw.go", ".pb.validate.go")


def tracked(source):
    done = subprocess.run(["git", "-C", str(source), "ls-files", "-z"], capture_output=True, check=True)
    return [p for p in done.stdout.decode("utf-8", "replace").split("\0") if p]


def skipped_folder(parts):
    return any(part in SKIPPED or part.startswith(("_", ".")) for part in parts)


def is_source(path):
    parts = PurePosixPath(path).parts
    name = parts[-1]
    return (name.endswith(".go") and not name.endswith("_test.go") and not name.endswith(PROTOC)
            and not skipped_folder(parts[:-1]))


def folder(path):
    parent = PurePosixPath(path).parent.as_posix()
    return "" if parent == "." else parent


def module_folders(files):
    """Folders holding a go.mod, as paths in the repository ("" for its top)."""
    return sorted({folder(p) for p in files if PurePosixPath(p).name == "go.mod"
                   and not skipped_folder(PurePosixPath(p).parts[:-1])})


def owner(path, folders):
    """The deepest module folder above a file, or None when it is in no module."""
    inside = [f for f in folders if f == "" or (path + "/").startswith(f + "/")]
    return max(inside, key=len) if inside else None


def source_files(files):
    """The .go files that are the repository's own code, each in a module."""
    folders = module_folders(files)
    return sorted(p for p in files if is_source(p) and owner(p, folders) is not None)


def read_go_mod(text):
    """The module's path and the modules it requires, from a go.mod's text."""
    text = re.sub(r"//[^\n]*", "", text)
    path = (re.search(r"^\s*module\s+\"?([^\s\"]+)", text, re.M) or [None, ""])[1]
    required = set(re.findall(r"^\s*require\s+([^\s(]+)\s", text, re.M))
    for block in re.findall(r"^\s*require\s*\((.*?)\)", text, re.S | re.M):
        required.update(line.split()[0] for line in block.splitlines() if line.split())
    return path, required


def plain(markdown):
    """A README paragraph as plain words."""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", markdown)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"[`*_]{1,3}([^`*_]+)[`*_]{1,3}", r"\1", text)
    return " ".join(text.split())


def description(home):
    for name in ("README.md", "readme.md", "README"):
        readme = home / name
        if readme.is_file():
            paragraphs = readme.read_text(errors="replace").split("\n\n")
            return plain(next((p for p in paragraphs if p.strip()
                               and not p.lstrip().startswith(("#", "|", "```", "<", "![", "[!", "-", "*"))), ""))
    return ""


def last_word(module_path):
    """The name a module path ends with, passing over a major version: example.com/shop/v2 is shop."""
    words = [w for w in module_path.split("/") if w]
    while len(words) > 1 and re.fullmatch(r"v\d+", words[-1]):
        words.pop()
    return words[-1] if words else "app"


def module_ids(folders, paths):
    """Each folder's id: its path with any folder all of them share removed, as the other indexers do.
    The repository's top module is named by its module path's last word."""
    parts = {f: PurePosixPath(f).parts for f in folders if f}
    shared = 0
    while parts and all(len(p) > shared + 1 for p in parts.values()) and len({p[shared] for p in parts.values()}) == 1:
        shared += 1
    ids = {f: "/".join(p[shared:]) for f, p in parts.items()}
    if "" in folders:
        ids[""] = last_word(paths[""])
    return ids


def find_modules(source, files, sources):
    """The modules that hold source files, each {id, path, description, deps}, and each file's module."""
    folders = module_folders(files)
    used = sorted({owner(p, folders) for p in sources})
    read = {f: read_go_mod((source / f / "go.mod").read_text(errors="replace")) for f in used}
    paths = {f: read[f][0] for f in used}
    ids = module_ids(used, paths)
    by_path = {path: f for f, path in paths.items()}
    modules = []
    for home in sorted(used, key=lambda f: ids[f]):
        deps = [dict(name=ids[by_path[p]], kind="implementation") for p in sorted(read[home][1])
                if p in by_path and by_path[p] != home]
        modules.append(dict(id=ids[home], path=home, description=description(source / home), deps=deps))
    file_modules = {p: ids[owner(p, folders)] for p in sources}
    return modules, file_modules, used


def package_of(path, home, module_id):
    """A file's package: its folder inside its module, as dotted words, starting with the module's name."""
    inside = PurePosixPath(path).parent.relative_to(home) if home else PurePosixPath(path).parent
    return ".".join([module_id.split("/")[-1]] + [p for p in inside.parts if p != "."])

"""Running the indexer's reader: finding the Go toolchain, and building the reader once.

The reader is the Go program in reader/ and frameworks/, pinned by go.mod and go.sum beside this file
(golang.org/x/tools for go/packages, go/ssa and the call graph). It is built once with the machine's
`go`, into this folder's bin/, or under ATLAS_HOME when that is set (the desktop app's own files cannot
be written), and built again only when its source changes. Building it the first time downloads
golang.org/x/tools through the module proxy. Reading a repository asks `go` for its packages, which
downloads the repository's own dependencies the first time, unless they are vendored.
"""
from pathlib import Path
import hashlib
import os
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
NEEDS = "Reading Go needs the Go toolchain, 1.25 or later. Install it from go.dev/dl and index again."


def go():
    """The `go` to run, from PATH or a usual place. Stops with a reason when there is none."""
    found = shutil.which("go")
    if found:
        return found
    for candidate in ["/usr/local/go/bin/go", "/opt/homebrew/bin/go", *sorted(Path.home().glob("sdk/go*/bin/go"), reverse=True)]:
        if Path(candidate).is_file():
            return str(candidate)
    raise SystemExit(NEEDS)


def fingerprint():
    """A short hash of the reader's source, so a changed reader is built again."""
    digest = hashlib.sha256()
    for path in sorted([HERE / "go.mod", HERE / "go.sum", *HERE.glob("reader/*.go"), *HERE.glob("frameworks/*.go")]):
        digest.update(path.name.encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()[:12]


def install_home():
    home = os.environ.get("ATLAS_HOME")
    return Path(home).expanduser() / "indexers" / "go" if home else HERE / "bin"


def reader():
    """The reader, built if it is not there yet."""
    built = install_home() / f"reader-{fingerprint()}"
    if built.is_file():
        return built
    print("Step: Building the Go reader", flush=True)
    built.parent.mkdir(parents=True, exist_ok=True)
    partial = built.with_name(built.name + ".partial")
    env = dict(os.environ, GOFLAGS="-mod=readonly", GOWORK="off", CGO_ENABLED="0")
    done = subprocess.run([go(), "build", "-trimpath", "-o", str(partial), "./reader"], cwd=HERE, env=env,
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit("The Go reader could not be built:\n" + done.stderr.strip())
    partial.rename(built)
    return built


def environment(vendored):
    """The environment the reader runs `go` in. Without a vendor folder, missing go.sum lines are filled
    in, which only ever touches the build's temporary checkout."""
    env = dict(os.environ, PATH=str(Path(go()).parent) + os.pathsep + os.environ.get("PATH", ""))
    if not vendored:
        env["GOFLAGS"] = "-mod=mod"
    return env


def run_reader(request, vendored):
    """Read the repository a request describes. The reader's own messages are the build's."""
    subprocess.run([str(reader()), str(request)], check=True, env=environment(vendored))


def start_regions():
    """Start the reader answering code_regions requests on its standard input, one per line."""
    return subprocess.Popen([str(reader()), "regions"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

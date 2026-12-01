"""Running the indexer's Node scripts: finding Node, and installing the one package they need.

The TypeScript compiler is pinned in package.json and package-lock.json beside this file. It is installed
once, with `npm ci`, into this folder, or into the Code Atlas folder when ATLAS_HOME is set and it is not
here already (the desktop app's own files cannot be written). That is the only time indexing goes to the
network.
"""
from pathlib import Path
import json
import os
import shutil
import subprocess

HERE = Path(__file__).resolve().parent


def node():
    """The `node` to run, from PATH or a usual place. Stops with a reason when there is none."""
    found = shutil.which("node")
    if found:
        return found
    for candidate in ["/opt/homebrew/bin/node", "/usr/local/bin/node",
                      *sorted(Path.home().glob(".nvm/versions/node/*/bin/node"), reverse=True)]:
        if Path(candidate).is_file():
            return str(candidate)
    raise SystemExit("Reading TypeScript needs Node.js 20 or later. Install it and index again.")


def install_home():
    """Where the compiler is installed: beside this file when it is there already (or there is no ATLAS_HOME),
    else under ATLAS_HOME."""
    home = os.environ.get("ATLAS_HOME")
    return HERE if installed(HERE) or not home else Path(home).expanduser() / "indexers" / "typescript"


def pinned_version():
    return json.loads((HERE / "package.json").read_text())["dependencies"]["typescript"]


def installed(home):
    found = home / "node_modules" / "typescript" / "package.json"
    return found.is_file() and json.loads(found.read_text())["version"] == pinned_version()


def ensure_compiler():
    """Install the pinned TypeScript compiler if it is not there yet, and return the folder it is in."""
    home = install_home()
    if installed(home):
        return home
    print("Step: Installing the TypeScript compiler", flush=True)
    home.mkdir(parents=True, exist_ok=True)
    if home != HERE:
        for name in ("package.json", "package-lock.json"):
            shutil.copyfile(HERE / name, home / name)
    npm = str(Path(node()).with_name("npm")) if Path(node()).with_name("npm").exists() else "npm"
    subprocess.run([npm, "ci", "--no-audit", "--no-fund", "--ignore-scripts"], cwd=home, check=True,
                   stdout=subprocess.DEVNULL)
    return home


def environment():
    return dict(os.environ, ATLAS_TYPESCRIPT_HOME=str(ensure_compiler()))


def heap():
    """Node's flag for how much memory the type checker may use. Node stops at about 4 GB by default, and a
    large repository needs more (OpenClaw's 50,000 files take about 8): half this machine's memory, at most 16 GB."""
    try:
        memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError):
        return []
    megabytes = min(16 * 1024, memory // 2 // (1024 * 1024))
    return [f"--max-old-space-size={megabytes}"] if megabytes > 4096 else []


def run_script(script, *args):
    """Run one of this folder's scripts to the end, its output shown as the build's."""
    subprocess.run([node(), *heap(), str(HERE / script), *map(str, args)], check=True, env=environment())


def start_script(script):
    """Start one of this folder's scripts that answers requests on its standard input, one per line."""
    return subprocess.Popen([node(), *heap(), str(HERE / script)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True, env=environment())

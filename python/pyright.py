"""Pyright's language server, run headless: "go to definition" for every call site.

Pyright is pinned in package.json and package-lock.json beside this file and installed once, with
`npm ci`, into this folder, or into the Code Atlas folder when ATLAS_HOME is set and it is not here
already (the desktop app's own files cannot be written). That is the only time indexing goes to the
network. It needs Node.js, as the TypeScript indexer does.

The server is given no Python environment, so it knows the standard library (from its own typeshed) and
the repository, and nothing the repository installs. A call into Django or requests is named by
resolve.py from the import it comes through.
"""
from pathlib import Path
import json
import os
import queue
import shutil
import subprocess
import threading
from functools import lru_cache
from urllib.parse import unquote, urlparse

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
    raise SystemExit("Reading Python needs Node.js 18 or later, for Pyright. Install it and index again.")


def pinned_version():
    return json.loads((HERE / "package.json").read_text())["dependencies"]["pyright"]


def installed(home):
    found = home / "node_modules" / "pyright" / "package.json"
    return found.is_file() and json.loads(found.read_text())["version"] == pinned_version()


def install_home():
    home = os.environ.get("ATLAS_HOME")
    return HERE if installed(HERE) or not home else Path(home).expanduser() / "indexers" / "python"


def ensure_pyright():
    """Install the pinned Pyright if it is not there yet, and return its language server's script."""
    home = install_home()
    if not installed(home):
        print("Step: Installing Pyright", flush=True)
        home.mkdir(parents=True, exist_ok=True)
        if home != HERE:
            for name in ("package.json", "package-lock.json"):
                shutil.copyfile(HERE / name, home / name)
        npm = Path(node()).with_name("npm")
        subprocess.run([str(npm) if npm.exists() else "npm", "ci", "--no-audit", "--no-fund", "--ignore-scripts"],
                       cwd=home, check=True, stdout=subprocess.DEVNULL)
    return home / "node_modules" / "pyright" / "langserver.index.js"


class Server:
    """One language server over a checkout. `extra_paths` are the folders imports start from."""

    def __init__(self, root, extra_paths):
        self.root = Path(root)
        self.settings = {"python": {"pythonPath": str(self.root / ".no-python"), "analysis": {
            "extraPaths": [str(self.root / p) for p in extra_paths if p], "diagnosticMode": "openFilesOnly",
            "typeCheckingMode": "off", "autoSearchPaths": True, "useLibraryCodeForTypes": True}}}
        self.process = subprocess.Popen([node(), "--max-old-space-size=8192", str(ensure_pyright()), "--stdio"],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.answers = {}
        self.arrived = threading.Condition()
        self.outgoing = queue.Queue()
        threading.Thread(target=self.read, daemon=True).start()
        threading.Thread(target=self.write, daemon=True).start()
        self.next_id = 1
        self.request("initialize", dict(processId=os.getpid(), rootUri=self.root.as_uri(),
                                        capabilities={"workspace": {"configuration": True}},
                                        workspaceFolders=[dict(uri=self.root.as_uri(), name="repository")]))
        self.notify("initialized", {})
        self.notify("workspace/didChangeConfiguration", dict(settings=self.settings))

    # ---------- the protocol ----------

    def write(self):
        while True:
            message = self.outgoing.get()
            body = json.dumps(message).encode()
            try:
                self.process.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
                self.process.stdin.flush()
            except (BrokenPipeError, ValueError):
                return

    def read(self):
        stream = self.process.stdout
        while True:
            length = None
            while True:
                line = stream.readline()
                if not line:
                    with self.arrived:
                        self.arrived.notify_all()
                    return
                if line in (b"\r\n", b"\n"):
                    break
                if line.lower().startswith(b"content-length:"):
                    length = int(line.split(b":")[1])
            message = json.loads(stream.read(length))
            if message.get("method") and "id" in message:  # the server asks something of us
                self.outgoing.put(dict(jsonrpc="2.0", id=message["id"], result=self.reply(message)))
            elif "id" in message:
                with self.arrived:
                    self.answers[message["id"]] = message
                    self.arrived.notify_all()

    def reply(self, message):
        if message["method"] == "workspace/configuration":
            return [self.settings.get((item.get("section") or "python").split(".")[0], self.settings)
                    for item in message["params"]["items"]]
        return None

    def notify(self, method, params):
        self.outgoing.put(dict(jsonrpc="2.0", method=method, params=params))

    def send(self, method, params):
        request_id = self.next_id
        self.next_id += 1
        self.outgoing.put(dict(jsonrpc="2.0", id=request_id, method=method, params=params))
        return request_id

    def wait(self, request_id):
        with self.arrived:
            while request_id not in self.answers:
                if self.process.poll() is not None:
                    raise SystemExit("Pyright stopped while reading the code.")
                self.arrived.wait(5)
            return self.answers.pop(request_id)

    def request(self, method, params):
        return self.wait(self.send(method, params)).get("result")

    # ---------- what the indexer asks ----------

    def definitions(self, path, code, positions):
        """For each (line from 0, UTF-16 column) in one file, where the name there is declared, as a list of
        (absolute path, line from 1, UTF-16 column)."""
        uri = (self.root / path).as_uri()
        self.notify("textDocument/didOpen", dict(textDocument=dict(uri=uri, languageId="python", version=1, text=code)))
        ids = [self.send("textDocument/definition", dict(textDocument=dict(uri=uri),
                                                         position=dict(line=line, character=col)))
               for line, col in positions]
        found = []
        for request_id in ids:
            answer = self.wait(request_id).get("result") or []
            places = []
            for place in answer if isinstance(answer, list) else [answer]:
                target = place.get("uri") or place.get("targetUri")
                where = (place.get("targetSelectionRange") or place.get("range"))["start"]
                if target and target.startswith("file://"):
                    places.append((uri_path(target), where["line"] + 1, where["character"]))
            found.append(places)
        self.notify("textDocument/didClose", dict(textDocument=dict(uri=uri)))
        return found

    def close(self):
        try:
            self.request("shutdown", None)
            self.notify("exit", None)
            self.process.wait(timeout=10)
        except Exception:
            pass
        if self.process.poll() is None:
            self.process.kill()


@lru_cache(maxsize=None)
def uri_path(uri):
    return str(Path(unquote(urlparse(uri).path)).resolve())

"""Turn what the reader read into the facts indexers/README.md describes: files, types, functions, routes."""
from pathlib import PurePosixPath

from gomods import package_of

LAYERS = ["REST API", "Service", "Model", "Data access", "Database", "Integration", "Wiring"]


# Names supply an architectural lens. The type checker's resolved calls supply independent evidence.
def file_layer(path):
    low = path.lower()
    parts = set(PurePosixPath(low).parts[:-1])
    name = PurePosixPath(low).name.split(".")[0]
    if parts & {"migrations", "migration", "migrate"}:
        return "Database"
    if parts & {"handler", "handlers", "api", "routes", "router", "routers", "controller", "controllers", "httpapi",
                "rest", "transport", "endpoints"} or name.endswith(("handler", "handlers", "routes", "router", "routers",
                                                                     "controller", "controllers", "endpoints")):
        return "REST API"
    if parts & {"store", "stores", "storage", "repository", "repositories", "repo", "db", "database", "dal", "dao",
                "postgres", "mysql", "sqlite", "sqlc", "queries", "persistence"} \
            or name.endswith(("repository", "repo", "store", "dao", "queries", "query")) or name == "db":
        return "Data access"
    if parts & {"model", "models", "domain", "entity", "entities", "types", "schema"} \
            or name in ("model", "models", "types", "entity", "entities"):
        return "Model"
    if parts & {"client", "clients", "integrations", "adapters", "providers", "gateway"} \
            or name.endswith(("client", "provider", "adapter", "gateway", "sdk")):
        return "Integration"
    if name in ("main", "wire", "wire_gen", "bootstrap", "config", "setup"):
        return "Wiring"
    return "Service"


# Packages whose calls reach a database, a Redis server or another service over HTTP, by import path.
BOUNDARIES = {
    "Database": ["database/sql", "github.com/jmoiron/sqlx", "github.com/jackc/pgx", "github.com/lib/pq",
                 "gorm.io/gorm", "github.com/jinzhu/gorm", "go.mongodb.org/mongo-driver", "github.com/go-sql-driver/mysql",
                 "github.com/mattn/go-sqlite3", "modernc.org/sqlite", "entgo.io/ent", "github.com/uptrace/bun",
                 "github.com/go-pg/pg", "go.etcd.io/bbolt", "github.com/gocql/gocql"],
    "Redis": ["github.com/redis/go-redis", "github.com/go-redis/redis", "github.com/gomodule/redigo",
              "github.com/redis/rueidis"],
    "HTTP client": ["github.com/go-resty/resty", "github.com/hashicorp/go-retryablehttp"],
}
# The standard library's client: the calls that send a request, not the ones that build one.
HTTP_CALLS = {"net/http.Get", "net/http.Post", "net/http.PostForm", "net/http.Head", "net/http.Client.Do",
              "net/http.Client.Get", "net/http.Client.Post", "net/http.Client.PostForm", "net/http.Client.Head"}


def package_path(name):
    """The import path a call's name starts with: github.com/redis/go-redis/v9 for ...v9.cmdable.Get."""
    slash = name.rfind("/")
    dot = name.find(".", slash + 1)
    return name[:dot] if dot > 0 else name


def under(path, root):
    return path == root or path.startswith(root + "/")


def boundary(name):
    if name in HTTP_CALLS:
        return "HTTP client"
    path = package_path(name)
    return next((category for category, roots in BOUNDARIES.items() if any(under(path, r) for r in roots)), None)


def characters(code):
    """The reader counts positions in bytes of UTF-8; Python counts characters. Map one to the other."""
    if code.isascii():
        return int
    positions = []
    for index, ch in enumerate(code):
        positions.extend([index] * len(ch.encode("utf-8")))
    positions.append(len(code))
    return lambda n: positions[n] if 0 <= n < len(positions) else len(code)


def read_files(source, read, modules, file_modules):
    homes = {m["id"]: m["path"] for m in modules}
    files = []
    for f in read["files"]:
        module = file_modules[f["path"]]
        files.append(dict(path=f["path"], module=module, package=package_of(f["path"], homes[module], module),
                          layer=file_layer(f["path"]), code=(source / f["path"]).read_text(errors="replace")))
    return files


def place(record, files):
    pos = characters(files[record["file"]]["code"])
    record["start"], record["end"] = pos(record["start"]), pos(record["end"])


def read_types(read, files):
    types = read["types"]
    for t in types:
        place(t, files)
        t["layer"] = "Model" if t["kind"] == "type" else files[t["file"]]["layer"]
    return types


def read_functions(read, files, types):
    functions = read["functions"]
    for f in functions:
        place(f, files)
        if f["name"] in ("main", "init") and f["owner"] is None and f["outer"] is None:
            f["layer"] = "Wiring"
        elif f["outer"] is not None:
            f["layer"] = functions[f["outer"]]["layer"]  # a function literal is part of the function it is in
        elif f["owner"] is not None and types[f["owner"]]["kind"] != "interface":
            f["layer"] = types[f["owner"]]["layer"]
        else:
            f["layer"] = files[f["file"]]["layer"]
        external, boundaries = [], []
        for call in f["external"]:
            category = boundary(call[0])
            if category:
                boundaries.append([category, call[0], call[1]])
            else:
                external.append(call)
        f["external"], f["boundaries"] = external, boundaries
    return functions


def read_apis(read, functions, files):
    """The reader's routes as use cases: one per method and path a handler serves."""
    apis, seen = [], set()
    for route in read["routes"]:
        edges = route["edges"]
        # gin's router.POST("", h) and router.POST("/", h) serve one path: one use case.
        key = (route["method"], route["path"], tuple((to, kind) for to, _line, kind in edges))
        if key in seen:
            continue
        seen.add(key)
        handler = functions[route["handler"]] if route["handler"] >= 0 else None
        summary = (handler.get("doc") or "").split(". ")[0].rstrip(".") if handler else ""
        external, boundaries = [], []
        for call in route["external"]:
            category = boundary(call[0])
            (boundaries.append([category, call[0], call[1]]) if category else external.append(call))
        name = f"{route['method']} {route['path']}"
        apis.append(dict(method=route["method"], path=route["path"], name=name, summary=summary,
                         module=files[route["file"]]["module"], fn=route["fn"], file=route["file"],
                         line=route["line"], endLine=route["endLine"], edges=edges,
                         boundaries=boundaries, external=external))
    return apis

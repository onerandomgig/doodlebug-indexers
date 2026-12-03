"""Turn what extract.mjs read into the facts indexers/README.md describes: files, types and functions."""
from pathlib import PurePosixPath
import re

from packages import folder_of, package_of

LAYERS = ["REST API", "UI", "Service", "Model", "Data access", "Database", "Integration", "Wiring"]

# Names supply an architectural lens. The checker's resolved calls supply independent evidence.
def file_layer(path):
    low = path.lower()
    name = PurePosixPath(low).name.split(".")[0]
    parts = PurePosixPath(low).parts
    if re.search(r"(^|/)(app/(.+/)?route\.[mc]?tsx?|pages/api/)", low):
        return "REST API"
    if low.endswith(".tsx"):
        return "UI"
    if {"api", "routes", "controllers"} & set(parts[:-1]) or name.endswith(("routes", "router", "controller", "handlers")):
        return "REST API"
    if "migrations" in parts:
        return "Database"
    if {"db", "database", "repositories", "prisma", "dal"} & set(parts[:-1]) \
            or name.endswith(("repository", "repo", "store", "dao", "schema", "db")):
        return "Data access"
    if {"types", "models", "schemas", "entities", "domain"} & set(parts[:-1]) or name in ("types", "models", "model") \
            or ".types." in low:
        return "Model"
    if {"clients", "integrations", "adapters", "providers"} & set(parts[:-1]) \
            or name.endswith(("client", "provider", "adapter", "sdk", "gateway")):
        return "Integration"
    if {"components", "hooks", "pages", "views", "screens", "ui"} & set(parts[:-1]):
        return "UI"
    if name in ("main", "server", "app", "cli", "bootstrap", "start") or ".config." in low or name == "config":
        return "Wiring"
    return "Service"


# Packages whose calls reach a database, a Redis server or another service over HTTP.
BOUNDARIES = {
    "Database": {"pg", "postgres", "mysql", "mysql2", "better-sqlite3", "sqlite3", "@prisma/client", "drizzle-orm",
                 "kysely", "knex", "typeorm", "mongodb", "mongoose", "sequelize", "@neondatabase/serverless",
                 "@vercel/postgres", "@supabase/supabase-js", "@planetscale/database", "@libsql/client"},
    "Redis": {"ioredis", "redis", "@redis/client", "@upstash/redis"},
    "HTTP client": {"axios", "got", "node-fetch", "undici", "ky", "superagent", "ofetch"},
}
FETCH = {"fetch", "window.fetch", "globalThis.fetch", "http.request", "https.request", "http.get", "https.get"}


def package_root(name):
    """The package a call's name starts with: "drizzle-orm" for "drizzle-orm/node-postgres.select"."""
    head = name.split(".")[0]
    parts = head.split("/")
    return "/".join(parts[:2]) if head.startswith("@") else parts[0]


# Drizzle's column builders, such as `serial("id").primaryKey()`, describe a table; they do not reach it.
SCHEMA_ONLY = {"drizzle-orm/pg-core", "drizzle-orm/mysql-core", "drizzle-orm/sqlite-core"}


def boundary(name):
    if name in FETCH:
        return "HTTP client"
    if name.split(".")[0] in SCHEMA_ONLY:
        return None
    root = package_root(name)
    return next((category for category, packages in BOUNDARIES.items() if root in packages), None)


def offsets(code):
    """extract.mjs counts positions in UTF-16 units; Python counts characters. Map one to the other."""
    if not any(ord(c) > 65535 for c in code):
        return int
    positions = []
    for index, ch in enumerate(code):
        positions.extend([index] * (2 if ord(ch) > 65535 else 1))
    positions.append(len(code))
    return lambda n: positions[n] if 0 <= n < len(positions) else n


def written_name(functions, types, index):
    """The name a call to this function is written with, as atlas/background.py works it out."""
    f = functions[index]
    if f["name"] == "<init>" and f["owner"] is not None:
        return types[f["owner"]]["name"]
    return re.sub(r"^<[gs]et-(.+)>$", r"\1", f["name"])


def read_files(source, extracted, modules, file_modules):
    files = []
    for f in extracted["files"]:
        path = f["path"]
        module = file_modules[path]
        files.append(dict(path=path, module=module, package=package_of(path, folder_of(module, modules), module),
                          layer=file_layer(path), code=(source / path).read_text(errors="replace")))
    return files


def place(record, files):
    """Positions from UTF-16 units into the file's characters."""
    pos = offsets(files[record["file"]]["code"])
    record["start"], record["end"] = pos(record["start"]), pos(record["end"])
    return pos


def read_types(extracted, files):
    types = extracted["types"]
    for t in types:
        place(t, files)
        t["layer"] = "Model" if t["kind"] in ("interface", "type", "enum_class") else files[t["file"]]["layer"]
    return types


def read_functions(extracted, files, types):
    functions = extracted["functions"]
    for f in functions:
        pos = place(f, files)
        if f.get("topLevel"):
            f["layer"] = "Wiring"
        elif f["owner"] is not None:
            f["layer"] = types[f["owner"]]["layer"] if types[f["owner"]]["kind"] != "interface" else files[f["file"]]["layer"]
        else:
            f["layer"] = files[f["file"]]["layer"]
        calls, boundaries, external = [], [], []
        for site in f["sites"]:
            site["start"], site["end"] = pos(site["start"]), pos(site["end"])
            if site["target"] is not None:
                calls.append((site["target"], site["line"], site["kind"]))
            elif site["kind"] != "reference" and site["name"]:
                category = boundary(site["name"])
                if category:
                    boundaries.append((category, site["name"], site["line"]))
                else:
                    external.append((site["name"], site["line"], site["kind"]))
        f["calls"] = [list(e) for e in dict.fromkeys(calls)]
        f["boundaries"] = [list(e) for e in dict.fromkeys(boundaries)]
        f["external"] = [list(e) for e in dict.fromkeys(external)]
    for f in functions:
        handed = {(s["line"], written_name(functions, types, s["target"]))
                  for s in f["sites"] if s["handedOver"] and s["target"] is not None}
        if handed:
            f["handedOver"] = sorted([line, name] for line, name in handed)
    return functions


def link_top_levels(extracted, functions):
    """Importing a file runs its top level. A file nothing imports is where the program starts: its
    top level is an entry point, as `main` is in Kotlin (atlas/background.py). A file that exports something
    is written to be imported: a component nobody uses yet, or a settings file a tool loads, such as
    `vite.config.ts`. It starts nothing, so it is not one."""
    top = {f["file"]: i for i, f in enumerate(functions) if f.get("topLevel")}
    imported = set()
    for index, file in enumerate(extracted["files"]):
        imported.update(file["imports"])
        if index in top:
            for target in file["imports"]:
                if target in top and target != index:
                    functions[top[index]]["calls"].append([top[target], 1, "call"])
    for file, fid in top.items():
        if file not in imported and not extracted["files"][file].get("exportsSomething"):
            functions[fid]["entry"] = True


def finish(functions):
    """Drop what only this indexer needed."""
    for f in functions:
        for key in ("sites", "models", "topLevel", "useServer"):
            f.pop(key, None)

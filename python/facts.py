"""Layers from file names, and which calls out of the repository reach a database, Redis or another service."""
from pathlib import PurePosixPath

LAYERS = ["REST API", "UI", "Service", "Model", "Data access", "Database", "Integration", "Wiring"]


# Names supply an architectural lens. The language server's resolved calls supply independent evidence.
def file_layer(path):
    parts = PurePosixPath(path.lower()).parts
    name = PurePosixPath(parts[-1]).stem
    folders = set(parts[:-1])
    if name in ("views", "apis", "api", "routes", "routers", "endpoints", "urls", "viewsets", "resources") \
            or folders & {"views", "api", "apis", "routes", "routers", "endpoints"} or name.endswith(("_views", "_api", "_routes")):
        return "REST API"
    if name in ("models", "schemas", "serializers", "entities", "types", "dto", "dtos", "forms", "enums") \
            or folders & {"models", "schemas", "serializers", "entities", "domain"}:
        return "Model"
    if name in ("selectors", "queries", "repository", "repositories", "crud", "dao", "db", "database", "managers") \
            or folders & {"repositories", "db", "dal", "crud"} or name.endswith(("_repository", "_repo", "_dao")):
        return "Data access"
    if name in ("client", "clients", "integrations", "gateway", "sdk") or folders & {"clients", "integrations", "adapters"} \
            or name.endswith(("_client", "_gateway", "_sdk")):
        return "Integration"
    if name in ("admin", "templatetags") or folders & {"templatetags", "templates", "widgets"}:
        return "UI"
    if name in ("settings", "config", "conf", "apps", "wsgi", "asgi", "manage", "main", "app", "celery", "__main__",
                "setup", "gunicorn") or folders & {"settings", "config"} or name.endswith(("_settings", "_config")):
        return "Wiring"
    return "Service"


# Packages whose calls reach a database, a Redis server or another service over HTTP.
BOUNDARIES = {
    "Database": ("sqlite3", "psycopg2", "psycopg", "asyncpg", "pymysql", "MySQLdb", "mysql.connector", "sqlalchemy",
                 "sqlmodel", "pymongo", "motor", "peewee", "tortoise", "databases", "aiosqlite", "django.db.connection",
                 "django.db.connections", "cx_Oracle", "oracledb", "duckdb"),
    "Redis": ("redis", "aioredis", "django_redis", "valkey"),
    "HTTP client": ("requests", "httpx", "aiohttp", "urllib.request", "urllib3", "http.client", "pycurl", "treq"),
}
# Calls that describe a table or build a query rather than reach the database: `Column(...)`, `select(User)`.
BUILDERS = {"Column", "Field", "ForeignKey", "relationship", "mapped_column", "Mapped", "declarative_base",
            "DeclarativeBase", "select", "insert", "update", "delete", "and_", "or_", "func", "col", "text",
            "Table", "MetaData", "Index", "UniqueConstraint", "create_engine", "sessionmaker", "Relationship",
            "String", "Integer", "Boolean", "DateTime", "Text", "Float", "Numeric", "JSON", "Enum", "where",
            "order_by", "limit", "offset", "join", "outerjoin", "filter_by", "group_by", "values", "returning"}


def boundary(name):
    """The category of a call named from outside the repository, or None. A builder is one called on a module
    (`sqlalchemy.select`), or on what one built (`sqlalchemy.select.where`), not on a session or connection (`sqlalchemy.orm.Session.delete`)."""
    parts = name.split(".")
    if any(part in BUILDERS and (n == 0 or not parts[n - 1][:1].isupper()) for n, part in enumerate(parts)):
        return None
    for category, packages in BOUNDARIES.items():
        if any(name == p or name.startswith(p + ".") for p in packages):
            return category
    return None


def external_module(path):
    """The dotted module a library or stub file outside the repository is: `json` for .../stdlib/json/__init__.pyi."""
    parts = PurePosixPath(path).parts
    for anchor in ("stdlib", "site-packages", "dist-packages"):
        if anchor in parts:
            inside = list(parts[len(parts) - parts[::-1].index(anchor):])
            break
    else:
        if "stubs" in parts:  # typeshed's third-party stubs: stubs/<distribution>/<package>/...
            inside = list(parts[len(parts) - parts[::-1].index("stubs") + 1:])
        else:
            inside = list(parts[-1:])
    if not inside:
        return ""
    inside[-1] = inside[-1].rsplit(".", 1)[0]
    if inside[-1] == "__init__":
        inside.pop()
    module = ".".join(inside)
    return "" if module == "builtins" else module

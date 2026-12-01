"""What the adapters share: use cases shaped as indexers/README.md's `apis`, the objects a framework makes
(an app, a router, a scheduler) and the names they are held by, and paths."""
import ast
import re

from program import names_of
from walk import FUNCTION

HTTP_METHODS = ["get", "post", "put", "patch", "delete", "head", "options"]


def first_sentence(doc):
    return " ".join((doc or "").split()).split(". ")[0].rstrip(".")


def label(program, fid):
    f = program.functions[fid]
    return f["name"] if f["owner"] is None else f"{program.types[f['owner']]['name']}.{f['name']}"


def function_api(program, method, path, fid, line=None, end_line=None, holder=None, edges=None, **more):
    """One use case. By default its handler is a whole function the framework calls, as FastAPI calls a
    decorated def: that call is its first step. A route registered by a call, as Django's `path()` is,
    passes the registering function as `holder`, the call's lines and the calls it makes."""
    f = program.functions[fid]
    holder = fid if holder is None else holder
    return dict(method=method, path=path, name=f"{method} {path}", summary=first_sentence(f.get("doc")),
                module=program.module_of(program.functions[holder]["file"]), fn=holder,
                file=program.functions[holder]["file"], line=line or f["line"], endLine=end_line or f["endLine"],
                edges=edges if edges is not None else [[fid, f["line"], "call"]], boundaries=[], external=[], **more)


def background(program, fid, actor, title=None):
    """Work a framework starts itself (a task a worker takes, a job on a schedule, a command run by hand),
    shaped as atlas/background.py shapes what it finds: named after the function."""
    name = title or label(program, fid)
    return function_api(program, actor.upper(), name, fid, kind="background", actor=actor, title=name)


def own_statements(body):
    """A scope's statements, nested blocks included, but not those of a def, class or lambda inside it."""
    stack = list(body)
    while stack:
        node = stack.pop(0)
        yield node
        for field in ("body", "orelse", "finalbody", "handlers"):
            for child in getattr(node, field, []) if not isinstance(node, FUNCTION + (ast.ClassDef,)) else []:
                if isinstance(child, ast.excepthandler):
                    stack.extend(child.body)
                elif isinstance(child, ast.stmt):
                    stack.append(child)


def scopes(program):
    """Each place code is written: (file, function index or None for the top of the file, statements)."""
    for file, text in enumerate(program.texts):
        if text.tree is not None:
            yield file, None, list(own_statements(text.tree.body))
    for fid, f in enumerate(program.functions):
        if f["node"] is not None:
            yield f["file"], fid, list(own_statements(f["node"].body))


def calls_in(statements):
    """The calls written in these statements, outside any def inside them."""
    for statement in statements:
        if isinstance(statement, FUNCTION + (ast.ClassDef,)):
            continue
        for field, value in ast.iter_fields(statement):
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, ast.AST) and not isinstance(item, ast.stmt):
                    yield from (n for n in ast.walk(item) if isinstance(n, ast.Call))


def what(program, file, scope, names):
    """What dotted names mean in a scope: in a function, or at the top of a file."""
    if scope is not None:
        return program.symbols.in_function(scope, names)
    return program.symbols.lookup(program.paths[file], names)


class Made:
    """The objects some framework calls make, `app = FastAPI()`, and where each is held: found by the
    value node that makes it, from a top-level name, a name inside a function, or an import of either."""

    def __init__(self, program, makes):
        self.program = program
        self.calls = {}  # id(call node) -> (file, scope, call node, the maker's dotted name)
        self.locals = {}  # (function, name) -> call node
        for file, scope, statements in scopes(program):
            for statement in statements:
                if not isinstance(statement, (ast.Assign, ast.AnnAssign)) or not isinstance(statement.value, ast.Call):
                    continue
                names = names_of(statement.value.func)
                found = what(program, file, scope, names) if names else None
                if found and found[0] == "external" and makes(found[1]):
                    self.calls[id(statement.value)] = (file, scope, statement.value, found[1])
                    targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                    for target in targets:
                        if isinstance(target, ast.Name) and scope is not None:
                            self.locals[(scope, target.id)] = statement.value

    def held_by(self, file, scope, node):
        """The object an expression names, as the id of the call that made it, or None."""
        names = names_of(node)
        if not names:
            return None
        functions = self.program.functions
        while scope is not None and len(names) == 1:
            if (scope, names[0]) in self.locals:
                return id(self.locals[(scope, names[0])])
            if names[0] in functions[scope]["locals"]:
                return None
            scope = functions[scope]["outer"]
        found = self.program.symbols.lookup(self.program.paths[file], names)
        if found and found[0] == "value" and id(found[2]) in self.calls:
            return id(found[2])
        return None


def is_from(package, *names):
    """A test for a maker's dotted name: from this package, with one of these last names."""
    return lambda dotted: dotted.split(".")[0] == package and dotted.split(".")[-1] in names


def call_name(node):
    """The last name of a call's callee: `register` for `router.register(...)`."""
    func = node.func
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")


def joined(*parts):
    """Path parts joined with one slash between each: ("/api", "/users/") is "/api/users/"."""
    path = ""
    for part in parts:
        if not part:
            continue
        path = path.rstrip("/") + "/" + part.lstrip("/") if path else part
    return "/" + path.lstrip("/") if path else "/"


def angle_params(path):
    """`/users/<int:id>` as `/users/{id}`, the way OpenAPI and the other indexers write a path parameter."""
    return re.sub(r"<(?:[^:<>]+:)?(\w+)>", r"{\1}", path)

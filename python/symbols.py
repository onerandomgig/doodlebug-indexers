"""What a name in a file stands for, from the file's own top-level statements and its imports.

The framework adapters and the model reader need this for names written at the top of a file, such as
`path("users/", views.user_list)`, `router.register("orders", OrderViewSet)` or `User.objects.filter()`.
It follows imports between the repository's files, `from .views import user_list` and `import shop.views`,
and names anything imported from outside the repository by its dotted path, `django.db.models.Model`.
Calls inside function bodies are the language server's to resolve (resolve.py), not this.

A lookup answers one of:
    ("function", index)  ("class", index)  ("module", path)
    ("value", path, node)      a top-level assignment, `router = DefaultRouter()`, node being its value
    ("external", "a.b.c")      something from outside the repository
or None when the name is not known.
"""
import ast

from walk import FUNCTION


class Symbols:
    def __init__(self, program):
        self.program = program
        self.files = {}  # dotted module name -> path
        for path, dotted in program.dotted.items():
            self.files.setdefault(dotted, path)
        self.bindings = {}
        self.stars = {}
        self.methods = {}  # class index -> name -> function index
        self.nested = {}  # (function index, name) -> the def of that name inside it
        for fid, f in enumerate(program.functions):
            if f["owner"] is not None:
                self.methods.setdefault(f["owner"], {}).setdefault(written(f["name"]), fid)
            elif f["outer"] is not None:
                self.nested.setdefault((f["outer"], f["name"]), fid)
        self.inner_classes = {(t["parent"], t["name"]): i for i, t in enumerate(program.types) if t["parent"] is not None}
        for index, text in enumerate(program.texts):
            self.bindings[text.path], self.stars[text.path] = self.read_bindings(index, text)

    # ---------- what each file binds ----------

    def read_bindings(self, index, text):
        names, stars = {}, []
        if text.tree is None:
            return names, stars
        for node in top_statements(text.tree.body):
            if isinstance(node, FUNCTION):
                names[node.name] = ("function", self.program.function_by_node[id(node)])
            elif isinstance(node, ast.ClassDef):
                names[node.name] = ("class", self.program.class_by_node[id(node)])
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.asname:
                        names[alias.asname] = ("module", alias.name)
                    else:
                        names[alias.name.split(".")[0]] = ("module", alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                module = self.absolute(text.path, node.level, node.module)
                for alias in node.names:
                    if alias.name == "*":
                        stars.append(module)
                    else:
                        names[alias.asname or alias.name] = ("from", module, alias.name)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        names[target.id] = ("value", text.path, node.value)
        return names, stars

    def absolute(self, path, level, module):
        """The dotted name a relative import means: `from ..core import x` in shop/orders/views.py is shop.core."""
        if not level:
            return module or ""
        here = self.program.dotted[path].split(".")
        is_package = path.endswith("__init__.py")
        base = here if is_package else here[:-1]
        base = base[:len(base) - (level - 1)] if level > 1 else base
        return ".".join(base + ([module] if module else []))

    # ---------- lookups ----------

    def lookup(self, path, names, seen=()):
        """What `names` (["views", "user_list"]) mean at the top of the file at `path`."""
        if not names or (path, names[0]) in seen or len(seen) > 12:
            return None
        seen = seen + ((path, names[0]),)
        bound = self.bindings.get(path, {}).get(names[0])
        if bound is None:
            for module in self.stars.get(path, []):
                if module in self.files:
                    found = self.lookup(self.files[module], names, seen)
                    if found:
                        return found
            return None
        kind = bound[0]
        if kind == "module":
            return self.in_module(bound[1], names[1:], seen)
        if kind == "from":
            module, name = bound[1], bound[2]
            if module + "." + name in self.files:
                return self.in_module(module + "." + name, names[1:], seen)
            if module in self.files:
                return self.lookup(self.files[module], [name] + names[1:], seen)
            return ("external", ".".join([module, name] + names[1:]))
        if kind == "class":
            return self.in_class(bound[1], names[1:]) if len(names) > 1 else bound
        if kind == "function":
            return bound if len(names) == 1 else None
        return ("value", bound[1], bound[2]) if len(names) == 1 else self.in_value(bound, names[1:], seen)

    def in_module(self, module, rest, seen):
        if module not in self.files:
            return ("external", ".".join([module] + rest))
        if not rest:
            return ("module", self.files[module])
        if module + "." + rest[0] in self.files:
            return self.in_module(module + "." + rest[0], rest[1:], seen)
        return self.lookup(self.files[module], rest, seen)

    def in_class(self, type_index, rest):
        """A name on a class: a method (its own or one it inherits from the repository's classes) or a nested class."""
        name = rest[0]
        for owner in self.lineage(type_index):
            method = self.methods.get(owner, {}).get(name)
            if method is not None:
                return ("function", method) if len(rest) == 1 else None
            inner = self.inner_classes.get((owner, name))
            if inner is not None:
                return ("class", inner) if len(rest) == 1 else self.in_class(inner, rest[1:])
            value = class_attribute(self.program.types[owner]["node"], name)
            if value is not None:
                path = self.program.texts[self.program.types[owner]["file"]].path
                # `objects = OrderManager()`: Order.objects.overdue() is the manager's method.
                return ("value", path, value) if len(rest) == 1 else self.in_value(("value", path, value), rest[1:], ())
        return None

    def in_value(self, bound, rest, seen):
        """`settings.API_PREFIX` where `settings = Settings()`: a class attribute of what the value was made from."""
        _, path, node = bound
        if isinstance(node, ast.Call):
            made = self.lookup(path, call_chain(node.func), seen)
            if made and made[0] == "class":
                return self.in_class(made[1], rest)
        return None

    def bases(self, type_index):
        """A class's bases: ("class", index) for the repository's own, ("external", name) for others."""
        t = self.program.types[type_index]
        path = self.program.texts[t["file"]].path
        found = []
        for base in t["node"].bases:
            names = call_chain(base.value if isinstance(base, ast.Subscript) else base)
            hit = self.lookup(path, names) if names else None
            if hit is None and names and t["parent"] is not None:
                hit = self.in_class(t["parent"], names) if len(names) == 1 else None
            found.append(hit if hit and hit[0] in ("class", "external") else ("external", ".".join(names or ["?"])))
        return found

    def lineage(self, type_index, seen=None):
        """The class and the repository's classes it inherits from, nearest first."""
        seen = seen if seen is not None else []
        if type_index in seen:
            return seen
        seen.append(type_index)
        for kind, base in self.bases(type_index):
            if kind == "class":
                self.lineage(base, seen)
        return seen

    def ancestry(self, type_index):
        """Every base a class has, as dotted names for outside ones and class indexes for the repository's."""
        found = []
        for owner in self.lineage(type_index):
            found.append(("class", owner))
            found.extend(b for b in self.bases(owner) if b[0] == "external")
        return found

    def in_function(self, fid, names):
        """What `names` mean inside a function: `self.x` on its class, a def inside it, or the file's top level."""
        functions = self.program.functions
        f = functions[fid]
        if not names:
            return None
        if names[0] in ("self", "cls") and len(names) > 1:
            owner = f["owner"] if f["owner"] is not None else enclosing_owner(functions, fid)
            return self.in_class(owner, names[1:]) if owner is not None else None
        scope = fid
        while scope is not None:
            here = functions[scope]
            if names[0] in here["locals"]:
                inner = self.nested.get((scope, names[0]))
                return ("function", inner) if inner is not None and len(names) == 1 else None
            scope = here["outer"]
        return self.lookup(self.program.texts[f["file"]].path, names)


def written(name):
    return {"<init>": "__init__"}.get(name, name[5:-1] if name.startswith(("<get-", "<set-")) else name)


def enclosing_owner(functions, fid):
    outer = functions[fid]["outer"]
    while outer is not None:
        if functions[outer]["owner"] is not None:
            return functions[outer]["owner"]
        outer = functions[outer]["outer"]
    return None


def top_statements(body):
    """A file's top-level statements, including those under `if`, `try` and `with` at the top."""
    for node in body:
        if isinstance(node, (ast.If, ast.Try, ast.With)):
            yield from top_statements(node.body)
            yield from top_statements(getattr(node, "orelse", []))
            for handler in getattr(node, "handlers", []):
                yield from top_statements(handler.body)
            yield from top_statements(getattr(node, "finalbody", []))
        else:
            yield node


def call_chain(node):
    """Names of a plain dotted expression, or None."""
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, ast.Attribute):
        inner = call_chain(node.value)
        return inner + [node.attr] if inner else None
    return None


def class_attribute(node, name):
    """The value a class body gives a name, `db_table = "orders"`, or None."""
    for statement in node.body:
        if isinstance(statement, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in statement.targets):
            return statement.value
        if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name) \
                and statement.target.id == name and statement.value is not None:
            return statement.value
    return None

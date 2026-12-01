"""Declarations and call sites, read from one file's syntax tree with the ast module.

Every class is a type with a constructor, `<init>`: its `__init__`, or one standing for the class when
it has none. Every def is a function; a method's owner is its class, and a def inside another def has
that one as its `outer`. A property is `<get-name>`, its setter `<set-name>`. Code that runs when the
file is imported (statements outside any def, decorators, class bodies) is the file's `<top level>`.

Each call is a site the language server is asked about later (resolve.py). A name passed as an argument,
`path("x/", views.home)` or `scheduler.add_job(sweep)`, is kept as a possible reference.
"""
import ast

FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
ENUM_BASES = {"Enum", "IntEnum", "StrEnum", "Flag", "IntFlag", "TextChoices", "IntegerChoices", "Choices"}


def simple_type(node):
    """A parameter's annotation as one simple name: `User` for `models.User`, `User|None` for `User | None`."""
    if node is None:
        return "Any"
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):
        return simple_type(node.value)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return simple_type(node.left) + "|" + simple_type(node.right)
    if isinstance(node, ast.Constant):
        return "None" if node.value is None else str(node.value).split("[")[0].split(".")[-1].strip() or "Any"
    return "Any"


def decorator_names(node):
    """The last name of each decorator: `property`, `shared_task`, `get` for `@app.get("/")`."""
    names = []
    for d in node.decorator_list:
        target = d.func if isinstance(d, ast.Call) else d
        names.append(target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", ""))
    return names


def is_method(node, owner):
    return owner is not None and "staticmethod" not in decorator_names(node)


def parameters(node, owner):
    """A def's parameters in order, without self or cls."""
    a = node.args
    found = [*a.posonlyargs, *a.args, *([a.vararg] if a.vararg else []), *a.kwonlyargs, *([a.kwarg] if a.kwarg else [])]
    if is_method(node, owner) and (a.posonlyargs or a.args):
        found = found[1:]
    return found


def parameter_types(node, owner):
    return [simple_type(p.annotation) for p in parameters(node, owner)]


def function_name(node, owner):
    """The name a def goes by in the index: `<init>` for __init__, `<get-x>` and `<set-x>` for a property."""
    if owner is not None and node.name == "__init__":
        return "<init>"
    for d in node.decorator_list:
        if isinstance(d, ast.Name) and d.id in ("property", "cached_property"):
            return f"<get-{node.name}>"
        if isinstance(d, ast.Attribute) and d.attr in ("cached_property",):
            return f"<get-{node.name}>"
        if isinstance(d, ast.Attribute) and d.attr == "setter":
            return f"<set-{node.name}>"
    return node.name


def first_line(node):
    """Where a declaration starts as written: its first decorator."""
    return min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])


def chain(node):
    """The names an expression is written with: ["self", "repo", "save"] for self.repo.save, with "()" where
    a call is in between (["get_user_model", "()", "objects"]). None for anything else."""
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, ast.Attribute):
        inner = chain(node.value)
        return inner + [node.attr] if inner is not None else None
    if isinstance(node, ast.Call):
        inner = chain(node.func)
        return inner + ["()"] if inner is not None else None
    if isinstance(node, ast.Subscript):
        inner = chain(node.value)
        return inner + ["[]"] if inner is not None else None
    return None


def token(node):
    """The name token a call's callee ends with, as (line, byte column), or None: `save` in `self.repo.save`."""
    if isinstance(node, ast.Name):
        return node.lineno, node.col_offset
    if isinstance(node, ast.Attribute):
        return node.end_lineno, node.end_col_offset - len(node.attr.encode())
    return None


def assigned_names(body):
    """The names a def's own statements bind (not those of a def or class inside it)."""
    names = set()
    stack = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, FUNCTION + (ast.ClassDef,)):
            names.add(node.name)
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update((a.asname or a.name).split(".")[0] for a in node.names)
        stack.extend(ast.iter_child_nodes(node))
    return names


class FileWalk:
    def __init__(self, program, file):
        self.program, self.file = program, file
        self.text = program.texts[file]
        self.dotted = program.dotted[self.text.path]
        self.top = None
        self.span = None  # the top level's first and last character, over the statements that make calls

    def run(self):
        if self.text.tree is None:
            return
        for statement in self.text.tree.body:
            self.statement(statement, holder=None, owner=None)
        if self.top is not None:
            self.place_top_level()

    # ---------- declarations ----------

    def add_type(self, node, owner):
        types = self.program.types
        bases = [self.text.source(b) for b in node.bases]
        last = {b.split(".")[-1].split("[")[0] for b in bases}
        kind = ("enum_class" if last & ENUM_BASES else "interface" if "Protocol" in last
                else "abstract_class" if last & {"ABC", "ABCMeta"} else "class")
        qualified = (types[owner]["qualified"] if owner is not None else self.dotted) + "." + node.name
        start = self.text.offset(first_line(node), node.col_offset)
        types.append(dict(file=self.file, name=node.name, qualified=qualified, kind=kind, parent=owner,
                          supers=bases, doc=ast.get_docstring(node) or "", line=first_line(node),
                          endLine=node.end_lineno, start=start,
                          end=self.text.offset(node.end_lineno, node.end_col_offset), node=node))
        self.program.class_by_node[id(node)] = len(types) - 1
        return len(types) - 1

    def add_function(self, node, name, owner, outer, types, range_node=None):
        """One function. `range_node` is what its text spans when that is not its def (a class's stand-in <init>)."""
        functions = self.program.functions
        span = range_node or node
        owner_name = self.program.types[owner]["name"] + "." if owner is not None else ""
        key = f"{self.dotted}.{owner_name}{name}({','.join(types)})"
        n = 2
        while key in self.program.keys:
            key = f"{self.dotted}.{owner_name}{name}#{n}({','.join(types)})"
            n += 1
        self.program.keys.add(key)
        line = first_line(span)
        is_def = isinstance(node, FUNCTION)
        functions.append(dict(
            file=self.file, name=name, key=key, owner=owner, outer=outer,
            doc=(ast.get_docstring(node) or "") if is_def else "",
            line=line, endLine=span.end_lineno,
            start=self.text.offset(line, span.col_offset),
            end=self.text.offset(span.end_lineno, span.end_col_offset),
            takesFunction=is_def and any(simple_type(p.annotation) == "Callable" for p in parameters(node, owner)),
            node=node if is_def else None, sites=[], references=[],
            locals=assigned_names(node.body) | {p.arg for p in parameters(node, None)} if is_def else set()))
        index = len(functions) - 1
        if is_def:
            self.program.function_by_node[id(node)] = index
        return index

    def top_level(self):
        if self.top is None:
            self.top = self.program.new_top_level(self.file)
        return self.top

    def place_top_level(self):
        fn = self.program.functions[self.top]
        if self.span is None:
            first = min((s["line"] for s in fn["sites"]), default=1)
            self.span = (self.text.offset(first, 0), self.text.offset(first, len(self.text.lines[first - 1].encode())))
        fn["start"], fn["end"] = self.span
        fn["line"] = self.text.code.count("\n", 0, fn["start"]) + 1
        fn["endLine"] = self.text.code.count("\n", 0, max(fn["start"], fn["end"] - 1)) + 1

    # ---------- statements ----------

    def statement(self, node, holder, owner):
        """`holder` is the function whose code this is (None: the top level); `owner` the class being declared."""
        if isinstance(node, ast.ClassDef):
            return self.visit_class(node, holder, owner)
        if isinstance(node, FUNCTION):
            return self.visit_function(node, holder, owner)
        calls_before = self.count_sites(holder)
        for field, value in ast.iter_fields(node):
            items = value if isinstance(value, list) else [value]
            for item in items:
                if isinstance(item, ast.stmt):
                    self.statement(item, holder, owner)
                elif isinstance(item, ast.excepthandler):
                    self.expression(item.type, holder)
                    for inner in item.body:
                        self.statement(inner, holder, owner)
                elif isinstance(item, ast.match_case):
                    self.expression(item.guard, holder)
                    for inner in item.body:
                        self.statement(inner, holder, owner)
                elif isinstance(item, (ast.expr, ast.withitem, ast.keyword, ast.comprehension)):
                    self.expression(item, holder)
        if holder is None and owner is None and self.count_sites(None) > calls_before \
                and not isinstance(node, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
            self.extend_span(node)

    def count_sites(self, holder):
        if holder is None:
            return len(self.program.functions[self.top]["sites"]) if self.top is not None else 0
        return len(self.program.functions[holder]["sites"])

    def extend_span(self, node):
        start = self.text.offset(node.lineno, node.col_offset)
        end = self.text.offset(node.end_lineno, node.end_col_offset)
        self.span = (min(start, self.span[0]), max(end, self.span[1])) if self.span else (start, end)

    def visit_class(self, node, holder, owner):
        # Decorators, bases and the class body run where the class statement does.
        for item in [*node.decorator_list, *node.bases, *node.keywords]:
            self.expression(item, holder)
        type_index = self.add_type(node, owner)
        written = next((s for s in node.body if isinstance(s, FUNCTION) and s.name == "__init__"), None)
        outer = holder
        if written is None:
            init = self.add_function(node, "<init>", type_index, outer, [], range_node=node)
            self.program.inits[type_index] = init
        for statement in node.body:
            if statement is written:
                self.program.inits[type_index] = self.visit_function(statement, holder, type_index)
            else:
                self.statement(statement, holder, type_index)

    def visit_function(self, node, holder, owner):
        a = node.args
        for item in [*node.decorator_list, *a.defaults, *[d for d in a.kw_defaults if d is not None]]:
            self.expression(item, holder)
        index = self.add_function(node, function_name(node, owner), owner, holder, parameter_types(node, owner))
        for statement in node.body:
            self.statement(statement, index, None)
        return index

    # ---------- calls ----------

    def expression(self, node, holder, handed=False):
        if node is None:
            return
        stack = [(node, handed)]
        while stack:
            item, inside = stack.pop()
            if isinstance(item, ast.Call):
                self.call(item, holder, inside)
                for arg in [*item.args, *[k.value for k in item.keywords]]:
                    # A lambda given to a call runs when its receiver runs it, not here.
                    stack.append((arg, inside or isinstance(arg, ast.Lambda)))
                stack.append((item.func, inside))
                continue
            stack.extend((child, inside) for child in ast.iter_child_nodes(item))

    def call(self, node, holder, handed):
        fid = holder if holder is not None else self.top_level()
        place = token(node.func)
        fn = self.program.functions[fid]
        site = dict(line=node.lineno, chain=chain(node.func), node=node, handed=handed)
        if place:
            line, col = place
            site.update(line=line, token=(line - 1, self.text.utf16(line, col)))
        fn["sites"].append(site)
        for arg in [*node.args, *[k.value for k in node.keywords]]:
            if isinstance(arg, (ast.Name, ast.Attribute)):
                fn["references"].append(dict(line=arg.lineno, node=arg, chain=chain(arg), call=node))

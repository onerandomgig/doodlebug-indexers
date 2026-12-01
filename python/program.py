"""Everything read from one checkout, shared by the reader, the resolver, the models and the framework adapters."""
import ast

from sources import dotted_names
from text import Text


class Program:
    def __init__(self, source, paths, roots):
        self.source = source
        self.paths = paths
        self.roots = roots
        self.texts = [Text(p, (source / p).read_text(errors="replace")) for p in paths]
        self.index = {p: i for i, p in enumerate(paths)}
        self.dotted = dotted_names(paths, roots)
        self.types, self.functions = [], []
        self.keys = set()
        self.function_by_node, self.class_by_node = {}, {}
        self.inits = {}  # class index -> its <init>
        self.top_levels = {}  # file index -> its <top level>
        self.symbols = None  # set once every file is read
        self.file_modules = {}  # path -> module id, set once the modules are known

    def new_top_level(self, file):
        """The function for code that runs when a file is imported. Its place is set once the file is read."""
        key = f"{self.dotted[self.paths[file]]}.<top level>()"
        self.keys.add(key)
        self.functions.append(dict(file=file, name="<top level>", key=key, owner=None, outer=None, doc="",
                                   line=1, endLine=1, start=0, end=0, takesFunction=False, topLevel=True,
                                   node=None, sites=[], references=[], locals=set()))
        self.top_levels[file] = len(self.functions) - 1
        return self.top_levels[file]

    def top_level(self, file):
        """A file's top level, made at its first line when nothing at the top of the file makes a call."""
        if file not in self.top_levels:
            fid = self.new_top_level(file)
            text = self.texts[file]
            self.functions[fid].update(start=0, end=len(text.lines[0]) if text.lines else 0)
        return self.top_levels[file]

    def add_call(self, holder, target, line, kind="call", handed=False):
        """A call an adapter found, such as a Celery worker running a task or manage.py running a command."""
        fn = self.functions[holder]
        fn.setdefault("added", []).append([target, line, kind])
        if handed:
            fn.setdefault("handed", set()).add((line, target))

    def module_of(self, file):
        return self.file_modules[self.paths[file]]

    def path_of(self, fid):
        return self.paths[self.functions[fid]["file"]]

    def holder_of(self, file, node):
        """The function a statement at the top of a file belongs to, or the function a def is."""
        return self.function_by_node.get(id(node), self.top_level(file))

    def init_of(self, type_index):
        return self.inits[type_index]

    def string(self, file, node, depth=0):
        """The text a string expression is known to have: a literal, an f-string of known parts, a constant
        or a settings attribute. None when it is worked out at run time."""
        if depth > 8 or node is None:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.JoinedStr):
            parts = []
            for value in node.values:
                if isinstance(value, ast.Constant):
                    parts.append(str(value.value))
                else:
                    inner = self.string(file, value.value, depth + 1)
                    if inner is None:
                        return None
                    parts.append(inner)
            return "".join(parts)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = self.string(file, node.left, depth + 1), self.string(file, node.right, depth + 1)
            return left + right if left is not None and right is not None else None
        names = names_of(node)
        if names:
            found = self.symbols.lookup(self.paths[file], names)
            if found and found[0] == "value":
                return self.string(self.index[found[1]], found[2], depth + 1)
        return None

    def strings(self, file, node):
        """The strings in a list or tuple literal, such as `methods=["GET", "POST"]`."""
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            found = [self.string(file, item) for item in node.elts]
            return [s for s in found if s is not None]
        single = self.string(file, node)
        return [single] if single is not None else []


def names_of(node):
    """The names of a plain dotted expression, `settings.API_V1_STR`, or None."""
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, ast.Attribute):
        inner = names_of(node.value)
        return inner + [node.attr] if inner else None
    return None


def keyword(call, name):
    return next((k.value for k in call.keywords if k.arg == name), None)


def argument(call, position, name=None):
    """A call's argument, by position or keyword."""
    if name is not None:
        found = keyword(call, name)
        if found is not None:
            return found
    return call.args[position] if len(call.args) > position and not isinstance(call.args[position], ast.Starred) else None

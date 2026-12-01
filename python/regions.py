"""code_regions for atlas/changes.py: where functions and route handlers are in one file's text, read with
the ast module alone, since the text may be code as it was before a commit, which no language server saw.

Functions are named as walk.py names them, so today's match. Handlers are what can be read from one file:
a function decorated with a route (`@app.get("/x")`, `@bp.route("/x")`), which is its own handler, and
each `path()` or `re_path()` in a urls.py, which the file's top level registers.
"""
import ast
import io
import tokenize
from pathlib import PurePosixPath

from sources import is_source
from walk import FUNCTION, first_line, function_name, parameter_types

ROUTE_DECORATORS = {"get", "post", "put", "patch", "delete", "head", "options", "route", "api_route"}


def code_regions(path, text):
    """{functions, handlers, quiet} for a Python file's text, or None for a file this indexer does not read."""
    if not is_source(path):
        return None
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return dict(functions=[], handlers=[], quiet=[])
    functions, handlers = [], []

    def visit(body, owner, outer):
        for node in body:
            if isinstance(node, ast.ClassDef):
                visit(node.body, node.name, outer)
            elif isinstance(node, FUNCTION):
                name = function_name(node, owner)
                found = dict(name=name, owner=owner, outer=outer, types=parameter_types(node, owner),
                             first=first_line(node), last=node.end_lineno)
                functions.append(found)
                for route in route_decorators(node):
                    handlers.append(dict(route, function=name, first=found["first"], last=found["last"]))
                visit(node.body, None, name)
            else:
                for field in ("body", "orelse", "finalbody"):
                    visit(getattr(node, field, []), owner, outer)
                for handler in getattr(node, "handlers", []):
                    visit(handler.body, owner, outer)

    visit(tree.body, None, None)
    if PurePosixPath(path).name == "urls.py":
        handlers += url_patterns(tree)
    return dict(functions=functions, handlers=handlers, quiet=quiet_lines(text))


def route_decorators(node):
    for decorator in node.decorator_list:
        if isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute) \
                and decorator.func.attr in ROUTE_DECORATORS and decorator.args \
                and isinstance(decorator.args[0], ast.Constant) and isinstance(decorator.args[0].value, str):
            method = decorator.func.attr
            yield dict(method="ANY" if method in ("route", "api_route") else method.upper(), path=decorator.args[0].value)


def url_patterns(tree):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) in ("path", "re_path", "url") \
                and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            found.append(dict(method="ANY", path=node.args[0].value, function="<top level>",
                              first=node.lineno, last=node.end_lineno))
    return sorted(found, key=lambda h: h["first"])


def quiet_lines(text):
    """Lines with no code on them: only space or a comment."""
    code = set()
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT,
                              tokenize.ENDMARKER):
                continue
            code.update(range(token.start[0], token.end[0] + 1))
    except (tokenize.TokenError, SyntaxError):
        return []
    total = text.count("\n") + 1
    return [line for line in range(1, total + 1) if line not in code]

"""Where each function and route handler sits in a Kotlin file, read from the file's text alone.

atlas/changes.py needs this for code as it was before a commit, which the compiler never saw:
a line a commit removed is placed in the function, or the route handler, that held it.

Strings and comments are blanked first, so a brace inside them is not counted. Then each `fun`
is followed to the end of its body: a block body ends at its matching brace, an expression body
where the expression ends. A route handler is the lambda given to `get("/path") { ... }` and the
like, so it is found the same way, by matching braces from the call.
"""
import re

MODIFIERS = {
    "public", "private", "protected", "internal", "open", "final", "abstract", "override", "suspend",
    "inline", "operator", "infix", "tailrec", "external", "actual", "expect", "const", "lateinit",
}
METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}
# A line that ends like this carries its expression onto the next line.
CARRIES_ON = ("=", "(", "[", ",", "+", "-", "*", "/", "%", ".", ":", "&&", "||", "->", "{")
# A line that starts like this continues the expression on the line before.
CONTINUES = (".", "?.", "?:", "&&", "||", "else", "catch", "finally", "as ", "as?", ":", "->")


# ---------- blanking strings and comments ----------

def blank(text):
    """The text with comments and the insides of strings and character literals turned to spaces.

    Line breaks and quote marks stay, so offsets and line numbers do not move. A name in backticks
    keeps its place but loses its punctuation, so `returns {} on empty`() reads as one word.
    Also returns each string's opening quote mapped to its closing one, since a string that runs
    over several lines is one piece of an expression.
    """
    out = list(text)
    strings = {}

    def wipe(first, last, filler=" "):
        for k in range(first, last):
            if out[k] != "\n":
                out[k] = filler

    i, n = 0, len(text)
    while i < n:
        if text.startswith("//", i):
            end = text.find("\n", i)
            end = n if end < 0 else end
            wipe(i, end)
            i = end
        elif text.startswith("/*", i):
            end = comment_end(text, i)
            wipe(i, end)
            i = end
        elif text.startswith('"""', i):
            end = string_end(text, i + 3, '"""')
            wipe(i + 3, max(i + 3, end - 3))
            strings[i] = end - 1
            i = end
        elif text[i] == '"':
            end = string_end(text, i + 1, '"')
            wipe(i + 1, max(i + 1, end - 1))
            strings[i] = end - 1
            i = end
        elif text[i] == "'":
            end = char_end(text, i)
            wipe(i + 1, max(i + 1, end - 1))
            i = end
        elif text[i] == "`":
            end = text.find("`", i + 1)
            end = n if end < 0 else end + 1
            wipe(i + 1, end - 1, "_")
            i = end
        else:
            i += 1
    return "".join(out), strings


def comment_end(text, i):
    """Where a block comment that starts at i ends. Kotlin block comments nest."""
    depth, i = 0, i
    while i < len(text):
        if text.startswith("/*", i):
            depth, i = depth + 1, i + 2
        elif text.startswith("*/", i):
            depth, i = depth - 1, i + 2
            if depth == 0:
                return i
        else:
            i += 1
    return len(text)


def string_end(text, i, quote):
    """Where a string ends, given the position just inside its opening quote.

    A template such as "${user.name("x")}" holds code, and its own strings, so it is skipped whole.
    """
    while i < len(text):
        if quote == '"' and text[i] == "\\":
            i += 2
        elif text.startswith("${", i):
            i = template_end(text, i + 2)
        elif text.startswith(quote, i):
            i += len(quote)
            # A raw string may end with more quote marks than three; the last three close it.
            while quote == '"""' and i < len(text) and text[i] == '"':
                i += 1
            return i
        elif quote == '"' and text[i] == "\n":
            return i  # an unclosed string stops at the end of its line
        else:
            i += 1
    return len(text)


def template_end(text, i):
    """Where the code in a ${...} template ends, given the position just inside it."""
    depth = 1
    while i < len(text):
        if text.startswith('"""', i):
            i = string_end(text, i + 3, '"""')
        elif text[i] == '"':
            i = string_end(text, i + 1, '"')
        elif text[i] == "{":
            depth, i = depth + 1, i + 1
        elif text[i] == "}":
            depth, i = depth - 1, i + 1
            if depth == 0:
                return i
        else:
            i += 1
    return len(text)


def char_end(text, i):
    """Where a character literal such as '{' or '\\n' ends."""
    if text.startswith("\\", i + 1):
        end = text.find("'", i + 2)
    else:
        end = i + 2
    return end + 1 if 0 <= end < len(text) and text[end] == "'" else i + 1


# ---------- brackets and where things end ----------

def bracket_pairs(shape):
    """Each opening bracket's position mapped to its closing one, and the other way round."""
    pairs, stack = {}, []
    for i, c in enumerate(shape):
        if c in "([{":
            stack.append(i)
        elif c in ")]}":
            want = "([{"[")]}".index(c)]
            # A stray closer is skipped rather than allowed to unbalance everything after it.
            if stack and shape[stack[-1]] == want:
                first = stack.pop()
                pairs[first] = i
                pairs[i] = first
    return pairs


def line_before(shape, i):
    """The text of the line holding i, up to i, with trailing spaces dropped."""
    return shape[shape.rfind("\n", 0, i) + 1:i].rstrip()


def next_word(shape, i):
    """The text from i to the end of its line with leading spaces dropped."""
    end = shape.find("\n", i)
    return shape[i:end if end >= 0 else len(shape)].lstrip()


def head_end(shape, pairs, i):
    """After a declaration's name and parameters: where its body starts, or where it stops without one.

    Returns ("{", position of the brace), ("=", position of the equals sign) or (None, end).
    A return type, supertypes or a where clause may run onto further lines.
    """
    while i < len(shape):
        c = shape[i]
        if c in "([" and i in pairs:
            i = pairs[i] + 1
        elif c == "{":
            return "{", i
        elif c == "=" and shape[i + 1:i + 2] != "=" and shape[i - 1:i] not in ("!", "<", ">", "="):
            return "=", i
        elif c in "};)]":
            return None, i
        elif c == "\n":
            before = line_before(shape, i)
            after = next_word(shape, i + 1)
            if not (before.endswith((",", ":")) or after.startswith(("{", "=", ":", ",", ".", "<", "where", "->"))):
                return None, i
            i += 1
        else:
            i += 1
    return None, len(shape)


def expression_end(shape, pairs, strings, i):
    """Where an expression that starts at i ends: at a line break it does not carry over,
    at a semicolon, or at a bracket that closes one opened before it."""
    started = False
    while i < len(shape):
        c = shape[i]
        if c in "([{":
            if i not in pairs:
                return len(shape)
            i, started = pairs[i] + 1, True
        elif c == '"' and i in strings:
            i, started = strings[i] + 1, True
        elif c in ")]};":
            return i
        elif c == "\n":
            before = line_before(shape, i)
            after = next_word(shape, i + 1)
            if started and not before.endswith(CARRIES_ON) and not after.startswith(CONTINUES):
                return i
            i += 1
        else:
            started = started or not c.isspace()
            i += 1
    return len(shape)


def last_code(shape, end):
    """The position of the last character of code before `end`."""
    i = end - 1
    while i > 0 and shape[i].isspace():
        i -= 1
    return i


def first_of_declaration(shape, pairs, at):
    """Where a declaration really starts: back over its modifiers and annotations, so
    `@Test private fun x()` starts at the annotation. A comment above it is not included."""
    start = at
    i = at
    while True:
        j = i - 1
        while j >= 0 and shape[j].isspace():
            j -= 1
        if j < 0:
            return start
        if shape[j] == ")" and j in pairs:
            # The arguments of an annotation, as in @Suppress("x").
            word = re.search(r"@[\w.]+\s*$", shape[max(0, pairs[j] - 200):pairs[j]])
            if not word:
                return start
            start = i = max(0, pairs[j] - 200) + word.start()
            continue
        word = re.search(r"@?[\w.:]+$", shape[max(0, j - 200):j + 1])
        if not word or not (word[0].startswith("@") or word[0] in MODIFIERS):
            return start
        start = i = max(0, j - 200) + word.start()


# ---------- the declarations in one file ----------

class Lines:
    """Turns an offset into a line number, counting from 1."""

    def __init__(self, text):
        self.starts = [0] + [m.end() for m in re.finditer("\n", text)]

    def at(self, offset):
        low, high = 0, len(self.starts) - 1
        while low < high:
            middle = (low + high + 1) // 2
            if self.starts[middle] <= offset:
                low = middle
            else:
                high = middle - 1
        return low + 1


CLASS = re.compile(r"(?<![\w:])(?:(companion)\s+)?(class|interface|object)\b\s*([\w_]*)")
FUN = re.compile(r"(?<![\w.])fun\b(?!\s+interface\b)")


def classes(shape, pairs):
    """Each class, interface and object with a body: its name and the span of the body."""
    found = []
    for match in CLASS.finditer(shape):
        name = match[3] or ("Companion" if match[1] else "")
        i = match.end()
        if i < len(shape) and shape[i] == "<":
            close = shape.find(">", i)
            i = close + 1 if close > 0 else i
        kind, at = head_end(shape, pairs, i)
        if kind == "{" and at in pairs:
            found.append(dict(name=name, first=at, last=pairs[at]))
    return found


def functions(shape, pairs, strings, lines, text):
    """Each `fun` in the file, and each property accessor with a body: its name, its class, the function
    it sits in, its parameter types, and its first and last line."""
    found = []
    for match in FUN.finditer(shape):
        i = match.end()
        while i < len(shape) and shape[i].isspace():
            i += 1
        if i < len(shape) and shape[i] == "<":
            # Type parameters, which may nest: <T : Comparable<T>>.
            depth = 0
            while i < len(shape):
                depth += {"<": 1, ">": -1}.get(shape[i], 0) if shape[i - 1:i] != "-" else 0
                i += 1
                if depth == 0:
                    break
        # The receiver and name run up to the parameter list, as in Route.installApi(.
        open_at = i
        depth = 0
        while open_at < len(shape) and not (shape[open_at] == "(" and depth == 0):
            if shape[open_at] in "{}=\n;":
                break
            depth += {"<": 1, ">": -1}.get(shape[open_at], 0)
            open_at += 1
        if open_at >= len(shape) or shape[open_at] != "(" or open_at not in pairs:
            continue
        name = re.search(r"(`[^`]*`|\w+)\s*$", shape[i:open_at])
        if not name:
            continue
        real_name = text[i + name.start(1):i + name.end(1)].strip("`")
        kind, at = head_end(shape, pairs, pairs[open_at] + 1)
        if kind == "{" and at in pairs:
            end = pairs[at]
        elif kind == "=":
            end = last_code(shape, expression_end(shape, pairs, strings, at + 1))
        else:
            end = last_code(shape, at)
        start = first_of_declaration(shape, pairs, match.start())
        types = parameter_types(shape[open_at + 1:pairs[open_at]])
        found.append(dict(name=real_name, start=start, end=end, types=types, first=lines.at(start), last=lines.at(end)))
    found += accessors(shape, pairs, strings, lines)
    # The class each function is declared in, and the function it is declared inside, if any.
    # A method of an object made inside a function belongs to that object, not to the function.
    spans = classes(shape, pairs)
    for f in found:
        holding = [c for c in spans if c["first"] < f["start"] and f["end"] <= c["last"]]
        owner = max(holding, key=lambda c: c["first"]) if holding else None
        f["owner"] = owner["name"] if owner else None
        around = [g for g in found if g is not f and g["start"] < f["start"] and f["end"] <= g["end"]
                  and not (owner and g["start"] < owner["first"])]
        f["outer"] = max(around, key=lambda g: g["start"])["name"] if around else None
    return found


def top_level_split(text):
    """Split at the commas that are not inside brackets: "a: Map<K, V>, b: Int" is two parts."""
    parts, depth, start = [], 0, 0
    for i, c in enumerate(text):
        depth += 1 if c in "(<[{" else -1 if c in ")>]}" and text[i - 1:i] != "-" else 0
        if c == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return [part.strip() for part in parts if part.strip()]


def parameter_types(parameters):
    """The simple name of each parameter's type: "id: String, items: List<Item>? = null" is
    ["String", "List"]. Used to tell overloads apart."""
    types = []
    for parameter in top_level_split(parameters):
        written = parameter.split(":", 1)[1] if ":" in parameter else parameter
        written = written.split("=", 1)[0].strip()
        types.append(re.split(r"[<?(\s]", written.split("<")[0].rstrip("?"))[0].split(".")[-1])
    return types


ACCESSOR = re.compile(r"(?<![\w.])(get|set)\s*\(")
PROPERTY = re.compile(r"\b(?:val|var)\s+(?:<[^>]*>\s*)?(?:[\w.<>?]+\.)?(\w+)")


def accessors(shape, pairs, strings, lines):
    """A property's own get() and set(value), which the compiler counts as functions named
    <get-name> and <set-name>. Only those with a body are code of their own."""
    found = []
    for match in ACCESSOR.finditer(shape):
        open_at = match.end() - 1
        if open_at not in pairs:
            continue
        argument = shape[open_at + 1:pairs[open_at]].strip()
        if (match[1] == "get" and argument) or (match[1] == "set" and not re.fullmatch(r"\w+", argument)):
            continue  # get("/path") is a route, and anything else is an ordinary call
        # The property is declared just before, on the same line or the two above, with no block between.
        window_start = match.start()
        for _ in range(3):
            window_start = max(0, shape.rfind("\n", 0, window_start))
        declared = list(PROPERTY.finditer(shape, window_start, match.start()))
        if not declared or any(c in shape[declared[-1].end():match.start()] for c in "{};"):
            continue
        kind, at = head_end(shape, pairs, pairs[open_at] + 1)
        if kind == "{" and at in pairs:
            end = pairs[at]
        elif kind == "=":
            end = last_code(shape, expression_end(shape, pairs, strings, at + 1))
        else:
            continue
        name = "<" + match[1] + "-" + declared[-1][1] + ">"
        start = first_of_declaration(shape, pairs, match.start())
        found.append(dict(name=name, start=start, end=end, types=[],
                          first=lines.at(start), last=lines.at(end)))
    return found


def properties(shape, pairs, strings, lines, text, functions_found):
    """Each property declared outside any function with a value, such as a SQL statement kept in a
    `private val`: its name and its first and last line. A value given `by lazy { ... }` counts too."""
    found = []
    parentheses = [(i, j) for i, j in pairs.items() if shape[i] == "(" and i < j]
    for match in PROPERTY.finditer(shape):
        if any(f["start"] < match.start() < f["end"] for f in functions_found):
            continue  # a local variable
        if any(i < match.start() < j for i, j in parentheses):
            continue  # a constructor's parameter
        kind, at = head_end(shape, pairs, match.end())
        if kind == "=":
            end = last_code(shape, expression_end(shape, pairs, strings, at + 1))
        elif kind == "{" and at in pairs and re.search(r"\bby\b", shape[match.end():at]):
            end = pairs[at]
        else:
            continue
        start = first_of_declaration(shape, pairs, match.start())
        found.append(dict(name=text[match.start(1):match.end(1)], first=lines.at(start), last=lines.at(end)))
    return found


ROUTE = re.compile(r"(?<![\w.])(route|handle|webSocket|" + "|".join(METHODS) + r")\s*(?:<[^>\n]*>)?\s*(\(|\{)")
# A route helper of the code's own, such as endpoint(HttpMethod.Get, "/status") { ... }.
HELPER = re.compile(r"(?<![\w.])\w+\s*\(\s*HttpMethod\.(\w+)\s*,")


def route_calls(shape, pairs, text):
    """Each call that registers routes and takes a lambda: what it registers and the span of the call."""
    found = []

    def add(method, start, open_at, argument):
        # The lambda comes straight after the arguments, or the call has none: get { ... }.
        if shape[open_at] == "(":
            if open_at not in pairs:
                return
            after = pairs[open_at] + 1
            while after < len(shape) and shape[after] in " \t":
                after += 1
            if after >= len(shape) or shape[after] != "{":
                return
            open_at = after
        if open_at in pairs:
            found.append(dict(method=method, path=" ".join(argument.split()), start=start, end=pairs[open_at]))

    def declared(match):
        # fun delete(id: String) { ... } declares a function; it does not register a route.
        return re.search(r"\bfun\s+(?:[\w.<>]+\.)?$", shape[shape.rfind("\n", 0, match.start()) + 1:match.start()])

    for match in ROUTE.finditer(shape):
        if declared(match):
            continue
        name, open_at = match[1], match.end() - 1
        argument = text[open_at + 1:pairs[open_at]] if shape[open_at] == "(" and open_at in pairs else ""
        if shape[open_at] == "(" and not argument.strip():
            continue  # get() { ... } is a property getter, not a route
        method = {"route": "prefix", "handle": "ANY", "webSocket": "GET"}.get(name, name.upper())
        add(method, match.start(), open_at, argument)
    for match in HELPER.finditer(shape):
        if declared(match):
            continue
        open_at = shape.index("(", match.start())
        if open_at in pairs:
            argument = text[open_at + 1:pairs[open_at]]
            add(match[1].upper(), match.start(), open_at, argument.split(",", 1)[1])
    return found


def path_as_written(argument):
    """A route's path argument as it reads: "/a" + "/b" is /a/b, and a constant keeps its name."""
    parts = re.findall(r'"([^"]*)"|([\w.]+)', argument)
    path = "".join(literal or name for literal, name in parts)
    starts_with_text = parts and parts[0][1] == ""
    return "/" + path if starts_with_text and not path.startswith(("/", "$")) else path


def code_regions(path, text):
    """For a Kotlin source file, its functions and route handlers. None for any other file.

    functions: each with name, owner (its class: a name, "" when anonymous, None at top level),
      outer (the function it sits in, or None), types (the simple names of its parameters' types),
      first and last line.
    handlers: each call such as get("/x") { ... }, with method, path (joined with the route blocks
      around it, as written, so a constant keeps its name), function (the function it sits in),
      and first and last line.
    properties: each property outside any function that is given a value, with name, first and last line.
    quiet: the lines that hold no code, only space or a comment.
    """
    if not (path.endswith(".kt") and "/src/main/" in path):
        return None
    shape, strings = blank(text)
    pairs = bracket_pairs(shape)
    lines = Lines(text)
    found = functions(shape, pairs, strings, lines, text)
    calls = route_calls(shape, pairs, text)
    handlers = []
    for call in calls:
        if call["method"] == "prefix":
            continue
        around = sorted((c for c in calls if c["method"] == "prefix" and c["start"] < call["start"] and call["end"] <= c["end"]),
                        key=lambda c: c["start"])
        route = "".join(path_as_written(c["path"]) for c in around + [call])
        holding = [f for f in found if f["start"] < call["start"] and call["end"] <= f["end"]]
        function = max(holding, key=lambda f: f["start"])["name"] if holding else None
        handlers.append(dict(method=call["method"], path=route or "/", function=function,
                             first=lines.at(call["start"]), last=lines.at(call["end"])))
    kept = properties(shape, pairs, strings, lines, text, found)
    for f in found:
        del f["start"], f["end"]
    # A line inside a string is blank in the shape but is code: a line of SQL taken out of a query
    # can be the guard that mattered.
    in_strings = {n for opening, closing in strings.items()
                  for n in range(lines.at(opening), lines.at(closing) + 1)}
    quiet = [n for n, line in enumerate(shape.split("\n"), 1) if not line.strip() and n not in in_strings]
    return dict(functions=found, handlers=handlers, properties=kept, quiet=quiet)

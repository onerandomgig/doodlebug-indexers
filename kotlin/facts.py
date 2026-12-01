"""Turn what the compiler plugin recorded, the Gradle build files and any OpenAPI contracts into facts."""
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path
import json
import re

from records import Extras, call_record
from routes import extract_apis
import spring

LAYERS = ["REST API", "Service", "Model", "Data access", "Database", "Integration", "Wiring"]
TOKEN = re.compile(r'"""[\s\S]*?"""|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*[\s\S]*?\*/|\w+|[^\s]')
# Names supply an architectural lens. Compiler edges below supply independent evidence.
def file_layer(path, mod, name):
    low = path.lower()
    if "/api/" in low or name.endswith(("Routes", "Api")): return "REST API"
    if "/persistence/" in low or name.endswith(("Repository", "Store", "Sql")): return "Data access"
    if mod == "database": return "Database"
    if mod == "app" or name.endswith("Module"): return "Wiring"
    if "/model/" in low or name.endswith(("Models", "Input", "Response", "Config", "Types")): return "Model"
    if name.endswith(("Transport", "Client", "Provider", "Adapter")): return "Integration"
    return "Service"


def boundary(key):
    name = key.split("(")[0]
    if name.startswith(("java.sql.", "javax.sql.", "org.jetbrains.exposed.", "com.zaxxer.hikari.", "org.flywaydb.", "org.postgresql.")):
        return "Database"
    if name.startswith("io.lettuce."): return "Redis"
    if name.startswith(("io.ktor.client.", "java.net.http.", "okhttp3.")): return "HTTP client"
    return None


# How the plugin writes a function type, such as `(Row) -> T` or `suspend () -> Unit`, in a signature.
FUNCTION_TYPE = re.compile(r"kotlin\.(?:coroutines\.Suspend)?Function\d+")


def takes_function(signature):
    """True when a parameter is a function: the function runs code its caller hands it, as a wrapper does."""
    parameters = signature[signature.index("(") + 1:-1]
    return any(FUNCTION_TYPE.fullmatch(p) for p in parameters.split(","))


def literal_defaults(column):
    """Each parameter's default when it is a literal null, true or false, else "". None when no parameter has one."""
    found = [d if d in ("null", "true", "false") else "" for d in column.split(",")] if column else []
    return found if any(found) else None


def guards_of(column):
    """The plugin's "2:!null,0:true" as [[2, "!null"], [0, "true"]]."""
    return [[int(index), test] for index, test in (g.split(":") for g in column.split(","))] if column else []


def merged_facts(first, second):
    """Two calls from one line to one function are stored once. Keep only what holds for both."""
    if first is None or second is None:
        return None
    args = [a if a == b else "" for a, b in zip(first[0], second[0])] if first[0] and second[0] else []
    guards = [g for g in first[1] if g in second[1]]
    return (args if any(args) else [], guards) if (any(args) or guards) else None


def offsets(code):
    if not any(ord(c) > 65535 for c in code):
        return int
    positions = []
    for index, ch in enumerate(code):
        positions.extend([index] * (2 if ord(ch) > 65535 else 1))
    positions.append(len(code))
    return lambda n: positions[int(n)] if 0 <= int(n) < len(positions) else int(n)


def comment_before(code, start):
    prefix = code[max(0, start - 2000):start].rstrip()
    if not prefix.endswith("*/"): return ""
    pos = prefix.rfind("/**")
    if pos < 0 or "*/" in prefix[pos:-2]: return ""
    return re.sub(r'\s+', ' ', re.sub(r'^\s*\* ?', '', prefix[pos+3:-2], flags=re.M)).strip()


SKIPPED = {"build", ".gradle", "node_modules", "buildSrc", ".atlas-ir", ".git"}
# How Kotlin names the Java types it maps to its own, in a signature, so a call from Kotlin to Java (or back)
# finds its function when the two compilers wrote its key differently.
JAVA_NAMES = {"kotlin.String": "java.lang.String", "kotlin.Any": "java.lang.Object", "kotlin.Int": "int",
              "java.lang.Integer": "int", "kotlin.Long": "long", "java.lang.Long": "long", "kotlin.Boolean": "boolean",
              "java.lang.Boolean": "boolean", "kotlin.Double": "double", "java.lang.Double": "double",
              "kotlin.Float": "float", "kotlin.Short": "short", "kotlin.Byte": "byte", "kotlin.Char": "char",
              "kotlin.collections.List": "java.util.List", "kotlin.collections.MutableList": "java.util.List",
              "kotlin.collections.Set": "java.util.Set", "kotlin.collections.MutableSet": "java.util.Set",
              "kotlin.collections.Map": "java.util.Map", "kotlin.collections.MutableMap": "java.util.Map",
              "kotlin.collections.Collection": "java.util.Collection", "kotlin.collections.Iterable": "java.lang.Iterable"}


def java_key(key):
    """A function's key with Kotlin's names for Java's types written as Java writes them."""
    name, _, parameters = key.partition("(")
    return name + "(" + ",".join(JAVA_NAMES.get(p, p) for p in parameters.rstrip(")").split(",")) + ")"


def java_sources(folder):
    """The Java sources in a src/main/java folder, as javac compiles them into classes."""
    return sorted(path for path in Path(folder).rglob("*.java") if path.name not in ("package-info.java", "module-info.java"))


def has_java(source):
    """True when Java production code sits beside the Kotlin, outside build output."""
    return any(not SKIPPED & set(path.relative_to(source).parts) for path in Path(source).glob("**/src/main/java/**/*.java"))


def find_modules(source):
    """Every Gradle project with Kotlin production code, as (id, directory).

    The id is the directory's path with any folder shared by all of them removed, so a repository
    that keeps its projects under modules/ gets ids like "ask", not "modules/ask".
    """
    homes = [build.parent for build in sorted(source.rglob("build.gradle*"))
             if not SKIPPED & set(build.parent.relative_to(source).parts)
             and (build.parent / "src/main/kotlin").is_dir()]
    homes = sorted(set(homes))
    paths = [home.relative_to(source).parts for home in homes]
    shared = 0
    while paths and all(len(p) > shared + 1 for p in paths) and len({p[shared] for p in paths}) == 1:
        shared += 1
    return [("/".join(parts[shared:]) or source.name, home) for parts, home in zip(paths, homes)]


def project_dependencies(build, ids):
    """Other modules a build file depends on. Gradle names them like ":protocols:oauth" or ":ask"."""
    found = []
    for kind, name in re.findall(r'\b(api|implementation|runtimeOnly|compileOnly)\(project\("(:[^"]+)"\)\)', build.read_text()):
        path = name.strip(":").replace(":", "/")
        match = next((i for i in ids if i == path or i.endswith("/" + path) or i.split("/")[-1] == path), None)
        if match:
            found.append({"name": match, "kind": kind})
    return found


def settle_held_defaults(functions):
    """A call through a property set from a constructor parameter's default, kind "held default:<n>",
    runs that default only when the class is built without parameter n. When every construction the
    indexer read leaves it out, the call is as certain as any other: kind "held". Otherwise it stays
    "held default", one function that may run among whatever the builders pass."""
    built_without = {}
    for f in functions:
        facts = {index: args for index, args, _guards in f.get("callFacts", [])}
        for index, (target, _line, kind) in enumerate(f["calls"]):
            if kind == "construct":
                built_without.setdefault(target, []).append(facts.get(index, []))
    for f in functions:
        for position, (target, line, kind) in enumerate(f["calls"]):
            if not kind.startswith("held default:"):
                continue
            n = int(kind.split(":")[1])
            builders = [i for i, g in enumerate(functions) if g["name"] == "<init>" and g["owner"] == f["owner"]]
            passes = [args for b in builders for args in built_without.get(b, [])]
            left_out = all(n < len(args) and args[n] == "-" for args in passes)
            f["calls"][position] = (target, line, "held" if left_out else "held default")


def plain(markdown):
    """A README paragraph as plain words: links keep their text, and code marks and emphasis go."""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", markdown)          # images
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)          # [text](address) -> text
    text = re.sub(r"<[^>]+>", "", text)                              # html tags
    text = re.sub(r"[`*_]{1,3}([^`*_]+)[`*_]{1,3}", r"\1", text)     # `code`, *emphasis*, **strong**
    return " ".join(text.split())


def read_facts(source):
    source = Path(source)
    found = find_modules(source)
    names = [module for module, _home in found]
    modules = []
    for module, home in found:
        build = next(home.glob("build.gradle*"))
        readme = home / "README.md"
        paragraphs = readme.read_text().split("\n\n") if readme.exists() else []
        summary = next((p for p in paragraphs if p.strip() and not p.startswith(("#", "|", "```"))), "")
        modules.append(dict(id=module, path=home.relative_to(source).as_posix(), description=plain(summary),
                            deps=project_dependencies(build, names)))

    files, classes, functions, raw = [], [], [], []
    ids, type_ids, keys = {}, {}, defaultdict(list)
    overrides, duplicates = [], defaultdict(list)
    sources = [(mod, path) for mod, home in found for path in sorted((home / "src/main/kotlin").rglob("*.kt"))]
    sources += [(mod, path) for mod, home in found for path in java_sources(home / "src/main/java")] \
        if has_java(source) else []
    extras = Extras()
    for mod, filepath in sources:
        relative = filepath.relative_to(source).as_posix()
        ir = source / ".atlas-ir" / (relative + ".tsv")
        if not ir.exists():
            raise ValueError(f"Compiler did not index {relative}")
        code = filepath.read_text()
        lines = [0] + [m.end() for m in re.finditer("\n", code)]
        pos = offsets(code)
        line_of = lambda offset, lines=lines, pos=pos: bisect_right(lines, pos(offset))
        file_id = len(files)
        layer = file_layer(relative, mod, filepath.stem)
        fdata = dict(path=relative, module=mod, code=code, layer=layer)
        files.append(fdata)
        for line in ir.read_text().splitlines():
            cols = line.split("\t")
            kind = cols[0]
            if kind == "P":
                fdata["package"] = cols[2]
                continue
            if kind == "E":
                start, end = pos(cols[2]), pos(cols[3])
                args, guards = (cols + ["", ""])[8:10]
                raw.append(dict(owner=cols[1], start=start, end=end, line=bisect_right(lines, start),
                                key=cols[4], local=cols[5], kind=cols[6], class_body=cols[7] == "class body",
                                args=args.split(",") if args else [], guards=guards_of(guards), cols=cols))
                continue
            if extras.take(cols, line_of):
                continue
            _, loc, start, end, name, *details = cols
            start, end = pos(start), pos(end)
            record = dict(file=file_id, name=name, line=bisect_right(lines, start),
                          endLine=bisect_right(lines, max(start, end-1)), start=start, end=end,
                          doc=comment_before(code, start), layer=layer)
            if kind == "C":
                typ, parent, qualified, supers = details
                if typ in ("INTERFACE", "ENUM_CLASS", "ANNOTATION_CLASS") or re.search(r'\b(data|value) class\b', code[start:start+50]):
                    if typ != "INTERFACE": record["layer"] = "Model"
                record.update(kind=typ.lower(), qualified=qualified, parent=type_ids.get(parent), supers=supers.split("|"))
                type_ids[loc] = len(classes)
                classes.append(record)
            else:
                sig, parent, outer, body, methods, *defaults = details
                class_id = type_ids.get(parent)
                if class_id is not None:
                    record["layer"] = classes[class_id]["layer"]
                if "io.ktor.server.routing.RoutingContext" in sig or "io.ktor.server.routing.Route" in sig: record["layer"] = "REST API"
                record.update(owner=class_id, outer=ids.get(outer), key=sig, calls=[], boundaries=[], external=[], implementations=[],
                              takesFunction=takes_function(sig))
                if literal_defaults(defaults[0] if defaults else ""):
                    record["defaults"] = literal_defaults(defaults[0])
                fid = len(functions)
                ids[loc] = fid
                keys[sig].append(fid)
                functions.append(record)
                if methods: overrides.append((fid, methods.split("|")))
                begin = pos(body)
                if begin >= start and name != "<init>":
                    tokens = [t for t in TOKEN.findall(code[begin:end]) if not t.startswith(("//", "/*"))]
                    if len(tokens) >= 35: duplicates[tuple(tokens)].append(fid)
    for child, parents in overrides:
        for key in parents:
            if len(keys[key]) == 1: functions[keys[key][0]]["implementations"].append(child)
    mixed = any(f["path"].endswith(".java") for f in files)
    by_java_key = defaultdict(list)
    for fid, f in enumerate(functions if mixed else []):
        by_java_key[java_key(f["key"])].append(fid)
    calls = []  # for the framework adapters
    for call in raw:
        fn = functions[ids[call["owner"]]]
        # Kotlin places a superclass constructor call just after the primary parameter list.
        # A call in an init block or a property initializer is the constructor's too, but further down the class.
        if fn["name"] == "<init>" and call["end"] > fn["end"] and not call["class_body"]:
            fn["end"] = call["end"]
            fn["endLine"] = files[fn["file"]]["code"].count("\n", 0, fn["end"] - 1) + 1
        target = ids.get(call["local"])
        if target is None and len(keys[call["key"]]) == 1: target = keys[call["key"]][0]
        if target is None and len(by_java_key.get(java_key(call["key"]), [])) == 1:
            target = by_java_key[java_key(call["key"])][0]
        calls.append(call_record(ids[call["owner"]], call["line"], call.pop("cols"), target))
        if target is not None:
            edge = [target, call["line"], call["kind"]]
            call["edge"] = edge
            fn["calls"].append(edge)
            fn.setdefault("known", []).append((call["args"], call["guards"]) if call["args"] or call["guards"] else None)
        else:
            cat = boundary(call["key"])
            if cat:
                item = [cat, call["key"].split("(")[0], call["line"]]
                fn["boundaries"].append(item)
                call["boundary"] = item
            else:
                fn["external"].append([call["key"].split("(")[0], call["line"], call["kind"]])
    for f in functions:
        known = {}
        for edge, facts in zip(f["calls"], f.pop("known", [])):
            edge = tuple(edge)
            known[edge] = merged_facts(known[edge], facts) if edge in known else facts
        for key in ("calls", "boundaries", "external"):
            f[key] = list(dict.fromkeys(tuple(e) for e in f[key]))
        facts = [[i, *known[edge]] for i, edge in enumerate(f["calls"]) if known.get(edge)]
        if facts:
            f["callFacts"] = facts
    settle_held_defaults(functions)
    apis = extract_apis(source, modules, files, functions, raw, ids, keys)
    found_spring = spring.read(classes, functions, files, extras.resolved(type_ids, ids), calls)
    if found_spring:
        apis += sorted(found_spring["apis"], key=lambda a: (a["path"], a["method"])) + found_spring["background"]
    findings = []
    baseline = source / "config/detekt/baseline.txt"
    if baseline.exists():
        for line in baseline.read_text().splitlines():
            path, rule, fingerprint, *score = line.split("\t")
            findings.append(dict(path=path, rule=rule.split(".")[-1], fingerprint=fingerprint, score=score[0] if score else None))
    groups = [dict(tokens=len(tokens), members=members) for tokens, members in duplicates.items() if len(members) > 1]
    groups.sort(key=lambda g: (-g["tokens"], g["members"][0]))
    print(f"{len(modules)} modules, {len(classes)} types, {len(functions)} functions, "
          f"{sum('fn' in a for a in apis)}/{len(apis)} matched routes.", flush=True)
    facts = dict(language="kotlin", modules=modules, files=files, types=classes, functions=functions, apis=apis,
                 duplicates=groups, findings=findings, layers=LAYERS)
    if found_spring and found_spring["schema"]:
        facts["schema"] = found_spring["schema"]
    return facts

"""Turn what the javac plugin recorded, and the Maven or Gradle build files, into facts.

A module is any Maven or Gradle project with a src/main/java folder, wherever it sits. A module depends on
another when its pom.xml names that one's artifactId, or its Gradle build file names it with project(":x").
"""
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path
import re

from records import Extras, call_record
import spring

LAYERS = ["REST API", "Service", "Model", "Data access", "Database", "Integration", "Wiring"]
SKIPPED = {"build", "target", ".gradle", ".mvn", "node_modules", "buildSrc", ".atlas-ir", ".git"}
# A parameter of one of these types is a function the caller hands over, as a wrapper takes one.
FUNCTION_TYPES = re.compile(r"java\.util\.function\.\w+|java\.lang\.Runnable|java\.util\.concurrent\.Callable")


def file_layer(path, name):
    """A first guess from folder and file names. Spring's annotations, where there are any, decide instead."""
    low = path.lower()
    if re.search(r"/(api|web|controller|controllers|rest|resource|resources)/", low) or name.endswith(("Controller", "Resource", "Api")):
        return "REST API"
    if re.search(r"/(repository|repositories|persistence|dao)/", low) or name.endswith(("Repository", "Dao", "Mapper", "Store")):
        return "Data access"
    if name.endswith(("Application", "Config", "Configuration", "Module")):
        return "Wiring"
    if re.search(r"/(model|domain|entity|entities|dto)/", low) or name.endswith(("Dto", "Request", "Response", "Event")):
        return "Model"
    if name.endswith(("Client", "Gateway", "Adapter", "Provider")):
        return "Integration"
    return "Service"


def boundary(key):
    """A call out of the program to a database, Redis or an HTTP server, by the class it is made on."""
    name = key.split("(")[0]
    if name.startswith(("java.sql.", "javax.sql.", "org.springframework.jdbc.", "org.springframework.data.jpa.",
                        "org.springframework.data.repository.", "org.springframework.data.jdbc.",
                        "org.springframework.data.mongodb.", "jakarta.persistence.", "javax.persistence.",
                        "org.hibernate.", "org.jooq.", "org.apache.ibatis.", "org.mybatis.", "com.zaxxer.hikari.",
                        "org.flywaydb.", "org.postgresql.", "com.mongodb.")):
        return "Database"
    if name.startswith(("redis.clients.jedis.", "io.lettuce.", "org.springframework.data.redis.", "org.redisson.")):
        return "Redis"
    if name.startswith(("java.net.http.", "okhttp3.", "org.apache.http.", "org.apache.hc.", "feign.",
                        "org.springframework.web.client.", "org.springframework.web.reactive.function.client.")):
        return "HTTP client"
    return None


def takes_function(signature):
    parameters = signature[signature.index("(") + 1:-1]
    return any(FUNCTION_TYPES.fullmatch(p) for p in parameters.split(","))


def offsets(code):
    """javac counts positions in UTF-16 units; Python counts characters. Equal unless the file has emoji."""
    if not any(ord(c) > 65535 for c in code):
        return int
    positions = []
    for index, ch in enumerate(code):
        positions.extend([index] * (2 if ord(ch) > 65535 else 1))
    positions.append(len(code))
    return lambda n: positions[int(n)] if 0 <= int(n) < len(positions) else int(n)


def comment_before(code, start):
    """The Javadoc just above a declaration, as one line."""
    prefix = code[max(0, start - 2000):start].rstrip()
    if not prefix.endswith("*/"):
        return ""
    pos = prefix.rfind("/**")
    if pos < 0 or "*/" in prefix[pos:-2]:
        return ""
    text = re.sub(r"^\s*\* ?", "", prefix[pos + 3:-2], flags=re.M)
    text = re.sub(r"\{@\w+\s+([^}]*)\}", r"\1", text.split("\n@")[0])  # {@link Owner} -> Owner; no @param lines
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", text)).strip()


def plain(markdown):
    """A README paragraph as plain words: links keep their text, and code marks and emphasis go."""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", markdown)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"[`*_]{1,3}([^`*_]+)[`*_]{1,3}", r"\1", text)
    return " ".join(text.split())


# ---------- modules ----------

def build_files(source):
    """Every pom.xml, build.gradle and build.gradle.kts outside build output."""
    return [path for pattern in ("pom.xml", "build.gradle", "build.gradle.kts") for path in sorted(source.rglob(pattern))
            if not SKIPPED & set(path.parent.relative_to(source).parts)]


def find_modules(source):
    """Every Maven or Gradle project with Java production code, as (id, directory). As the Kotlin indexer
    does, the id is the directory's path with any folder they all share removed."""
    homes = sorted({build.parent for build in build_files(source) if (build.parent / "src/main/java").is_dir()})
    paths = [home.relative_to(source).parts for home in homes]
    shared = 0
    while paths and all(len(p) > shared + 1 for p in paths) and len({p[shared] for p in paths}) == 1:
        shared += 1
    return [("/".join(parts[shared:]) or project_name(source), home) for parts, home in zip(paths, homes)]


def project_name(source):
    """A project that is one module is named as its build names it: Gradle's rootProject.name, Maven's artifactId."""
    for settings in (source / "settings.gradle", source / "settings.gradle.kts"):
        found = re.search(r"rootProject\.name\s*=\s*['\"]([^'\"]+)", settings.read_text()) if settings.is_file() else None
        if found:
            return found[1]
    return (artifact_id(source / "pom.xml") if (source / "pom.xml").is_file() else None) or "app"


def artifact_id(pom):
    """A pom.xml's own artifactId, not its parent's."""
    text = re.sub(r"<parent>.*?</parent>", "", pom.read_text(errors="replace"), flags=re.S)
    found = re.search(r"<artifactId>\s*([^<\s]+)\s*</artifactId>", text)
    return found[1] if found else None


def dependencies(home, found):
    """The other modules this one's build file names."""
    by_artifact = {artifact_id(h / "pom.xml"): m for m, h in found if (h / "pom.xml").is_file()}
    deps = []
    pom = home / "pom.xml"
    if pom.is_file():
        text = re.sub(r"<parent>.*?</parent>", "", pom.read_text(errors="replace"), flags=re.S)
        for block in re.findall(r"<dependency>(.*?)</dependency>", text, re.S):
            artifact = re.search(r"<artifactId>\s*([^<\s]+)\s*</artifactId>", block)
            scope = re.search(r"<scope>\s*(\w+)\s*</scope>", block)
            if artifact and artifact[1] in by_artifact and (not scope or scope[1] != "test"):
                deps.append(dict(name=by_artifact[artifact[1]], kind="implementation"))
    for build in [home / "build.gradle", home / "build.gradle.kts"]:
        if not build.is_file():
            continue
        for kind, name in re.findall(r"\b(api|implementation|runtimeOnly|compileOnly)\s*\(?\s*project\(\s*['\"](:[^'\"]+)['\"]\s*\)",
                                     build.read_text(errors="replace")):
            path = name.strip(":").replace(":", "/")
            match = next((m for m, _h in found if m == path or m.endswith("/" + path) or m.split("/")[-1] == path), None)
            if match:
                deps.append(dict(name=match, kind=kind))
    return list({d["name"]: d for d in deps}.values())


def read_modules(source, found):
    modules = []
    for module, home in found:
        readme = next((home / name for name in ("README.md", "readme.md") if (home / name).exists()), None)
        paragraphs = readme.read_text(errors="replace").split("\n\n") if readme else []
        summary = next((p for p in paragraphs if p.strip() and not p.startswith(("#", "|", "```", "["))), "")
        modules.append(dict(id=module, path=home.relative_to(source).as_posix(), description=plain(summary),
                            deps=dependencies(home, found)))
    return modules


# ---------- what the plugin wrote ----------

def read_facts(source):
    source = Path(source)
    found = find_modules(source)
    modules = read_modules(source, found)
    files, types, functions, raw = [], [], [], []
    ids, type_ids, keys = {}, {}, defaultdict(list)
    overrides = []
    extras = Extras()
    for module, home in found:
        sources = sorted(p for p in (home / "src/main/java").rglob("*.java") if p.name not in ("package-info.java", "module-info.java"))
        indexed = 0
        for path in sources:
            relative = path.relative_to(source).as_posix()
            record = source / ".atlas-ir" / (relative + ".tsv")
            code = path.read_text(errors="replace")
            file_id = len(files)
            fdata = dict(path=relative, module=module, code=code, package="", layer=file_layer(relative, path.stem))
            files.append(fdata)
            if record.exists():
                indexed += 1
                read_file(record, file_id, fdata, types, functions, raw, ids, type_ids, keys, overrides, extras)
        if sources and not indexed:
            raise SystemExit(f"javac did not compile the module {module}: is it part of the build?")
    for child, parents in overrides:
        for key in parents:
            if len(keys[key]) == 1:
                functions[keys[key][0]]["implementations"].append(child)
    calls = link_calls(functions, raw, ids, keys)
    for f in functions:
        for key in ("calls", "boundaries", "external"):
            f[key] = list(dict.fromkeys(tuple(e) for e in f[key]))
        f["calls"] = [list(e) for e in f["calls"]]
        if f.get("handedOver"):
            f["handedOver"] = [list(h) for h in dict.fromkeys(tuple(h) for h in f["handedOver"])]
    found_spring = spring.read(types, functions, files, extras.resolved(type_ids, ids), calls)
    apis = sorted(found_spring["apis"], key=lambda a: (a["path"], a["method"])) if found_spring else []
    background = found_spring["background"] if found_spring else []
    print(f"{len(modules)} modules, {len(types)} types, {len(functions)} functions, {len(apis)} routes, "
          f"{len(background)} scheduled jobs and listeners.", flush=True)
    facts = dict(language="java", modules=modules, files=files, types=types, functions=functions,
                 apis=apis + background, duplicates=[], findings=[], layers=LAYERS)
    if found_spring and found_spring["schema"]:
        facts["schema"] = found_spring["schema"]
    return facts


def read_file(record, file_id, fdata, types, functions, raw, ids, type_ids, keys, overrides, extras):
    """One file's rows: its classes and functions are numbered, its calls kept for link_calls."""
    code = fdata["code"]
    lines = [0] + [m.end() for m in re.finditer("\n", code)]
    pos = offsets(code)
    line_of = lambda offset: bisect_right(lines, pos(offset))
    for row in record.read_text().splitlines():
        cols = row.split("\t")
        kind = cols[0]
        if kind == "P":
            fdata["package"] = cols[2]
        elif kind == "E":
            start, end = pos(cols[2]), pos(cols[3])
            raw.append(dict(owner=cols[1], start=start, end=end, line=bisect_right(lines, start), key=cols[4],
                            local=cols[5], kind=cols[6], cols=cols, callback=(cols + [""] * 13)[12] == "callback"))
        elif extras.take(cols, line_of):
            continue
        elif kind in ("C", "F"):
            _, loc, start, end, name, *details = cols
            start, end = pos(start), pos(end)
            record = dict(file=file_id, name=name, line=bisect_right(lines, start),
                          endLine=bisect_right(lines, max(start, end - 1)), start=start, end=end,
                          doc=comment_before(code, start), layer=fdata["layer"])
            if kind == "C":
                typ, parent, qualified, supers = details
                if typ in ("RECORD", "ENUM_CLASS"):
                    record["layer"] = "Model"
                record.update(kind="class" if typ == "RECORD" else typ.lower(), qualified=qualified,
                              parent=type_ids.get(parent), supers=[s for s in supers.split("|") if s])
                type_ids[loc] = len(types)
                types.append(record)
            else:
                sig, parent, _outer, _body, methods, *_defaults = details
                class_id = type_ids.get(parent)
                if class_id is not None:
                    record["layer"] = types[class_id]["layer"]
                record.update(owner=class_id, outer=None, key=sig, calls=[], boundaries=[], external=[],
                              implementations=[], takesFunction=takes_function(sig))
                fid = len(functions)
                ids[loc] = fid
                keys[sig].append(fid)
                functions.append(record)
                if methods:
                    overrides.append((fid, methods.split("|")))


def link_calls(functions, raw, ids, keys):
    """Each call becomes an edge to the function it runs, a boundary, or an external call by name.
    Returns the calls as records.call_record()s, for the framework adapters."""
    calls = []
    for call in raw:
        if call["owner"] not in ids:
            continue
        caller = ids[call["owner"]]
        fn = functions[caller]
        target = ids.get(call["local"])
        if target is None and len(keys[call["key"]]) == 1:
            target = keys[call["key"]][0]
        calls.append(call_record(caller, call["line"], call["cols"], target))
        if target is not None:
            fn["calls"].append((target, call["line"], call["kind"]))
            if call["callback"]:
                target_fn = functions[target]
                name = target_fn["name"] if target_fn["name"] != "<init>" else call["key"].split(".<init>")[0].rsplit(".", 1)[-1]
                fn.setdefault("handedOver", []).append((call["line"], name))
            continue
        category = boundary(call["key"])
        if category:
            fn["boundaries"].append((category, call["key"].split("(")[0], call["line"]))
        else:
            fn["external"].append((call["key"].split("(")[0], call["line"], call["kind"]))
    return calls

"""NestJS: a controller's routes, and the work Nest runs on its own.

A route is a method decorated `@Get(path)`, `@Post`, `@Put`, `@Patch`, `@Delete`, `@All` and the like, in a
class decorated `@Controller(prefix)`. Its path is the app's global prefix (`app.setGlobalPrefix("api")`, when
the checker sees one string), its version when the app turns on URI versioning (`@Version("2")`, the
controller's `version`, or the `defaultVersion`), the controller's prefix and the method's path, joined, with
`:id` written `{id}`. Nest calls the method itself: it is the use case's first step.

Work no request starts: a method decorated `@Cron`, `@Interval` (from `@nestjs/schedule`), or `@Process` in a
class decorated `@Processor` (Bull and BullMQ; with BullMQ, a processor's `process` method) runs again and again,
in the background. One decorated `@Timeout` runs once, after the app starts. These are use cases of kind
`background`, as atlas/background.py makes for work it finds below `main`.

A service a controller is given in its constructor needs nothing here: `this.cats.findAll()` is resolved by the
checker through the parameter's declared type, like any other call.
"""
from collections import defaultdict

from frameworks.shared import colon_params, function_api, joined

VERBS = {"Get": "GET", "Post": "POST", "Put": "PUT", "Patch": "PATCH", "Delete": "DELETE", "All": "ANY",
         "Head": "HEAD", "Options": "OPTIONS", "Search": "SEARCH"}
SCHEDULED = {"Cron": "Background", "Interval": "Background", "Timeout": "Start-up"}
QUEUES = ("@nestjs/bull", "@nestjs/bullmq")


def from_nest(decorator, *packages):
    origin = decorator["origin"] or ""
    return origin in packages if packages else origin.startswith("@nestjs/")


def paths(arg):
    """The paths a decorator's argument gives: a string, an array of strings, or an options object's `path`.
    [] when the path is worked out at run time, so the route is left out."""
    if arg is None:
        return [""]
    if arg.get("path") is not None:
        return [arg["path"]]
    if arg.get("paths"):
        return arg["paths"]
    if "options" in arg:
        return option(arg, "path") or [""]
    return []


def option(arg, key):
    """An options object's `key` as a list of strings, or []."""
    value = ((arg or {}).get("options") or {}).get(key)
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return value
    return []


def first_arg(decorator):
    return decorator["args"][0] if decorator["args"] else None


class App:
    """What one module's `main.ts` says about every route: the global prefix and URI versioning."""

    def __init__(self):
        self.prefix = ""
        self.versioned = False
        self.version_prefix = "v"
        self.default_versions = []

    def read(self, setting):
        arg = setting["args"][0] if setting["args"] else None
        if setting["method"] == "setGlobalPrefix" and arg and arg.get("path") is not None:
            self.prefix = arg["path"]
        elif setting["method"] == "enableVersioning" and "URI" in setting["text"]:
            self.versioned = True
            options = (arg or {}).get("options") or {}
            if isinstance(options.get("prefix"), str):
                self.version_prefix = options["prefix"]
            self.default_versions = option(arg, "defaultVersion")

    def versions(self, own):
        """The path segments a route's versions make, `v1`, or [""] when it has none."""
        if not self.versioned:
            return [""]
        return [self.version_prefix + v for v in own or self.default_versions] or [""]


def apps(extracted, functions, files):
    found = defaultdict(App)
    for setting in extracted["settings"]:
        found[files[functions[setting["holder"]]["file"]]["module"]].read(setting)
    return found


def find(extracted, functions, files, modules):
    classes = defaultdict(list)  # type -> its decorators
    methods = defaultdict(list)  # type -> [(function, its decorators)]
    for entry in extracted["decorated"]:
        if entry["fn"] is None:
            classes[entry["type"]] += entry["decorators"]
        else:
            methods[entry["type"]].append((entry["fn"], entry["decorators"]))
    settings = apps(extracted, functions, files)
    operations = []
    for type_id, decorators in classes.items():
        controller = next((d for d in decorators if d["name"] == "Controller" and from_nest(d)), None)
        if controller:
            operations += routes(controller, methods[type_id], settings, functions, files)
        if any(d["name"] == "Processor" and from_nest(d, *QUEUES) for d in decorators):
            operations += processors(type_id, methods[type_id], extracted["types"], functions, files)
    for type_id, members in methods.items():
        for fid, decorators in members:
            for d in decorators:
                if d["name"] in SCHEDULED and from_nest(d, "@nestjs/schedule"):
                    operations.append(background(fid, SCHEDULED[d["name"]], extracted["types"], functions, files))
    return operations


def routes(controller, members, settings, functions, files):
    operations = []
    prefixes = paths(first_arg(controller))
    controller_versions = option(first_arg(controller), "version")
    for fid, decorators in members:
        app = settings[files[functions[fid]["file"]]["module"]]
        own = next(([v for v in paths(first_arg(d)) if v] for d in decorators if d["name"] == "Version" and from_nest(d)), [])
        for d in decorators:
            if d["name"] not in VERBS or not from_nest(d):
                continue
            for version in app.versions(own or controller_versions):
                for prefix in prefixes:
                    for path in paths(first_arg(d)):
                        full = colon_params(joined(app.prefix, version, prefix, path))
                        operations.append(function_api(VERBS[d["name"]], full, fid, functions, files))
    return operations


def processors(type_id, members, types, functions, files):
    """A Bull processor's `@Process` methods, or a BullMQ one's `process` method: each job it takes runs one."""
    handlers = [fid for fid, decorators in members if any(d["name"] == "Process" for d in decorators)]
    if not handlers:
        handlers = [fid for fid, f in enumerate(functions) if f["owner"] == type_id and f["name"] == "process"]
    return [background(fid, "Background", types, functions, files) for fid in handlers]


def background(fid, actor, types, functions, files):
    """Work Nest starts itself, shaped as atlas/background.py shapes what it finds: named Class.method."""
    f = functions[fid]
    label = f["name"] if f["owner"] is None else f"{types[f['owner']]['name']}.{f['name']}"
    return function_api(actor.upper(), label, fid, functions, files, kind="background", actor=actor, title=label)

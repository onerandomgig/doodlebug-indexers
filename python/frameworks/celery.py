"""Celery: each task, `@shared_task` or `@app.task`, is work a worker takes: a Background use case. A task
on the beat schedule (`CELERY_BEAT_SCHEDULE`, `app.conf.beat_schedule`, or `sender.add_periodic_task`)
says so in its title. Queuing a task, `send_receipt.delay(order.id)` or `.apply_async(...)`, is a call
of the task handed over to the worker, so a request that queues one reaches what it does.
"""
import ast

from frameworks.shared import background, call_name, calls_in, label, scopes, what
from program import argument, names_of
from walk import decorator_names

TASK_DECORATORS = {"shared_task", "task", "periodic_task"}
QUEUES = {"delay", "apply_async", "s", "si", "signature", "apply"}


def tasks(program):
    """Task name -> function: `@shared_task(name="x")` is "x", else the module's dotted name and the function's."""
    found = {}
    for fid, f in enumerate(program.functions):
        if f["node"] is not None and f["owner"] is None and TASK_DECORATORS & set(decorator_names(f["node"])):
            named = next((program.string(f["file"], k.value) for d in f["node"].decorator_list if isinstance(d, ast.Call)
                          for k in d.keywords if k.arg == "name"), None)
            found[named or program.dotted[program.paths[f["file"]]] + "." + f["name"]] = fid
    return found


def task_of(program, file, scope, node, by_id):
    names = names_of(node)
    hit = what(program, file, scope, names) if names else None
    return hit[1] if hit and hit[0] == "function" and hit[1] in by_id else None


def scheduled(program, named):
    """The tasks a beat schedule runs."""
    by_id = set(named.values())
    found = set()
    for file, scope, statements in scopes(program):
        for statement in statements:
            targets = statement.targets if isinstance(statement, ast.Assign) else []
            if any("beat_schedule" in ast.unparse(t).lower() for t in targets):
                for node in ast.walk(statement.value):
                    if isinstance(node, ast.Dict):
                        for key, value in zip(node.keys, node.values):
                            if isinstance(key, ast.Constant) and key.value == "task":
                                name = program.string(file, value)
                                if name in named:
                                    found.add(named[name])
        for call in calls_in(statements):
            if call_name(call) == "add_periodic_task":
                signature = argument(call, 1, "sig")
                if isinstance(signature, ast.Call) and isinstance(signature.func, ast.Attribute):
                    task = task_of(program, file, scope, signature.func.value, by_id)
                    if task is not None:
                        found.add(task)
            if call_name(call) == "update" and any(k.arg == "beat_schedule" for k in call.keywords):
                for node in ast.walk(next(k.value for k in call.keywords if k.arg == "beat_schedule")):
                    if isinstance(node, ast.Constant) and node.value in named:
                        found.add(named[node.value])
    return found


def queued(program, by_id):
    """`task.delay(...)` and the like: a call of the task the worker runs later."""
    for fid, f in enumerate(program.functions):
        for site in f["sites"]:
            call = site["node"]
            if isinstance(call.func, ast.Attribute) and call.func.attr in QUEUES:
                names = names_of(call.func.value)
                hit = program.symbols.in_function(fid, names) if names else None
                if hit and hit[0] == "function" and hit[1] in by_id:
                    program.add_call(fid, hit[1], site["line"], "call", handed=True)


def find(program):
    named = tasks(program)
    if not named:
        return []
    by_id = set(named.values())
    queued(program, by_id)
    on_beat = scheduled(program, named)
    found = []
    for fid in sorted(by_id):
        program.functions[fid]["repeats"] = True
        title = label(program, fid) + (" on the beat schedule" if fid in on_beat else "")
        found.append(background(program, fid, "Background", title))
    return found

"""APScheduler: a job given to a scheduler made by `BackgroundScheduler()`, `BlockingScheduler()`,
`AsyncIOScheduler()` and the like, with `scheduler.add_job(job, "interval", minutes=5)` or
`@scheduler.scheduled_job("cron", hour=3)`, runs on its schedule: a Background use case.
"""
import ast

from frameworks.shared import Made, background, call_name, calls_in, scopes, what
from program import argument, names_of


def is_scheduler(dotted):
    return dotted.split(".")[0] == "apscheduler" and dotted.split(".")[-1].endswith("Scheduler")


def find(program):
    made = Made(program, is_scheduler)
    if not made.calls:
        return []
    jobs = set()
    for file, scope, statements in scopes(program):
        for call in calls_in(statements):
            if call_name(call) == "add_job" and isinstance(call.func, ast.Attribute) \
                    and made.held_by(file, scope, call.func.value) is not None:
                names = names_of(argument(call, 0, "func"))
                hit = what(program, file, scope, names) if names else None
                if hit and hit[0] == "function":
                    jobs.add(hit[1])
    for fid, f in enumerate(program.functions):
        for decorator in f["node"].decorator_list if f["node"] is not None else []:
            if isinstance(decorator, ast.Call) and call_name(decorator) == "scheduled_job" \
                    and isinstance(decorator.func, ast.Attribute) and made.held_by(f["file"], f["outer"], decorator.func.value):
                jobs.add(fid)
    for fid in jobs:
        program.functions[fid]["repeats"] = True
    return [background(program, fid, "Background") for fid in sorted(jobs)]

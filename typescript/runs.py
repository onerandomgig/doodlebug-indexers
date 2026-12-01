"""How a piece of TypeScript code runs, for finding work that no request starts (atlas/background.py),
and where its SQL can be, for finding tables (atlas/domain.py).

  callback  Is a call made inside an inline function that takes parameters and is handed to someone else,
            such as `app.get("/x", (req, res) => service.list())` or `onClick={(e) => save(e)}`? Its
            receiver runs it later, per request or per event. extract.mjs notes each such call where it
            reads it, as the function's `handedOver` lines.
  repeats   Does a function put work on a timer or a schedule: setInterval, node-cron, cron, node-schedule,
            croner, toad-scheduler, or a BullMQ worker that keeps taking jobs?
  sql_text  SQL in TypeScript is in strings and templates. Only those that read as SQL, with a word such as
            SELECT, FROM or INSERT in them, are searched for table names, so a variable, a type or a route
            path ("/orders") that happens to be named like a table is not taken for one.
"""
import re

SCHEDULES = {"setInterval", "node-cron.schedule", "cron.CronJob", "cron.schedule", "node-schedule.scheduleJob",
             "croner.Cron", "toad-scheduler.SimpleIntervalJob", "bullmq.Worker"}


def callback(code, fn, line, name):
    """True when the call to `name` on `line` of function `fn` sits in a callback handed to someone else."""
    return [line, name] in fn.get("handedOver", [])


def repeats(fn):
    """True when the function puts work on a timer or a schedule."""
    for call, _line, _kind in fn.get("external", []):
        if call in SCHEDULES or call.rsplit(".", 1)[-1] == "setInterval":
            return True
    return False


# A string or template literal, or a comment. A template's ${...} is left in, since it may hold SQL too.
LITERAL = re.compile(r"`(?:\\.|[^`\\])*`|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|//[^\n]*|/\*[\s\S]*?\*/")


SQL_WORD = re.compile(r"\b(select|insert|update|delete|from|join|into|table|returning|values)\b", re.I)


def sql_text(text):
    """The text with everything but its SQL strings turned to spaces, so offsets stay where they were."""
    out = [c if c == "\n" else " " for c in text]
    for match in LITERAL.finditer(text):
        if not match[0].startswith(("//", "/*")) and SQL_WORD.search(match[0]):
            out[match.start():match.end()] = match[0]
    return "".join(out)

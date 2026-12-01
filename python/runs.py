"""How a piece of Python code runs, for finding work that no request starts (atlas/background.py), and
where its SQL can be, for finding tables (atlas/domain.py).

  callback  Is a call handed to someone else to run later? A call inside a lambda passed to another
            call (`transaction.on_commit(lambda: notify(order))`), and a Celery task queued with
            `.delay()` or `.apply_async()`, run when their receiver runs them. walk.py and the Celery
            adapter note each such call, as the function's `handedOver` lines.
  repeats   Does a function keep running on its own? A Celery task (a worker keeps taking them), a job
            on a Celery beat or APScheduler schedule, and a `while True:` loop that sleeps. The adapters
            mark these as `repeats`.
  sql_text  SQL in Python is in strings. Only strings that read as SQL, with a word such as SELECT, FROM
            or INSERT in them, are searched for table names, so a URL path ("orders/") or a name that
            happens to be a table's is not taken for one.
"""
import re


def callback(code, fn, line, name):
    """True when the call to `name` on `line` of function `fn` sits in code handed to someone else."""
    return [line, name] in fn.get("handedOver", [])


def repeats(fn):
    return bool(fn.get("repeats"))


# A string literal (any prefix, triple-quoted or not), or a comment.
LITERAL = re.compile(r"""(?i:[rbuf]{0,2})(?:'''[\s\S]*?'''|\"\"\"[\s\S]*?\"\"\"|'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*")|#[^\n]*""")
SQL_WORD = re.compile(r"\b(select|insert|update|delete|from|join|into|table|returning|values)\b", re.I)


def sql_text(text):
    """The text with everything but its SQL strings turned to spaces, so offsets stay where they were."""
    out = [c if c == "\n" else " " for c in text]
    for match in LITERAL.finditer(text):
        if not match[0].startswith("#") and SQL_WORD.search(match[0]) and SQL_SHAPE.search(match[0]):
            out[match.start():match.end()] = match[0]
    return "".join(out)


# A word such as FROM alone is English too ("Copy from the old one"): a statement has a verb and its noun.
SQL_SHAPE = re.compile(r"\b(select\b[\s\S]*\bfrom|insert\s+into|update\b[\s\S]*\bset|delete\s+from|create\s+table|"
                       r"alter\s+table|drop\s+table|join\b)", re.I)

"""How a piece of Go code runs, for finding work that no request starts (atlas/background.py), and
where its SQL can be, for finding tables (atlas/domain.py).

  callback  Is a call a function handed to someone else, to run later? A function literal or a function
            value passed to a call, as `r.GET("/x", func(c *gin.Context) {...})` or
            `http.HandleFunc("/", list)`, is run by whoever receives it, per request or per event. The
            reader notes each one as the function's `handedOver` lines. A `go` statement is not a
            callback: it starts the work now. Neither is a job handed to a scheduler.
  repeats   Does a function keep running on its own? The reader marks a function that loops on a
            time.Ticker or time.Tick, waits in a `for { select { ... } }` or a `for { ...; time.Sleep() }`,
            or that robfig/cron or gocron runs on a schedule.
  sql_text  SQL in Go is in string literals, "..." and `...`. Only those that read as SQL, with a word
            such as SELECT, FROM or INSERT in them, are searched for table names, so a route path
            "/orders" or a variable named like a table is not taken for one.
"""
import re


def callback(code, fn, line, name):
    """True when the call to `name` on `line` of function `fn` hands it to someone else to run later."""
    return [line, name] in fn.get("handedOver", [])


def repeats(fn):
    return bool(fn.get("repeats"))


# A raw string, an interpreted string, a rune, or a comment.
LITERAL = re.compile(r"`[^`]*`|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|//[^\n]*|/\*[\s\S]*?\*/")
SQL_WORD = re.compile(r"\b(select|insert|update|delete|from|join|into|table|returning|values)\b", re.I)


def sql_text(text):
    """The text with everything but its SQL strings turned to spaces, so offsets stay where they were."""
    out = [c if c == "\n" else " " for c in text]
    for match in LITERAL.finditer(text):
        if match[0][0] in "`\"" and SQL_WORD.search(match[0]):
            out[match.start():match.end()] = match[0]
    return "".join(out)

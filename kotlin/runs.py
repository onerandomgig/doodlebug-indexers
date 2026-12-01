"""How a piece of Kotlin code runs, for finding work that no request starts (atlas/background.py).

Two questions the call graph cannot answer alone:
  callback  Is a call made inside a lambda that takes parameters, such as
            `authenticate { credential -> service.authenticate(credential.token) }`? Such a lambda is
            handed to someone else, who runs it when they have a value for it: per request, per email.
            Writing it down during start-up does not run it.
  repeats   Does a function keep running on its own: start a coroutine or thread and wait inside it,
            or put work on a timer? That is a loop or a schedule, not something done once.
"""
import re

# Strings and comments can hold braces and arrows that are not code.
NOT_CODE = re.compile(r'"""[\s\S]*?"""|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|//[^\n]*|/\*[\s\S]*?\*/')
# What follows the opening brace of a lambda with parameters: `{ claim ->`, `{ email, token ->`, `{ (a, b) ->`.
PARAMETERS = re.compile(r"\{\s*[\w\s,:<>?().]+->")
# A `when` block's branches look like parameters (`A -> ...`) but are not a lambda.
WHEN_BEFORE = re.compile(r"\bwhen\b[^{};]*$")

# Calls, as the compiler names them, that start work which outlives the call.
STARTS = {"kotlinx.coroutines.launch", "kotlinx.coroutines.async", "kotlin.concurrent.thread", "java.lang.Thread.start"}
# Calls that wait. A started coroutine or thread that waits is doing something again and again.
WAITS = {"kotlinx.coroutines.delay", "java.lang.Thread.sleep"}
# Calls that put work on a timer.
SCHEDULES = {
    "kotlin.concurrent.timer", "kotlin.concurrent.fixedRateTimer",
    "java.util.Timer.schedule", "java.util.Timer.scheduleAtFixedRate",
    "java.util.concurrent.ScheduledExecutorService.scheduleAtFixedRate",
    "java.util.concurrent.ScheduledExecutorService.scheduleWithFixedDelay",
}


def blank(text):
    """The text with strings and comments replaced by spaces, so positions and lines stay where they were."""
    return NOT_CODE.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), text)


def callback(code, fn, line, name):
    """True when the call to `name` on `line` of function `fn` sits inside a lambda that takes parameters.

    `code` is the file's text. The call is looked for by name on its line, since a call's column is not kept.
    """
    text = blank(code[fn["start"]:fn["end"]])
    lines = text.split("\n")
    at = line - fn["line"]
    if not 0 <= at < len(lines):
        return False
    # Where on the line the call is: the name followed by its arguments, else the name anywhere.
    called = re.search(r"\b" + re.escape(name) + r"\s*\(", lines[at]) or re.search(r"\b" + re.escape(name) + r"\b", lines[at])
    position = sum(len(earlier) + 1 for earlier in lines[:at]) + (called.start() if called else 0)
    opened = []
    for index, ch in enumerate(text[:position]):
        if ch == "{":
            opened.append(index)
        elif ch == "}" and opened:
            opened.pop()
    return any(PARAMETERS.match(text, index) and not WHEN_BEFORE.search(text[max(0, index - 200):index])
               for index in opened)


def repeats(fn):
    """True when the function starts a coroutine or thread and waits in it, or puts work on a timer."""
    called = {call.split("(")[0] for call, _line, _kind in fn.get("external", [])}
    return bool(called & SCHEDULES) or bool(called & STARTS and called & WAITS)

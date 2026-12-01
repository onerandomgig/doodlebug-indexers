"""How a piece of Java code runs, for finding work that no request starts (atlas/background.py), and where
its SQL can be, for finding tables (atlas/domain.py).

  callback  Is a call made inside a lambda that takes parameters, such as
            `executor.submit(job -> store.save(job))` or `rows.forEach(row -> insert(row))`? The plugin notes
            each such call where javac reads it, as the function's `handedOver` lines. Whoever is given the
            lambda runs it, later or once per item.
  repeats   Does a function put work on a timer: a ScheduledExecutorService, a java.util.Timer, Spring's
            TaskScheduler, or a thread it starts that sleeps? A @Scheduled method needs no answer here: the
            Spring adapter declares it as background work itself.
  sql_text  SQL in Java is in strings and text blocks. Only those that read as SQL are searched for table
            names, so a variable or a field named like a table (`owners`, `visits`) is not taken for one.
"""
# atlas/domain.py asks where SQL can be: indexers/jvm/sql.py, shared with the Kotlin indexer.
from sql import sql_text  # noqa: F401

SCHEDULES = {
    "java.util.concurrent.ScheduledExecutorService.scheduleAtFixedRate",
    "java.util.concurrent.ScheduledExecutorService.scheduleWithFixedDelay",
    "java.util.Timer.schedule", "java.util.Timer.scheduleAtFixedRate",
    "org.springframework.scheduling.TaskScheduler.scheduleAtFixedRate",
    "org.springframework.scheduling.TaskScheduler.scheduleWithFixedDelay",
    "org.springframework.scheduling.TaskScheduler.schedule",
}
STARTS = {"java.lang.Thread.start", "java.util.concurrent.Executor.execute", "java.util.concurrent.ExecutorService.submit"}
WAITS = {"java.lang.Thread.sleep", "java.util.concurrent.TimeUnit.sleep"}


def callback(code, fn, line, name):
    """True when the call to `name` on `line` of function `fn` sits in a lambda with parameters."""
    return [line, name] in fn.get("handedOver", [])


def repeats(fn):
    """True when the function puts work on a timer, or starts a thread or task that waits."""
    called = {call for call, _line, _kind in fn.get("external", [])}
    return bool(called & SCHEDULES) or bool(called & STARTS and called & WAITS)


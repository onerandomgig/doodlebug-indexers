"""Command-line programs: each command is a use case with the method COMMAND and the command's name as the
path, whose handler is the decorated function, as FastAPI's is.

  Typer   `app = typer.Typer()` and `@app.command()` or `@app.command("train")`
  Click   `@click.command()`, and `@cli.command()` on a group made with `@click.group()`

A command's name is the one given, else the function's name with "_" as "-", as both libraries name it.
A script with argparse is a program of its own: atlas/entries.py finds it as one to run.
"""
import ast

from frameworks.shared import Made, call_name, function_api, what
from program import argument, names_of


def is_typer(dotted):
    return dotted in ("typer.Typer", "typer.main.Typer")


def command_name(program, f, decorator):
    given = program.string(f["file"], argument(decorator, 0, "name"))
    return given or f["name"].replace("_", "-")


def from_click(program, f, node):
    """True when the decorator's own name, such as click.command or click.group, comes from click."""
    names = names_of(node)
    found = what(program, f["file"], f["outer"], names) if names else None
    return bool(found) and found[0] == "external" and str(found[1]).split(".")[0] in ("click", "asyncclick")


def find(program):
    typers = Made(program, is_typer)
    functions = program.functions
    # Click groups are functions themselves: `@click.group() def cli(): ...`, then `@cli.command()`.
    groups = {f["name"] for f in functions if f["node"] is not None and any(
        isinstance(d, ast.Call) and call_name(d) == "group" and isinstance(d.func, ast.Attribute)
        and from_click(program, f, d.func) for d in f["node"].decorator_list)}
    commands = []
    for fid, f in enumerate(functions):
        for decorator in f["node"].decorator_list if f["node"] is not None else []:
            if not isinstance(decorator, ast.Call) or call_name(decorator) != "command" \
                    or not isinstance(decorator.func, ast.Attribute):
                continue
            on = decorator.func.value
            if from_click(program, f, decorator.func) \
                    or (isinstance(on, ast.Name) and on.id in groups) \
                    or typers.held_by(f["file"], f["outer"], on) is not None:
                commands.append(function_api(program, "COMMAND", command_name(program, f, decorator), fid))
                break
    return commands

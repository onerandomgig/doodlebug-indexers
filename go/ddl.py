"""Tables a Go repository declares: in its .sql files, and as GORM models (which the reader reads).

Go has no one place for a schema. sqlc reads it from schema files (schema.sql, a schema/ folder),
golang-migrate from numbered NNN_name.up.sql files, goose from files whose `-- +goose Down` part undoes
the rest. Every tracked .sql file outside skipped folders is replayed in path order: CREATE TABLE,
ALTER TABLE and DROP TABLE, with atlas/domain.py's own reading of a table's body. A .down.sql file, and
a goose file's Down part, undo a migration and are left out. A GORM model is added after them, unless
a .sql file already declares its table.

A function's SQL held in a package-level constant, as sqlc's generated queries are, is matched to these
tables here, since atlas/domain.py reads only the text inside a function.
"""
from pathlib import Path, PurePosixPath
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "sql"))  # shared SQL reading
from sqltext import alter_table, closing_paren, named_tables, read_table_item, split_top_level, writes  # noqa: E402
from gomods import skipped_folder

STATEMENT = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([\w.\"`]+)\s*\("
    r"|ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?([\w.\"`]+)\s+([^;]+)"
    r"|DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?([\w.\"`]+)", re.I)


def bare(name):
    """A table's name without quotes or its schema: "public"."authors" is authors."""
    return name.replace('"', "").replace("`", "").split(".")[-1] if name else name


def schema_files(files):
    return sorted(p for p in files if p.endswith(".sql") and not p.endswith(".down.sql")
                  and not skipped_folder(PurePosixPath(p).parts[:-1]))


def sql_tables(source, files):
    """Tables from the .sql files, as atlas/domain.py keeps tables: name -> {name, columns, refs, migration}."""
    tables = {}
    for path in schema_files(files):
        text = (source / path).read_text(errors="replace")
        text = re.split(r"--\s*\+goose\s+Down", text, flags=re.I)[0]
        text = re.sub(r"--[^\n]*", "", text)
        for match in STATEMENT.finditer(text):
            created, altered, change, dropped = (bare(g) if i != 2 else g for i, g in enumerate(match.groups()))
            if dropped:
                tables.pop(dropped, None)
            elif created:
                body = text[match.end():closing_paren(text, match.end() - 1)]
                table = tables.setdefault(created, dict(name=created, columns=[], refs=[], migration=path))
                if not table["columns"]:
                    for item in split_top_level(body):
                        read_table_item(item, table)
                for ref in table["refs"]:
                    ref[1] = bare(ref[1])
            elif altered in tables:
                alter_table(tables, altered, change)
    return tables


def schema(source, files, gorm_tables):
    tables = sql_tables(source, files)
    for table in gorm_tables:
        tables.setdefault(table["name"], dict(name=table["name"], columns=table["columns"], refs=table["refs"],
                                              migration=table["migration"]))
    return tables


def constant_access(functions, tables):
    """Give each function the tables named by the SQL constants it uses, in its modelAccess, a write
    winning over a read. Drops the reader's list of those constants."""
    find = named_tables(tables)
    for f in functions:
        used = {name: (mode, line) for name, mode, line in f.get("modelAccess", [])}
        for text, line in f.pop("sql", []):
            for name in set(find.findall(text)):
                mode = "w" if writes(text, re.escape(name)) else "r"
                if name not in used or mode == "w" and used[name][0] == "r":
                    used[name] = (mode, line)
        if used:
            f["modelAccess"] = [[name, mode, line] for name, (mode, line) in used.items()]

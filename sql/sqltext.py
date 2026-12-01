"""Reading SQL text: the columns of a CREATE TABLE, an ALTER TABLE, matching parentheses, and whether a
statement writes a table. Shared by Doodlebug's pipeline (atlas/domain.py) and the Go indexer (go/ddl.py),
which reads schema files; it lives with the indexers so they need nothing outside this folder."""
import re

COLUMN_END = {"NOT", "NULL", "DEFAULT", "PRIMARY", "REFERENCES", "CHECK", "UNIQUE", "GENERATED", "CONSTRAINT", "COLLATE"}
# A write names its table after the verb, perhaps with its schema in front: INSERT INTO bank.accounts.
WRITE_VERB = r"(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+(?:ONLY\s+)?(?:\"?\w+\"?\.)?"


def split_top_level(text):
    """Split on commas that are outside parentheses and quotes."""
    parts, depth, quoted, current = [], 0, False, []
    for ch in text:
        if ch == "'":
            quoted = not quoted
        if not quoted:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "," and depth == 0:
                parts.append("".join(current).strip())
                current = []
                continue
        current.append(ch)
    parts.append("".join(current).strip())
    return [p for p in parts if p]


def closing_paren(text, opening):
    depth, quoted = 0, False
    for index in range(opening, len(text)):
        ch = text[index]
        if ch == "'":
            quoted = not quoted
        elif not quoted and ch == "(":
            depth += 1
        elif not quoted and ch == ")":
            depth -= 1
            if depth == 0:
                return index
    return len(text)


def names(text):
    return [n.strip().strip('"') for n in text.split(",")]


def read_column(item, table):
    words = item.split()
    name = words[0].strip('"')
    kind = []
    for word in words[1:]:
        if word.upper().split("(")[0] in COLUMN_END:
            break
        kind.append(word)
    upper = item.upper()
    column = dict(name=name, type=" ".join(kind), key="PRIMARY KEY" in upper,
                  required="NOT NULL" in upper or "PRIMARY KEY" in upper)
    reference = re.search(r"REFERENCES\s+(\w+)\s*(?:\(([^)]+)\))?", item, re.I)
    if reference:
        table["refs"].append([[name], reference[1], names(reference[2] or "id")])
    return column


def read_table_item(item, table):
    """One comma-separated entry of a CREATE TABLE body: a column or a table constraint."""
    item = re.sub(r"^CONSTRAINT\s+\S+\s+", "", item, flags=re.I)
    head = item.upper()
    if head.startswith("PRIMARY KEY"):
        for name in names(item[item.index("(") + 1:item.index(")")]):
            for column in table["columns"]:
                if column["name"] == name:
                    column.update(key=True, required=True)
    elif head.startswith("FOREIGN KEY"):
        match = re.match(r"FOREIGN KEY\s*\(([^)]+)\)\s*REFERENCES\s+(\w+)\s*\(([^)]+)\)", item, re.I)
        if match:
            table["refs"].append([names(match[1]), match[2], names(match[3])])
    elif not head.startswith(("UNIQUE", "CHECK", "EXCLUDE", "LIKE")):
        table["columns"].append(read_column(item, table))


def alter_table(tables, name, change):
    table = tables[name]
    for action in split_top_level(change):
        add = re.match(r"ADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?(.+)", action, re.I | re.S)
        drop = re.match(r"DROP\s+COLUMN\s+(?:IF\s+EXISTS\s+)?(\w+)", action, re.I)
        rename = re.match(r"RENAME\s+(?:COLUMN\s+)?(\w+)\s+TO\s+(\w+)", action, re.I)
        moved = re.match(r"RENAME\s+TO\s+(\w+)", action, re.I)
        if moved:
            table["name"] = moved[1]
            tables[moved[1]] = tables.pop(name)
        elif rename:
            for column in table["columns"]:
                if column["name"] == rename[1]:
                    column["name"] = rename[2]
        elif drop:
            table["columns"] = [c for c in table["columns"] if c["name"] != drop[1]]
            table["refs"] = [r for r in table["refs"] if drop[1] not in r[0]]
        elif add and not re.match(r"(?:CONSTRAINT\s+\S+\s+)?(CHECK|UNIQUE|PRIMARY|EXCLUDE)", add[1], re.I):
            known = {c["name"] for c in table["columns"]}
            before = len(table["columns"])
            read_table_item(add[1], table)
            if len(table["columns"]) > before and table["columns"][-1]["name"] in known:
                table["columns"].pop()


def named_tables(names):
    """A pattern that finds any of these table names in text, longest first so a name is not cut short."""
    known = sorted((re.escape(name) for name in names if "{" not in name), key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(known) + r")\b") if known else re.compile(r"(?!)")


def writes(text, name):
    """True when the SQL in this text inserts into, updates or deletes from the named table or placeholder."""
    return re.search(WRITE_VERB + name, text, re.I) is not None


# A string constant: `val NAME = "..."`, or a raw string that may run over several lines, `val NAME = """..."""`.

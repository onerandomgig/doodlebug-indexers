"""Tables a Python repository declares in code, and the functions that read and write them.

Django: each model (a class below django.db.models.Model, AbstractUser and the like, or the repository's
own models) that is not `abstract` is a table: `Meta.db_table`, else `<app label>_<model name>`. Its
columns are its fields and those of its abstract bases, a ForeignKey being `<name>_id` with its reference,
and an `id` key when no field is the primary key. A ManyToManyField is a table of its own.
`Order.objects.filter()` and the rest of a manager's or queryset's reading methods read the table;
`create`, `update`, `delete`, `bulk_create` and `get_or_create` write it, as does `order.save()` or
`order.delete()` on a value known to be an Order: made by `Order(...)` or `Order.objects.get(...)`, typed as
one, or `self` in its own methods. `get_object_or_404(Order, ...)` reads it.

SQLAlchemy and SQLModel: a class with a `__tablename__`, or an SQLModel with `table=True`, is a table, with
the columns its Column(), mapped_column() and Field() calls declare. `select(User)`, `session.query(User)`
and `session.get(User, id)` read it; `insert(User)`, `update(User)`, `delete(User)`, and `session.add(user)`
or `session.delete(user)` of a value made as a User, write it.

These go to atlas/domain.py as `schema` and each function's `modelAccess`; the Django calls are also its
`Database` boundaries. SQL in strings is read by atlas/domain.py, as for any language.
"""
import ast
import re
from pathlib import PurePosixPath

from frameworks.django import app_packages
from program import keyword, names_of
from sources import skipped_folder
from walk import chain as chain_of

READS = {"all", "filter", "exclude", "get", "first", "last", "count", "exists", "values", "values_list", "order_by",
         "annotate", "aggregate", "select_related", "prefetch_related", "iterator", "in_bulk", "latest", "earliest",
         "only", "defer", "distinct", "raw", "select_for_update", "none", "dates", "datetimes", "union", "contains",
         "aiterator", "aget", "afirst", "alast", "acount", "aexists"}
WRITES = {"create", "bulk_create", "update", "bulk_update", "delete", "get_or_create", "update_or_create",
          "acreate", "aupdate", "adelete", "aget_or_create", "aupdate_or_create", "abulk_create"}
INSTANCE_WRITES = {"save", "delete", "asave", "adelete"}
# Calls on a model class that give back one of its instances.
MAKES = {"get", "create", "first", "last", "latest", "earliest", "get_or_create", "update_or_create",
         "model_validate", "from_orm", "parse_obj"}
NOT_MODELS = ("Choices", "Manager", "QuerySet", "Field", "Lookup", "Func", "Expression", "Transform", "Aggregate",
              "Index", "Constraint", "Form", "Serializer", "Admin", "Config")


# ---------- which classes are tables ----------

def is_django_base(dotted):
    last = dotted.split(".")[-1]
    return (dotted.startswith("django.") or ".models." in dotted or dotted.startswith("models.")) and \
        (last in ("Model", "AbstractUser", "AbstractBaseUser") or ".models." in dotted) and not last.endswith(NOT_MODELS)


def meta_value(node, name):
    meta = next((s for s in node.body if isinstance(s, ast.ClassDef) and s.name == "Meta"), None)
    if meta is None:
        return None
    return next((s.value for s in meta.body if isinstance(s, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == name for t in s.targets)), None)


class Models:
    def __init__(self, program):
        self.program = program
        self.django, self.alchemy = {}, {}  # class index -> table name
        self.abstract = set()
        apps = app_packages(program)
        for t, record in enumerate(program.types):
            ancestry = program.symbols.ancestry(t)
            external = [name for kind, name in ancestry if kind == "external"]
            node = record["node"]
            if record["parent"] is not None:  # a Meta or a nested class is not a model
                continue
            if any(is_django_base(name) for name in external):
                abstract = meta_value(node, "abstract")
                if isinstance(abstract, ast.Constant) and abstract.value is True:
                    self.abstract.add(t)
                else:
                    self.django[t] = self.django_table(t, apps)
            elif any(isinstance(s, ast.Assign) and any(isinstance(x, ast.Name) and x.id == "__tablename__" for x in s.targets)
                     for s in node.body) or (any(name.split(".")[-1] == "SQLModel" for name in external)
                                             and any(k.arg == "table" for k in node.keywords)):
                self.alchemy[t] = self.alchemy_table(t)
        # A manager class a model uses, `objects = UserManager()`: its `self.model` is that model.
        self.managers = {}
        for t in self.django:
            for statement in program.types[t]["node"].body:
                if isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Call):
                    names = names_of(statement.value.func)
                    hit = program.symbols.lookup(program.paths[program.types[t]["file"]], names) if names else None
                    if hit and hit[0] == "class":
                        self.managers.setdefault(hit[1], t)
        self.by_name = {}
        for t in list(self.django) + list(self.alchemy):
            self.by_name.setdefault(program.types[t]["name"], []).append(t)

    def django_table(self, t, apps):
        record = self.program.types[t]
        file = record["file"]
        named = self.program.string(file, meta_value(record["node"], "db_table"))
        if named:
            return named
        label = self.program.string(file, meta_value(record["node"], "app_label"))
        if not label:
            dotted = self.program.dotted[self.program.paths[file]]
            app = max((a for a in apps if dotted == a or dotted.startswith(a + ".")), key=len, default=None)
            label = (app or dotted.rsplit(".", 1)[0]).split(".")[-1]
        return f"{label}_{record['name'].lower()}"

    def alchemy_table(self, t):
        record = self.program.types[t]
        for s in record["node"].body:
            if isinstance(s, ast.Assign) and any(isinstance(x, ast.Name) and x.id == "__tablename__" for x in s.targets):
                return self.program.string(record["file"], s.value) or record["name"].lower()
        return record["name"].lower()

    def table_of(self, t):
        return self.django.get(t) or self.alchemy.get(t)

    def model(self, fid, names):
        """The model class a dotted name in a function stands for, or None."""
        for n in (1, 2):
            if len(names) >= n:
                hit = self.program.symbols.in_function(fid, names[:n])
                if hit and hit[0] == "class" and self.table_of(hit[1]):
                    return hit[1], n
        return None

    def named(self, file, node):
        """A model named by a ForeignKey's target: a class, "app.Model", "Model" or "self"."""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            name = node.value.split(".")[-1]
            found = self.by_name.get(name, [])
            return found[0] if len(found) == 1 else None
        names = names_of(node)
        hit = self.program.symbols.lookup(self.program.paths[file], names) if names else None
        return hit[1] if hit and hit[0] == "class" else None

    # ---------- columns ----------

    def django_columns(self, t):
        program = self.program
        columns, refs, extra = [], [], {}
        lineage = program.symbols.lineage(t)
        for owner in reversed(lineage):
            if owner != t and owner not in self.abstract:
                if owner in self.django:  # a concrete parent: this table points at its row
                    parent = program.types[owner]["name"].lower() + "_ptr_id"
                    columns.append(dict(name=parent, type="OneToOneField", key=True, required=True))
                    refs.append([[parent], self.django[owner], ["id"]])
                continue
            record = program.types[owner]
            for statement in record["node"].body:
                if not isinstance(statement, ast.Assign) or not isinstance(statement.value, ast.Call):
                    continue
                target = statement.targets[0]
                kind = (chain_of(statement.value.func) or [""])[-1]
                if not isinstance(target, ast.Name) or not kind.endswith("Field") and kind not in ("ForeignKey", "OneToOneField"):
                    continue
                call = statement.value
                null = keyword(call, "null")
                required = not (isinstance(null, ast.Constant) and null.value is True)
                primary = isinstance(keyword(call, "primary_key"), ast.Constant) and keyword(call, "primary_key").value is True
                if kind == "ManyToManyField":
                    other = self.named(record["file"], call.args[0] if call.args else keyword(call, "to"))
                    extra[target.id] = other
                    continue
                name = target.id
                if kind in ("ForeignKey", "OneToOneField"):
                    other = call.args[0] if call.args else keyword(call, "to")
                    other_index = t if isinstance(other, ast.Constant) and other.value == "self" else self.named(record["file"], other)
                    name = program.string(record["file"], keyword(call, "db_column")) or name + "_id"
                    if other_index is not None and self.table_of(other_index):
                        refs.append([[name], self.table_of(other_index), ["id"]])
                else:
                    name = program.string(record["file"], keyword(call, "db_column")) or name
                columns.append(dict(name=name, type=kind, key=primary, required=required or primary))
        if not any(c["key"] for c in columns):
            columns.insert(0, dict(name="id", type="AutoField", key=True, required=True))
        return columns, refs, extra

    def alchemy_columns(self, t):
        program = self.program
        columns, refs = [], []
        for owner in reversed(program.symbols.lineage(t)):
            record = program.types[owner]
            for statement in record["node"].body:
                target = statement.target if isinstance(statement, ast.AnnAssign) else \
                    statement.targets[0] if isinstance(statement, ast.Assign) else None
                if not isinstance(target, ast.Name) or target.id.startswith("__"):
                    continue
                value = statement.value
                kind = (chain_of(value.func) or [""])[-1] if isinstance(value, ast.Call) else ""
                if kind in ("relationship", "Relationship") or "ClassVar" in ast.unparse(getattr(statement, "annotation", ast.Constant(""))):
                    continue
                if not kind and not isinstance(statement, ast.AnnAssign):
                    continue
                if kind and kind not in ("Column", "mapped_column", "Field"):
                    continue
                primary = isinstance(value, ast.Call) and isinstance(keyword(value, "primary_key"), ast.Constant) \
                    and keyword(value, "primary_key").value is True
                annotation = ast.unparse(statement.annotation) if isinstance(statement, ast.AnnAssign) else ""
                nullable = keyword(value, "nullable") if isinstance(value, ast.Call) else None
                required = primary or not ("None" in annotation or "Optional" in annotation
                                           or isinstance(nullable, ast.Constant) and nullable.value is True)
                for found in self.foreign_keys(record["file"], value):
                    refs.append([[target.id], found[0], [found[1]]])
                columns = [c for c in columns if c["name"] != target.id]
                written = value.args[0] if kind == "Column" and value.args else None
                kind = [n for n in chain_of(written) or [""] if n != "()"][-1] if written is not None else annotation or kind
                columns.append(dict(name=target.id, type=kind.replace("Mapped[", "").rstrip("]"), key=primary, required=required))
        return columns, refs

    def foreign_keys(self, file, value):
        """`ForeignKey("users.id")` inside a column, or `Field(foreign_key="user.id")`, as (table, column)."""
        if not isinstance(value, ast.Call):
            return []
        found = []
        written = keyword(value, "foreign_key")
        texts = [self.program.string(file, written)] if written is not None else []
        for node in ast.walk(value):
            if isinstance(node, ast.Call) and (chain_of(node.func) or [""])[-1] == "ForeignKey" and node.args:
                texts.append(self.program.string(file, node.args[0]))
        for text in texts:
            if text and "." in text:
                table, column = text.rsplit(".", 1)
                found.append((table, column))
        return found

    def schema(self):
        tables = {}
        for t, name in self.django.items():
            columns, refs, extra = self.django_columns(t)
            path = self.program.paths[self.program.types[t]["file"]]
            tables.setdefault(name, dict(name=name, columns=columns, refs=refs, migration=path))
            for field, other in extra.items():
                junction = f"{name}_{field}"
                own = self.program.types[t]["name"].lower() + "_id"
                cols = [dict(name="id", type="AutoField", key=True, required=True),
                        dict(name=own, type="ForeignKey", key=False, required=True)]
                links = [[[own], name, ["id"]]]
                if other is not None and self.table_of(other):
                    theirs = self.program.types[other]["name"].lower() + "_id"
                    if theirs == own:
                        theirs = "to_" + theirs
                    cols.append(dict(name=theirs, type="ForeignKey", key=False, required=True))
                    links.append([[theirs], self.table_of(other), ["id"]])
                tables.setdefault(junction, dict(name=junction, columns=cols, refs=links, migration=path))
        for t, name in self.alchemy.items():
            columns, refs = self.alchemy_columns(t)
            tables.setdefault(name, dict(name=name, columns=columns, refs=refs,
                                         migration=self.program.paths[self.program.types[t]["file"]]))
        return tables


# ---------- what functions touch ----------

def local_models(models, fid):
    """The local names in a function known to hold a model instance: name -> class index."""
    program = models.program
    f = program.functions[fid]
    known = {}
    node = f["node"]
    if node is None:
        return known
    if f["owner"] is not None and models.table_of(f["owner"]):
        known["self"] = f["owner"]
    for arg in [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]:
        if arg.annotation is not None:
            names = annotation_names(arg.annotation)
            hit = models.model(fid, names) if names else None
            if hit:
                known[arg.arg] = hit[0]
    for item in ast.walk(node):
        if isinstance(item, (ast.For, ast.AsyncFor)) and isinstance(item.target, ast.Name):
            names = [n for n in chain_of(item.iter.func if isinstance(item.iter, ast.Call) else item.iter) or [] if n != "()"]
            hit = models.model(fid, names) if names else None
            if hit and hit[0] in models.django and len(names) > hit[1] + 1:  # for order in Order.objects.filter(...)
                known[item.target.id] = hit[0]
        if isinstance(item, (ast.Assign, ast.AnnAssign)) and isinstance(item.value, ast.Call):
            targets = item.targets if isinstance(item, ast.Assign) else [item.target]
            names = [n for n in chain_of(item.value.func) or [] if n != "()"]
            hit = models.model(fid, names) if names else None
            if names == ["self", "model"] and f["owner"] in models.managers:
                hit = (models.managers[f["owner"]], 2)
            makes = hit and (len(names) == hit[1] or names[-1] in MAKES)
            for target in targets:
                if makes and isinstance(target, ast.Name):
                    known[target.id] = hit[0]
                elif makes and isinstance(target, ast.Tuple) and target.elts and isinstance(target.elts[0], ast.Name):
                    known[target.elts[0].id] = hit[0]  # obj, created = Order.objects.get_or_create(...)
    return known


def annotation_names(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value.split("[")[0].strip()]
    if isinstance(node, ast.Subscript):
        node = node.slice.elts[0] if isinstance(node.slice, ast.Tuple) else node.slice
    if isinstance(node, ast.BinOp):
        node = node.left
    return names_of(node)


def site_access(models, fid, site, known):
    """(table, mode, call name, is Django) for one call site, or None."""
    names = [n for n in site["chain"] or []]
    if not names:
        return None
    op = names[-1]
    plain = [n for n in names if n not in ("()", "[]")]
    hit = models.model(fid, plain)
    if hit and hit[0] in models.django and len(plain) > hit[1] + 1 and (op in READS or op in WRITES):
        table = models.django[hit[0]]
        return table, "w" if op in WRITES else "r", ".".join(plain), True
    if len(names) == 2 and names[0] in known and op in INSTANCE_WRITES:
        t = known[names[0]]
        return models.table_of(t), "w", f"{program_name(models, t)}.{op}", t in models.django
    call = site["node"]
    if call.args and op in ("get_object_or_404", "get_list_or_404", "select", "query", "get", "insert", "update",
                            "delete", "add", "merge", "scalars"):
        first = call.args[0]
        if op in ("add", "delete", "merge") and isinstance(first, ast.Name) and first.id in known and len(names) > 1:
            return models.table_of(known[first.id]), "w", None, False
        arg_names = names_of(first)
        model = models.model(fid, arg_names) if arg_names else None
        if model and (op in ("get_object_or_404", "get_list_or_404") or model[0] in models.alchemy):
            return models.table_of(model[0]), "w" if op in ("insert", "update", "delete") else "r", None, False
    return None


def program_name(models, t):
    return models.program.types[t]["name"]


def read_models(program, files, models):
    """The tables declared in code or in a schema .sql file, as atlas/domain.py keeps them, and each
    function's modelAccess."""
    tables = models.schema()
    for name, table in sql_schema(program.source, files).items():
        tables.setdefault(name, table)
    if not models.django and not models.alchemy:
        return tables
    for fid, f in enumerate(program.functions):
        known = local_models(models, fid)
        used = {}
        orm = []
        for site in f["sites"]:
            found = site_access(models, fid, site, known)
            if not found:
                continue
            table, mode, name, django = found
            if table not in used or mode == "w" and used[table][0] == "r":
                used[table] = (mode, site["line"])
            if django and name:
                orm.append(("Database", name, site["line"]))
        if used:
            f["modelAccess"] = [[table, mode, line] for table, (mode, line) in used.items()]
        if orm:
            taken = {(name, line) for _c, name, line in orm}
            f["external"] = [e for e in f["external"] if (e[0], e[1]) not in taken
                             and not any(e[1] == line and name.endswith(e[0]) for name, line in taken)]
            f["boundaries"] += [list(b) for b in dict.fromkeys(orm)]
    return tables


# ---------- tables in .sql files ----------

CREATE = re.compile(r"create\s+table\s+(?:if\s+not\s+exists\s+)?[`\"\[]?(\w+)[`\"\]]?\s*\(", re.I)
CONSTRAINT = ("primary", "foreign", "unique", "constraint", "check", "key", "index")


def sql_schema(source, files):
    """Tables a schema file creates, as Flask's tutorial keeps them in schema.sql. Migrations are
    atlas/domain.py's (Flyway); here a CREATE TABLE in any tracked .sql file outside the skipped folders."""
    tables = {}
    for path in files:
        if not path.endswith(".sql") or any(skipped_folder(p) for p in PurePosixPath(path).parts[:-1]):
            continue
        text = re.sub(r"--[^\n]*", "", (source / path).read_text(errors="replace"))
        for match in CREATE.finditer(text):
            body, depth, end = "", 1, match.end()
            while end < len(text) and depth:
                depth += {"(": 1, ")": -1}.get(text[end], 0)
                end += 1
            body = text[match.end():end - 1]
            columns, refs = [], []
            for item in split_top(body):
                words = item.split()
                if not words:
                    continue
                if words[0].lower() in CONSTRAINT:
                    keys = re.search(r"primary\s+key\s*\(([^)]*)\)", item, re.I)
                    for name in (k.strip(' `"') for k in keys[1].split(",")) if keys else []:
                        for column in columns:
                            if column["name"] == name:
                                column.update(key=True, required=True)
                    foreign = re.search(r"foreign\s+key\s*\(([^)]*)\)\s*references\s+[`\"]?(\w+)[`\"]?\s*\(([^)]*)\)", item, re.I)
                    if foreign:
                        refs.append([[c.strip(' `"') for c in foreign[1].split(",")], foreign[2],
                                     [c.strip(' `"') for c in foreign[3].split(",")]])
                    continue
                name = words[0].strip('`"[]')
                lower = item.lower()
                inline = re.search(r"references\s+[`\"]?(\w+)[`\"]?\s*\(([^)]*)\)", item, re.I)
                if inline:
                    refs.append([[name], inline[1], [inline[2].strip(' `"')]])
                columns.append(dict(name=name, type=words[1] if len(words) > 1 else "", key="primary key" in lower,
                                    required="primary key" in lower or "not null" in lower))
            tables.setdefault(match[1], dict(name=match[1], columns=columns, refs=refs, migration=path))
    return tables


def split_top(body):
    """A CREATE TABLE's items: its text split at the commas outside parentheses."""
    items, depth, part = [], 0, ""
    for c in body:
        depth += {"(": 1, ")": -1}.get(c, 0)
        if c == "," and depth == 0:
            items.append(part.strip())
            part = ""
        else:
            part += c
    return items + [part.strip()]


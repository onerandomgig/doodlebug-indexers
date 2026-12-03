"""Tables a TypeScript repository declares in code, and the functions that read and write them.

Prisma: each `model` in a schema.prisma is a table, named by its @@map when it has one. A call such as
`prisma.account.findMany()` reads it and `tx.account.update()` writes it. The model is known by the
property's name, `account` for model Account, and the operation by Prisma's own method names. The
receiver is not checked, since the generated client is not installed in the checkout.

Drizzle: each `pgTable("users", { ... })` (or mysqlTable, sqliteTable) is a table. `db.select().from(users)`
and joins read it; `db.insert(users)`, `db.update(users)` and `db.delete(users)` write it. The table is
known through the checker, from the variable passed. The relational API, `db.query.users.findMany()`,
reads the table held in the schema's `users` variable.

Medusa: each `model.define("wallet", { ... })` is a table, and the variable it is kept in names the
model. A module's service is made by `MedusaService({ Wallet })`, which gives it `listWallets`,
`retrieveWallet`, `createWallets`, `updateWallets`, `deleteWallets` and a few more. Those
methods exist only as generated types, so a call is known by its name alone: the verb says read or write
and the rest names the model, in the singular or the plural.

Medusa's own models, such as Order and Product, are declared in its packages and not in the project. A
project that depends on Medusa reaches them the same two ways: through a module's service, as
`orderService.retrieveOrder(id)`, and through `query.graph({ entity: "order" })`. Each one the project
uses becomes a table without columns, since the project does not say what they are.

The tables go into the snapshot as atlas/domain.py's would from migrations, with `migration` naming the
file that declares them. SQL in strings, such as `prisma.$queryRaw`, is read by atlas/domain.py as for
any language.
"""
import re

PRISMA_SCALARS = {"String", "Int", "BigInt", "Float", "Decimal", "Boolean", "DateTime", "Json", "Bytes"}


def lower_first(name):
    return name[:1].lower() + name[1:]


def read_prisma(path, text):
    """Each model in a schema.prisma as {model, table, columns, refs, migration}."""
    text = re.sub(r"//[^\n]*", "", text)
    blocks = re.findall(r"^\s*model\s+(\w+)\s*\{(.*?)^\s*\}", text, re.S | re.M)
    names = {model for model, _ in blocks}
    enums = set(re.findall(r"^\s*enum\s+(\w+)", text, re.M))
    tables = {model: (re.search(r'@@map\(\s*"([^"]+)"', body) or [None, model])[1] for model, body in blocks}
    found = []
    for model, body in blocks:
        columns, refs = [], []
        fields = {}
        for line in body.split("\n"):
            field = re.match(r"\s*(\w+)\s+(\w+)(\[\])?(\?)?(.*)", line)
            if not field or line.strip().startswith("@@"):
                continue
            name, kind, many, optional, rest = field.groups()
            column = (re.search(r'@map\(\s*"([^"]+)"', rest) or [None, name])[1]
            fields[name] = column
            relation = re.search(r"@relation\((.*)\)", rest)
            if kind in names and relation:
                own = re.search(r"fields:\s*\[([^\]]*)\]", relation[1])
                other = re.search(r"references:\s*\[([^\]]*)\]", relation[1])
                if own and other:
                    refs.append(([n.strip() for n in own[1].split(",")], kind, [n.strip() for n in other[1].split(",")]))
                continue
            if kind in names or many and kind not in PRISMA_SCALARS | enums:
                continue  # the other side of a relation: no column here
            columns.append(dict(name=column, type=kind + ("[]" if many else ""), key="@id" in rest,
                                required="@id" in rest or not optional))
        ids = re.search(r"@@id\(\s*\[([^\]]*)\]", body)
        for name in (n.strip() for n in ids[1].split(",")) if ids else []:
            for column in columns:
                if column["name"] == fields.get(name, name):
                    column.update(key=True, required=True)
        mapped = [[[fields.get(f, f) for f in own], tables[target], list(other)] for own, target, other in refs]
        found.append(dict(model=model, table=tables[model], columns=columns, refs=mapped, migration=path))
    return found


MEDUSA_MODEL = re.compile(r"(?:const|let|var)\s+(\w+)\s*=\s*model\s*\.\s*define\(\s*[\"'`]([\w.-]+)[\"'`]\s*,\s*\{(.*?)\n\}\)", re.S)
MEDUSA_FIELD = re.compile(r"^\s*(\w+)\s*:\s*model\s*\.\s*(\w+)\((.*)", re.M)
MEDUSA_RELATIONS = {"hasOne", "hasMany", "belongsTo", "manyToMany"}
MEDUSA_READS = ("listAndCount", "list", "retrieve")
MEDUSA_WRITES = ("create", "update", "upsert", "softDelete", "delete", "restore")


# The models of Medusa's commerce modules that a project is likely to read or write.
MEDUSA_OWN = """Order OrderLineItem OrderChange OrderExchange OrderClaim Return Product ProductVariant
ProductCategory ProductCollection ProductTag ProductType ProductOption Cart LineItem Customer CustomerAddress
CustomerGroup Region Payment PaymentCollection PaymentSession Refund Fulfillment FulfillmentSet ShippingOption
ShippingProfile StockLocation InventoryItem InventoryLevel ReservationItem Promotion Campaign PriceList
PriceSet Price SalesChannel Store User Invite ApiKey TaxRate TaxRegion Notification Currency""".split()
# Names a project is as likely to use for something of its own: a marketing campaign, a physical store.
# A method named after one, such as `createCampaign`, says nothing; `query.graph` names the entity outright.
MEDUSA_COMMON_WORDS = {"Campaign", "Store", "Price", "PriceSet", "Notification", "Invite", "Currency", "Return"}
MEDUSA_ALIASES = {"variant": "product_variant", "variants": "product_variant"}


def snake(name):
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def depends_on_medusa(source, files):
    return any(path.endswith("package.json") and '"@medusajs/' in (source / path).read_text(errors="replace")
               for path in files)


def read_medusa(path, text):
    """Each `model.define` in a file as {model, table, columns, migration}. A relation is no column here."""
    found = []
    for variable, table, body in MEDUSA_MODEL.findall(text):
        columns = [dict(name=name, type=kind, key=".primaryKey()" in rest, required=".nullable()" not in rest)
                   for name, kind, rest in MEDUSA_FIELD.findall(body) if kind not in MEDUSA_RELATIONS]
        found.append(dict(model=variable, table=table, columns=columns, migration=path))
    return found


def plurals(name):
    """A model's name as Medusa writes it in a service's method names: itself, and its plural."""
    if name.endswith("y") and name[-2:-1] not in "aeiou":
        return {name, name[:-1] + "ies"}
    return {name, name + ("es" if name.endswith(("s", "x", "ch", "sh")) else "s")}


def medusa_call(name, named):
    """(table, mode) for a call of a generated service method, such as `createWallets`, or None."""
    method = name.rsplit(".", 1)[-1]
    for mode, verbs in (("r", MEDUSA_READS), ("w", MEDUSA_WRITES)):
        for verb in verbs:
            table = method.startswith(verb) and named.get(("medusa", method[len(verb):]))
            if table:
                return table, mode
    return None


def medusa_access(functions, named):
    """Add to each function's `models` the tables its calls of generated Medusa service methods touch, and
    name the table each `query.graph` reads."""
    if not any(kind == "medusa" for kind, _ in named):
        return
    for f in functions:
        for site in f.get("models", []):
            if "medusaEntity" in site:
                entity = MEDUSA_ALIASES.get(site["medusaEntity"], site["medusaEntity"])
                site["table"] = named.get(("medusaEntity", entity))
        for site in f.get("sites", []):
            found = site["target"] is None and site.get("name") and medusa_call(site["name"], named)
            if found:
                f.setdefault("models", []).append(dict(table=found[0], mode=found[1], line=site["line"]))


def medusa_own_tables(functions, tables, named):
    """Add to `tables` each of Medusa's own models the code touches. They have no columns here."""
    own = {table for (kind, _), table in named.items() if kind == "medusaOwn"}
    for f in functions:
        for site in f.get("models", []):
            table = site.get("table")
            if table in own and table not in tables:
                tables[table] = dict(name=table, columns=[], refs=[], migration=None)


def schema_tables(source, files, drizzle):
    """The tables declared in code, as atlas/domain.py keeps tables: name -> {name, columns, refs, migration},
    and how code names them: ("prisma", property) or ("drizzle", variable) -> table name."""
    tables, named = {}, {}
    for path in files:
        if path.endswith(".prisma"):
            for model in read_prisma(path, (source / path).read_text(errors="replace")):
                tables.setdefault(model["table"], dict(name=model["table"], columns=model["columns"],
                                                       refs=model["refs"], migration=path))
                named[("prisma", lower_first(model["model"]))] = model["table"]
        elif re.fullmatch(r".*\.[mc]?ts", path) and "/models/" in "/" + path:
            text = (source / path).read_text(errors="replace")
            for model in read_medusa(path, text) if "model" in text and ".define(" in text else []:
                tables.setdefault(model["table"], dict(name=model["table"], columns=model["columns"], refs=[],
                                                       migration=path))
                named[("medusaEntity", model["table"])] = model["table"]
                for name in plurals(model["model"]):
                    named[("medusa", name)] = model["table"]
    if depends_on_medusa(source, files):
        # The project's own model wins when it has one of the same name.
        for model in MEDUSA_OWN:
            table = snake(model)
            if table in tables:
                continue
            named[("medusaOwn", table)] = table
            named.setdefault(("medusaEntity", table), table)
            for name in plurals(model) if model not in MEDUSA_COMMON_WORDS else []:
                named.setdefault(("medusa", name), table)
    variables = {t["variable"]: t["name"] for t in drizzle}
    for table in drizzle:
        refs = [[own, variables.get(target, target), other] for own, target, other in table["refs"]]
        tables.setdefault(table["name"], dict(name=table["name"], columns=table["columns"], refs=refs,
                                              migration=table["file"]))
        named[("drizzle", table["variable"])] = table["name"]
    return tables, named


def tables_used(sites, named):
    """The tables some Prisma and Drizzle calls touch, as [[table, mode, line]], a write winning over a read."""
    used = {}
    for site in sites:
        if "prisma" in site:
            table = named.get(("prisma", site["prisma"]))
        elif "drizzleQuery" in site:
            table = named.get(("drizzle", site["drizzleQuery"]))
        else:
            table = site.get("table")
        if table and (table not in used or site["mode"] == "w" and used[table][0] == "r"):
            used[table] = (site["mode"], site["line"])
    return [[table, mode, line] for table, (mode, line) in used.items()]


def model_access(functions, named):
    """Give each function the tables its Prisma and Drizzle calls touch, as modelAccess [[table, mode, line]]."""
    for f in functions:
        used = tables_used(f.get("models", []), named)
        if used:
            f["modelAccess"] = used


def handler_access(apis, functions, named):
    """A handler written inline, as in `app.get("/x", async (req) => prisma.user.findMany())`, is part of the
    function that registers it. The tables its own lines touch are the use case's, as its `modelAccess`."""
    for api in apis:
        holder = functions[api["fn"]]
        if api["line"] == holder["line"]:
            continue  # the handler is a whole function, which the use case reaches by its edge
        sites = [s for s in holder.get("models", []) if api["line"] <= s["line"] <= api["endLine"]]
        used = tables_used(sites, named)
        if used:
            api["modelAccess"] = used

"""Spring, for the Java and Kotlin indexers. It reads the annotations the compiler plugins recorded
(records.py), never the source text, and finds:

  routes       a @RestController or @Controller's @GetMapping, @PostMapping, @PutMapping, @PatchMapping,
               @DeleteMapping and @RequestMapping methods, under the class's own @RequestMapping path. A
               mapping written on an interface the controller implements counts too. A @RequestMapping
               with no method answers every method: ANY.
  background   @Scheduled methods, as work that keeps running (caller "Background"), and @KafkaListener,
               @RabbitListener, @JmsListener and @SqsListener methods, as work a message starts (the
               broker is the caller, its topics or queues the path).
  events       @EventListener and @TransactionalEventListener methods, and ApplicationListener classes, are
               internal: a call to publishEvent with an event of their type is a call to each of them.
  tables       Spring Data JPA's @Entity classes as the schema, with columns from fields and @Column, and
               foreign keys from @ManyToOne, @OneToOne, @OneToMany with a @JoinColumn and @ManyToMany.
  data access  a call on a Spring Data repository (an interface extending one of Spring Data's, such as
               JpaRepository<Owner, Integer>) reads its entity's table when named find..., get..., count...
               and the like, and writes it when named save..., delete... and the like, or when its method is
               @Modifying. EntityManager's persist, merge and remove write the entity they are given.
               These are each calling function's `modelAccess`, which atlas/domain.py adds to the SQL it finds.

The jobs and listeners are background use cases named "scheduled:..." or "<broker>:...", which
atlas/domain.py keeps as the indexer gave them, beside the background work it finds from `main` itself.
"""
from collections import defaultdict
import re

STEREOTYPES = "org.springframework.stereotype."
CONTROLLERS = {STEREOTYPES + "Controller", "org.springframework.web.bind.annotation.RestController"}
WEB = "org.springframework.web.bind.annotation."
MAPPINGS = {WEB + "GetMapping": "GET", WEB + "PostMapping": "POST", WEB + "PutMapping": "PUT",
            WEB + "PatchMapping": "PATCH", WEB + "DeleteMapping": "DELETE", WEB + "RequestMapping": None}
SCHEDULED = "org.springframework.scheduling.annotation.Scheduled"
# A listener's annotation: the broker it listens to, and the attributes that name what it listens to.
LISTENERS = {
    "org.springframework.kafka.annotation.KafkaListener": ("Kafka", ["topics", "topicPattern"]),
    "org.springframework.amqp.rabbit.annotation.RabbitListener": ("RabbitMQ", ["queues"]),
    "org.springframework.jms.annotation.JmsListener": ("JMS", ["destination"]),
    "io.awspring.cloud.sqs.annotation.SqsListener": ("SQS", ["value", "queueNames"]),
    "io.awspring.cloud.messaging.listener.annotation.SqsListener": ("SQS", ["value"]),
    "org.springframework.cloud.aws.messaging.listener.annotation.SqsListener": ("SQS", ["value"]),
}
# A listener written on a class runs these methods of it.
HANDLERS = {"Kafka": "org.springframework.kafka.annotation.KafkaHandler",
            "RabbitMQ": "org.springframework.amqp.rabbit.annotation.RabbitHandler"}
EVENT_LISTENERS = {"org.springframework.context.event.EventListener",
                   "org.springframework.transaction.event.TransactionalEventListener"}
APPLICATION_LISTENER = "org.springframework.context.ApplicationListener"
PUBLISH = "org.springframework.context.ApplicationEventPublisher.publishEvent"

PERSISTENCE = ("jakarta.persistence.", "javax.persistence.")
DATA = "org.springframework.data."
READS = ("find", "read", "get", "query", "search", "stream", "count", "exists", "load", "list", "fetch", "select")
WRITES = ("save", "delete", "remove", "insert", "update", "persist", "merge", "flush", "create", "upsert", "store")
COLLECTIONS = {"java.util.List", "java.util.Set", "java.util.Collection", "java.util.Map", "java.lang.Iterable",
               "kotlin.collections.List", "kotlin.collections.MutableList", "kotlin.collections.Set",
               "kotlin.collections.MutableSet", "kotlin.collections.Collection", "kotlin.collections.MutableCollection",
               "kotlin.collections.Map", "kotlin.collections.MutableMap", "java.util.SortedSet"}


# ---------- annotations ----------

def named(annotations, name):
    """The annotation of this class, or None."""
    return next((a for a in annotations if a["name"] == name), None)


def has(annotations, name):
    """True when one of these annotations is `name`, or is itself annotated with it, as @RestController is @Controller."""
    return any(a["name"] == name or name in a["meta"] for a in annotations)


def persistence(annotations, simple):
    """The jakarta.persistence or javax.persistence annotation of this simple name, or None."""
    return next((a for a in annotations if a["name"] in (p + simple for p in PERSISTENCE)), None)


def strings(value):
    """An annotation value as a list of strings: one string, an array of them, or nothing."""
    if value is None:
        return []
    return [v for v in (value if isinstance(value, list) else [value]) if isinstance(v, str)]


def first_sentence(doc):
    return (doc or "").split(". ")[0].rstrip(".")


def words(name):
    """A method's name as a few words, for a use case with no comment: processFindForm is "Process find form"."""
    return snake(name).replace("_", " ").capitalize()


def snake(name):
    """A Java name as Spring Boot names its table or column by default: PetType is pet_type."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


class Spring:
    """One repository's Spring parts. `jvm` is records.Extras.resolved(); `calls` are records.call_record()s."""

    def __init__(self, types, functions, files, jvm, calls):
        self.types, self.functions, self.files, self.calls = types, functions, files, calls
        self.type_annotations, self.function_annotations = jvm["types"], jvm["functions"]
        self.fields, self.generics = jvm["fields"], jvm["generics"]
        self.by_name = {t["qualified"]: cid for cid, t in enumerate(types)}
        self.methods = defaultdict(list)
        for fid, f in enumerate(functions):
            if f["owner"] is not None and f["name"] != "<init>":
                self.methods[f["owner"]].append(fid)
        self.overridden = defaultdict(list)  # function -> the functions it implements
        for fid, f in enumerate(functions):
            for child in f["implementations"]:
                self.overridden[child].append(fid)

    def used(self):
        """True when anything in the repository carries a Spring or persistence annotation."""
        names = [a["name"] for group in (self.type_annotations, self.function_annotations) for some in group.values()
                 for a in some]
        return any(n.startswith(("org.springframework.", "io.awspring.") + PERSISTENCE) for n in names)

    def label(self, fid):
        f = self.functions[fid]
        return (self.types[f["owner"]]["name"] + "." if f["owner"] is not None else "") + f["name"]

    def ancestors(self, cid):
        """The repository's own classes this one extends or implements, nearest first."""
        found, queue = [], list(self.types[cid]["supers"])
        while queue:
            parent = self.by_name.get(queue.pop(0))
            if parent is not None and parent not in found and parent != cid:
                found.append(parent)
                queue.extend(self.types[parent]["supers"])
        return found

    # ---------- layers ----------

    def layer(self, cid):
        """The layer a class's Spring annotations put it in, or None."""
        annotations = self.type_annotations.get(cid, [])
        if any(has(annotations, c) for c in CONTROLLERS):
            return "REST API"
        if has(annotations, STEREOTYPES + "Repository") or self.repository_entity(cid):
            return "Data access"
        if any(persistence(annotations, n) for n in ("Entity", "Embeddable", "MappedSuperclass")):
            return "Model"
        if has(annotations, "org.springframework.context.annotation.Configuration"):
            return "Wiring"
        if has(annotations, STEREOTYPES + "Component"):
            return "Service"
        return None

    # ---------- routes ----------

    def mapping(self, fid):
        """(methods, paths) a function's own mapping annotation says, or one on a method it implements."""
        for holder in [fid] + self.overridden[fid]:
            for annotation in self.function_annotations.get(holder, []):
                if annotation["name"] in MAPPINGS:
                    values = annotation["values"]
                    method = MAPPINGS[annotation["name"]]
                    methods = [method] if method else strings(values.get("method")) or ["ANY"]
                    return methods, strings(values.get("value")) or strings(values.get("path")) or [""]
        return None

    def prefixes(self, cid):
        """The paths a controller's own @RequestMapping, or one on an interface it implements, puts in front."""
        for holder in [cid] + self.ancestors(cid):
            mapping = named(self.type_annotations.get(holder, []), WEB + "RequestMapping")
            if mapping:
                return strings(mapping["values"].get("value")) or strings(mapping["values"].get("path")) or [""]
        return [""]

    def routes(self):
        found = []
        for cid in range(len(self.types)):
            if not any(has(self.type_annotations.get(cid, []), c) for c in CONTROLLERS):
                continue
            for fid in self.methods[cid]:
                mapping = self.mapping(fid)
                if not mapping:
                    continue
                methods, paths = mapping
                for prefix in self.prefixes(cid):
                    for path in paths:
                        for method in methods:
                            found.append(self.case(fid, method, joined(prefix, path)))
        return found

    def case(self, fid, method, path):
        f = self.functions[fid]
        summary = first_sentence(f.get("doc")) or words(f["name"])
        return dict(method=method, path=path, name=f"{method} {path}", summary=summary,
                    module=self.files[f["file"]]["module"], fn=fid, file=f["file"], line=f["line"],
                    endLine=f["endLine"], edges=[[fid, f["line"], "call"]], boundaries=[], external=[])

    # ---------- background work ----------

    def background(self):
        found = []
        for fid in range(len(self.functions)):
            annotations = self.function_annotations.get(fid, [])
            scheduled = named(annotations, SCHEDULED)
            if scheduled:
                found.append(self.work(fid, "BACKGROUND", self.label(fid), "Background",
                                       first_sentence(self.functions[fid].get("doc")) or schedule(scheduled["values"])))
            for name, (broker, attributes) in LISTENERS.items():
                listener = named(annotations, name) or self.class_listener(fid, name, broker)
                if listener:
                    heard = [v for a in attributes for v in strings(listener["values"].get(a))]
                    found.append(self.work(fid, broker.upper(), ", ".join(heard) or self.label(fid), broker,
                                           first_sentence(self.functions[fid].get("doc"))))
        return found

    def class_listener(self, fid, name, broker):
        """A listener written on the class, for a method marked as one of its handlers."""
        owner = self.functions[fid]["owner"]
        handler = HANDLERS.get(broker)
        if owner is None or not handler or not named(self.function_annotations.get(fid, []), handler):
            return None
        return named(self.type_annotations.get(owner, []), name)

    def work(self, fid, method, path, actor, summary):
        f = self.functions[fid]
        title = self.label(fid)
        # Not named "background:...": atlas/domain.py finds those again from main, and keeps these as they are.
        return dict(kind="background", method=method, path=path,
                    name=("scheduled" if method == "BACKGROUND" else method.lower()) + ":" + f["key"], summary=summary, title=title, actor=actor,
                    module=self.files[f["file"]]["module"], fn=fid, file=f["file"], line=f["line"], endLine=f["line"],
                    edges=[[fid, f["line"], "call"]], boundaries=[], external=[])

    # ---------- events ----------

    def link_events(self):
        """A call to publishEvent with an event of a listener's type, or a subtype of it, calls that listener."""
        listeners = defaultdict(list)  # event class name -> listening functions
        for fid in range(len(self.functions)):
            listener = next((a for a in self.function_annotations.get(fid, []) if a["name"] in EVENT_LISTENERS), None)
            if listener:
                events = strings(listener["values"].get("classes")) or strings(listener["values"].get("value"))
                for event in events or parameter_types(self.functions[fid]["key"])[:1]:
                    listeners[event].append(fid)
        for cid, supers in self.generics.items():
            for supertype, arguments in supers:
                if supertype == APPLICATION_LISTENER and arguments:
                    for fid in self.methods[cid]:
                        if self.functions[fid]["name"] == "onApplicationEvent":
                            listeners[arguments[0]].append(fid)
        linked = 0
        for call in self.calls:
            if not call["key"].startswith(PUBLISH + "(") or not call["given"]:
                continue
            event = call["given"][0]
            kinds = [event] + [self.types[c]["qualified"] for c in self.ancestors(self.by_name[event])] \
                if event in self.by_name else [event]
            caller = self.functions[call["caller"]]
            for kind in kinds:
                for fid in listeners.get(kind, []):
                    edge = (fid, call["line"], "call")
                    if edge not in [tuple(e) for e in caller["calls"]]:
                        caller["calls"].append(edge)
                        linked += 1
        return linked

    # ---------- tables ----------

    def entities(self):
        """Every @Entity class, as class number -> table name."""
        found = {}
        for cid in range(len(self.types)):
            annotations = self.type_annotations.get(cid, [])
            entity = persistence(annotations, "Entity")
            if not entity:
                continue
            table = persistence(annotations, "Table")
            name = strings((table or {}).get("values", {}).get("name")) or strings(entity["values"].get("name"))
            found[cid] = snake(name[0] if name else self.types[cid]["name"])
        # An entity that extends another shares its table, unless the parent says each class has its own.
        for cid in list(found):
            root = self.inheritance_root(cid, found)
            if root != cid:
                found[cid] = found[root]
        return found

    def inheritance_root(self, cid, entities):
        root = cid
        for parent in self.ancestors(cid):
            if parent in entities:
                strategy = persistence(self.type_annotations.get(parent, []), "Inheritance")
                kind = strings((strategy or {}).get("values", {}).get("strategy"))
                if kind and kind[0] in ("JOINED", "TABLE_PER_CLASS"):
                    break
                root = parent
        return root

    def mapped_fields(self, cid):
        """A class's fields with those of the mapped superclasses it extends, the furthest first."""
        chain = [p for p in reversed(self.ancestors(cid))
                 if persistence(self.type_annotations.get(p, []), "MappedSuperclass")] + [cid]
        return [field for c in chain for field in self.fields.get(c, [])]

    def schema(self):
        """The tables the entities declare, as atlas/domain.py reads them: name -> {name, columns, refs, migration}."""
        entities = self.entities()
        tables = {}
        for cid, table in entities.items():
            tables.setdefault(table, dict(name=table, columns=[], refs=[], migration=self.files[self.types[cid]["file"]]["path"]))

        def add_column(table, column):
            if all(c["name"] != column["name"] for c in tables[table]["columns"]):
                tables[table]["columns"].append(column)

        def key_of(table_cid):
            for field in self.mapped_fields(table_cid):
                if persistence(field["annotations"], "Id"):
                    return column_name(field)
            return "id"

        later = []  # a @OneToMany's key goes in the other table, after that table's own columns
        for cid, table in entities.items():
            for field in self.mapped_fields(cid):
                annotations = field["annotations"]
                if "static" in field["flags"] or "transient" in field["flags"] or persistence(annotations, "Transient") \
                        or any(a["name"] == "kotlin.jvm.Transient" for a in annotations):
                    continue
                target = self.by_name.get(field["args"][0] if field["type"] in COLLECTIONS and field["args"] else field["type"])
                to_one = persistence(annotations, "ManyToOne") or persistence(annotations, "OneToOne")
                to_many = persistence(annotations, "OneToMany") or persistence(annotations, "ManyToMany")
                if to_one and target in entities:
                    if strings(to_one["values"].get("mappedBy")):
                        continue
                    join = persistence(annotations, "JoinColumn")
                    column = (strings((join or {}).get("values", {}).get("name")) or [snake(field["name"]) + "_id"])[0]
                    add_column(table, dict(name=column, type=self.types[target]["name"], key=False, required=False))
                    tables[table]["refs"].append([[column], entities[target], [key_of(target)]])
                elif to_many and target in entities:
                    later.append((table, cid, field, to_many, target))
                elif to_many or persistence(annotations, "ElementCollection") or field["type"] in COLLECTIONS:
                    continue
                elif persistence(annotations, "Embedded") or (target is not None and persistence(
                        self.type_annotations.get(target, []), "Embeddable")):
                    for inner in self.fields.get(target, []):
                        add_column(table, self.column(inner))
                else:
                    add_column(table, self.column(field))
        for table, cid, field, relation, target in later:
            self.many(table, cid, field, relation, target, entities, tables, key_of)
        return tables

    def many(self, table, cid, field, relation, target, entities, tables, key_of):
        """A @OneToMany with a @JoinColumn puts the key in the other table; a @ManyToMany has a table of its own."""
        if strings(relation["values"].get("mappedBy")):
            return
        if relation["name"].endswith("OneToMany"):
            join = persistence(field["annotations"], "JoinColumn")
            column = strings((join or {}).get("values", {}).get("name"))
            if column:
                other = entities[target]
                if all(c["name"] != column[0] for c in tables[other]["columns"]):
                    tables[other]["columns"].append(dict(name=column[0], type=self.types[cid]["name"], key=False, required=False))
                tables[other]["refs"].append([[column[0]], table, [key_of(cid)]])
            return
        join = persistence(field["annotations"], "JoinTable")
        values = (join or {}).get("values", {})
        name = (strings(values.get("name")) or [table + "_" + entities[target]])[0]
        own = [c.get("name") for c in values.get("joinColumns", []) if isinstance(c, dict)] or [snake(self.types[cid]["name"]) + "_id"]
        other = [c.get("name") for c in values.get("inverseJoinColumns", []) if isinstance(c, dict)] or [snake(field["name"]) + "_id"]
        tables.setdefault(name, dict(name=name, columns=[], refs=[], migration=self.files[self.types[cid]["file"]]["path"]))
        for column in own + other:
            if all(c["name"] != column for c in tables[name]["columns"]):
                tables[name]["columns"].append(dict(name=column, type="", key=True, required=True))
        tables[name]["refs"] += [[own, table, [key_of(cid)]], [other, entities[target], [key_of(target)]]]

    def column(self, field):
        annotations = field["annotations"]
        spec = persistence(annotations, "Column")
        nullable = (spec or {}).get("values", {}).get("nullable")
        key = bool(persistence(annotations, "Id"))
        return dict(name=column_name(field), type=field["type"].rsplit(".", 1)[-1], key=key,
                    required=key or nullable is False)

    # ---------- data access ----------

    def repository_entity(self, cid):
        """The entity a Spring Data repository interface is for, by class name, or None."""
        for supertype, arguments in self.generics.get(cid, []):
            if supertype.startswith(DATA) and supertype.endswith("Repository") and arguments:
                return arguments[0]
        for parent in self.ancestors(cid):
            for supertype, arguments in self.generics.get(parent, []):
                if supertype.startswith(DATA) and supertype.endswith("Repository") and arguments:
                    return arguments[0]
        return None

    def data_access(self):
        """Give each function that calls a repository or the EntityManager the tables it reads and writes."""
        entities = self.entities()
        table_of = {self.types[cid]["qualified"]: table for cid, table in entities.items()}
        repositories = {}
        for cid in range(len(self.types)):
            entity = self.repository_entity(cid)
            if entity in table_of:
                repositories[self.types[cid]["qualified"]] = table_of[entity]
        for call in self.calls:
            name = call["key"].split("(")[0]
            holder, method = name.rsplit(".", 1) if "." in name else ("", name)
            table, mode = None, None
            repository = repositories.get(call["receiver"]) or repositories.get(holder)
            if repository:
                table = repository
                mode = "w" if self.modifies(call["target"]) else access_mode(method)
            elif holder.endswith(".persistence.EntityManager") and call["given"]:
                table = table_of.get(call["given"][0])
                mode = "w" if method in ("persist", "merge", "remove") else "r" if method in ("find", "refresh") else None
            if table and mode:
                found = self.functions[call["caller"]].setdefault("modelAccess", [])
                if [table, mode, call["line"]] not in found:
                    found.append([table, mode, call["line"]])

    def modifies(self, target):
        """True for a repository method marked @Modifying, or whose @Query changes rows."""
        if target is None:
            return False
        annotations = self.function_annotations.get(target, [])
        query = next((a for a in annotations if a["name"].startswith(DATA) and a["name"].endswith(".Query")), None)
        text = " ".join(strings((query or {}).get("values", {}).get("value"))).lstrip().lower()
        return any(a["name"].endswith(".Modifying") for a in annotations) or text.startswith(("update", "delete", "insert"))


def joined(prefix, path):
    """Spring joins a class's path and a method's with one slash. A {name:pattern} variable is {name}."""
    whole = "/" + "/".join(p.strip("/") for p in (prefix, path) if p.strip("/"))
    return re.sub(r"\{(\w+):[^}]*\}", r"{\1}", whole)


def schedule(values):
    """What a @Scheduled says about when it runs, in a few words."""
    if values.get("cron"):
        return "On cron " + str(values["cron"])
    for attribute, words in (("fixedRate", "Every"), ("fixedDelay", "Every"), ("fixedRateString", "Every"),
                             ("fixedDelayString", "Every")):
        if attribute in values:
            unit = values.get("timeUnit", "MILLISECONDS").lower()
            return f"{words} {values[attribute]} {'ms' if unit == 'milliseconds' else unit}"
    return ""


def access_mode(method):
    """"r" or "w" for a repository method by Spring Data's naming, else None."""
    if method.startswith(WRITES):
        return "w"
    if method.startswith(READS):
        return "r"
    return None


def column_name(field):
    spec = persistence(field["annotations"], "Column")
    name = strings((spec or {}).get("values", {}).get("name"))
    return name[0] if name else snake(field["name"].lstrip("_"))


def parameter_types(key):
    inside = key[key.index("(") + 1:-1]
    return [p for p in inside.split(",") if p]


def read(types, functions, files, jvm, calls):
    """Everything Spring adds, or None when the repository does not use it. Adds each function's
    modelAccess, the calls from publishEvent to listeners, and Spring's layers to classes and functions."""
    spring = Spring(types, functions, files, jvm, calls)
    if not spring.used():
        return None
    layers = {cid: spring.layer(cid) for cid in range(len(types))}
    for cid, layer in layers.items():
        if layer:
            types[cid]["layer"] = layer
    for f in functions:
        if f["owner"] is not None and layers[f["owner"]]:
            f["layer"] = layers[f["owner"]]
    spring.data_access()
    events = spring.link_events()
    found = dict(apis=spring.routes(), background=spring.background(), schema=spring.schema())
    print(f"Spring: {len(found['apis'])} routes, {len(found['background'])} jobs and listeners, "
          f"{len(found['schema'])} tables from entities, {events} event calls.", flush=True)
    return found

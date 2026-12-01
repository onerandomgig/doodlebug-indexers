"""What the Kotlin and Java compiler plugins write besides classes, functions and calls, for the framework
adapters in this folder: annotations (A rows), fields and properties (V rows) and the type arguments of
supertypes (G rows), as in `interface OwnerRepository : JpaRepository<Owner, Int>`.

Each indexer reads its rows itself and hands these three kinds to `Extras.take`. Once the classes and
functions are numbered, `Extras.resolved` says what belongs to which:

    types       class number -> [annotation]
    functions   function number -> [annotation]
    fields      class number -> [field]: name, type, args (its type's arguments), flags, annotations, line
    generics    class number -> [(supertype, [type arguments])]

An annotation is {name, values, meta}: its class, the values written in it (a list for an array, the
constant's name for an enum, the class's name for a class), and the annotations its own class carries,
so that @RestController is known to be a @Controller.
"""
from collections import defaultdict
import json
import re


def unescaped(text):
    """A column as it was before the plugin escaped tabs, line breaks and backslashes."""
    return re.sub(r"\\(.)", lambda m: {"t": "\t", "n": "\n", "r": "\r"}.get(m[1], m[1]), text)


class Extras:
    def __init__(self):
        self.annotations = defaultdict(list)  # declaration's id -> [annotation]
        self.fields = []  # (class id, field)
        self.generics = []  # (class id, supertype, [arguments])

    def take(self, cols, line_of):
        """Keep an A, V or G row. False for any other row. `line_of` turns an offset into a line."""
        kind = cols[0]
        if kind == "A":
            values = json.loads(unescaped(cols[3]) or "{}")
            meta = [m for m in (cols + [""])[4].split("|") if m]
            self.annotations[cols[1]].append(dict(name=cols[2], values=values, meta=meta))
        elif kind == "V":
            _, field_id, start, _end, name, type_name, class_id, arguments, flags = (cols + [""] * 9)[:9]
            self.fields.append((class_id, dict(id=field_id, name=name, type=type_name, line=line_of(start),
                                               args=[a for a in arguments.split("|") if a], flags=flags.split())))
        elif kind == "G":
            self.generics.append((cols[1], cols[2], [a for a in cols[3].split("|") if a]))
        else:
            return False
        return True

    def resolved(self, type_ids, function_ids):
        """By class and function number. `type_ids` and `function_ids` map a declaration's id to its number."""
        types = {cid: self.annotations.get(loc, []) for loc, cid in type_ids.items()}
        functions = {fid: self.annotations.get(loc, []) for loc, fid in function_ids.items()}
        fields, generics = defaultdict(list), defaultdict(list)
        for class_id, field in self.fields:
            if class_id in type_ids:
                found = {key: value for key, value in field.items() if key != "id"}
                fields[type_ids[class_id]].append(dict(found, annotations=self.annotations.get(field["id"], [])))
        for class_id, supertype, arguments in self.generics:
            if class_id in type_ids:
                generics[type_ids[class_id]].append((supertype, arguments))
        return dict(types=types, functions=functions, fields=dict(fields), generics=dict(generics))


def call_record(caller, line, cols, target):
    """One call for the adapters: who makes it, on which line, what it calls (its key, and its number when it
    is in the repository), the static type it is made on, and the static types of what it is given."""
    receiver, given = (cols + ["", ""])[10:12]
    return dict(caller=caller, line=line, key=cols[4], target=target, receiver=receiver,
                given=given.split(",") if given else [])

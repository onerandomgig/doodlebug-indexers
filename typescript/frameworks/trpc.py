"""tRPC: each procedure of a router, `router({ list: publicProcedure.input(schema).query(resolver) })`, is a use
case with the method QUERY, MUTATION or SUBSCRIPTION and its dotted path from the router nothing nests:
`post.list` for `list` in `postRouter`, nested as `appRouter = router({ post: postRouter })`. A router counts
when it is made by a call into `@trpc/server`, followed back through `export const router = t.router`.
The resolver's calls are the use case's, as a handler written inline is a route's."""
from frameworks.shared import api_for

METHODS = {"query": "QUERY", "mutation": "MUTATION", "subscription": "SUBSCRIPTION"}


def find(extracted, functions, files, modules):
    routers = extracted["routers"]
    by_variable = {r["variable"]: i for i, r in enumerate(routers) if r["variable"]}
    procedures = [[] for _ in routers]
    for p in extracted["procedures"]:
        procedures[p["router"]].append(p)
    nested = {by_variable[c["router"]] for r in routers for c in r["children"] if c["router"] in by_variable}

    operations = []

    def read(index, keys, seen):
        for p in procedures[index]:
            path = ".".join(keys + p["keys"])
            operations.append(api_for(METHODS[p["type"]], path, p, functions, files))
        for child in routers[index]["children"]:
            inner = by_variable.get(child["router"])
            if inner is not None and inner not in seen:
                read(inner, keys + child["keys"], seen | {inner})

    for index in range(len(routers)):
        if index not in nested:
            read(index, [], {index})
    return operations

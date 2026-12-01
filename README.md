# Doodlebug indexers

How [Doodlebug](https://doodlebug.pro) reads code. Each language is read by its own compiler or type checker,
never guessed from names: the Kotlin and Java compilers, the TypeScript checker, Pyright for Python, and
`go/types` for Go. What comes out is a set of facts (modules, files, classes, functions, every call between
them, the routes and jobs a request or timer comes in through, and the tables the code reads and writes) that
Doodlebug draws as a map, sequence diagrams and a commit-by-commit audit.

These are the indexers the Doodlebug app runs, published so you can see exactly how your code is read, check
it, and add what is missing. The app itself is not open source.

## What is Doodlebug?

Doodlebug is a Mac app that helps you understand and audit the code your AI writes. Open a repository and it
draws one map of what the code does: from the architecture down to a single function, every request as a
sequence diagram, your data and how it changes, and what each commit touched and which rules it broke. Your code
never leaves your computer.

- See it working on real open-source code, no install needed: [doodlebug.pro/explore](https://doodlebug.pro/explore)
- Download it, free for 7 days: [doodlebug.pro](https://doodlebug.pro)

## Run one

```bash
python3 index.py path/to/a/git/repository -o facts.json
```

It checks out the repository's current commit into a temporary folder (your working copy is never touched or
read), picks the first indexer that understands it, and writes its facts as JSON. Each language needs the
toolchain the repository already builds with; the README in each folder says exactly what, and anything an
indexer downloads (a pinned parser, a type checker) goes under `ATLAS_HOME` when it is set.

## Languages and frameworks

| Indexer | Folder | Status |
|---|---|---|
| Kotlin indexer | `kotlin/` | Working. Gradle projects, Ktor and Spring routes, Java beside Kotlin in the same build. |
| TypeScript indexer | `typescript/` | Working. Workspace packages; Express, Fastify, Hono, Koa, Next.js and NestJS routes, tRPC procedures, Nest schedules and queues, Next.js middleware and server actions; Prisma and Drizzle tables. |
| Java indexer | `java/` | Working. Maven and Gradle projects, read by a javac plugin; Spring routes, schedules and listeners, JPA entities and Spring Data repositories (`jvm/spring.py`, shared with Kotlin). |
| Python indexer | `python/` | Working. Pyright's resolved calls; Django apps, Django and REST framework routes, FastAPI, Flask; Celery, APScheduler, management commands; Django, SQLAlchemy and SQLModel tables. |
| Go indexer | `go/` | Working. Modules and packages; net/http, Gin, Echo and chi routes, gRPC services, tickers and cron jobs; sqlc queries, GORM models and SQL schema files. |

A repository whose framework is not recognised still gets its map, but no use cases. A new framework is usually
one small file in that language's `frameworks/` folder that only finds entry points (routes, handlers, jobs).
Each language folder has a fixture that exercises every adapter; please add to it with yours.

Shared code: `jvm/` (what Kotlin and Java share: Spring, JDKs, records) and `sql/` (reading SQL text: CREATE and
ALTER TABLE, and which statements write which tables).

Names like `atlas/domain.py` below refer to Doodlebug's own pipeline, which turns these facts into the map. It
is not in this repository.

## What an indexer is

A folder with an `indexer.py` that has two functions:

- `understands(source)` returns true when the checkout at `source` is code this indexer can read. The first indexer that says yes is used.
- `index(source, work)` returns the facts as a dictionary. `source` is a clean checkout it may build in. `work` is scratch space.

It may also offer `reads(files)`, the same answer as `understands` from the list of paths git tracks, so the desktop app can say quickly which repositories in a folder it can index (`atlas/projects.py`). Without it, `understands` is asked of the folder.

It may also offer two functions that help `atlas/background.py` find work no request starts. Without them, every call counts as made straight away, and all such work gets the one caller "Background".

- `callback(code, fn, line, name)` returns true when the call to `name` on `line` of function `fn` sits in code handed to someone else to run later, such as a lambda given to the web server. `code` is the file's text.
- `repeats(fn)` returns true when the function keeps running on its own: a loop on a timer, a schedule. Such work gets the caller "Background", and work that runs once gets "Start-up".

It may also offer `sql_text(text)`, for `atlas/domain.py`: the text with everything that cannot be SQL turned to spaces, offsets kept. Table names are then looked for only in what is left. Without it, all of a function's text is searched, which suits Kotlin, whose SQL sits in `val`s and strings the search reads around. The TypeScript indexer keeps only strings that read as SQL.

It may also offer one that helps `atlas/changes.py` place the lines a commit removed. Without it, removed lines are counted per file only.

- `code_regions(path, text)` reads one file's text, as it is today or as it was before a commit, and says where its functions and route handlers are, or returns None for a file it does not read. `functions` each have `name`, `owner` (the class's name, `""` for an anonymous one, None at top level), `outer` (the name of the function it is declared inside), `types` (the simple names of its parameter types), `first` and `last` (lines). `handlers` each have `method`, `path` (as written, so a constant keeps its name), `function` (the one it is registered in), `first` and `last`. `quiet` lists the lines with no code, only space or a comment. The Kotlin indexer's is in `kotlin/regions.py`; it reads text, not a parse tree, so it matches brackets with strings and comments blanked.

## The facts it returns

Positions are character offsets into the file's text. Lines start at 1. References between lists are positions in those lists.

| Key | What it holds |
|---|---|
| `language` | The language's name. |
| `modules` | The buildable parts. Each has `id`, `path` (its folder), `description`, and `deps` (other modules it depends on). |
| `files` | Every source file: `path`, `module`, `package`, `layer`, and `code` (its full text). |
| `types` | Classes and the like: `file`, `name`, `qualified`, `kind`, `parent` (the type it is nested in), `supers`, `doc`, `line`, `endLine`, `start`, `end`. |
| `functions` | Functions and constructors: `file`, `name`, `key` (a unique signature), `owner` (its type), `outer` (the function it is declared inside), `doc`, `layer`, `line`, `endLine`, `start`, `end`, `calls` (each `[function, line, kind]`; a constructor's include the calls in its class's init blocks and property initializers, whose lines lie outside its own; kind is `call`, `construct`, `reference`, or `held` for running a function a `val` holds, set where it is declared or from a constructor parameter's default, such as `matches(a, b)` with `val matches = Token()::matches`; `held default` when some construction passes that parameter, so the default is one of the functions that may run), `takesFunction` (true when a parameter is a function, so it runs code its caller hands it, as a wrapper does), `implementations` (functions that override it), `boundaries` (calls out to a database, cache or HTTP client, each `[category, call, line]` with category `Database`, `Redis` or `HTTP client`; `atlas/domain.py` reads a `Redis` call's last name part as the Redis command it runs). Optional, for following only the calls a use case can make: `defaults` (one entry per parameter, as in `key`: `"null"`, `"true"` or `"false"` when that is its literal default, else `""`; left out when none is) and `callFacts` (each `[call, args, guards]` for the entry of `calls` at position `call`; `args` has one token per parameter of the callee: a literal `"null"`, `"true"` or `"false"`, `"-"` when left out so the default applies, `"p<n>"` for the caller's own parameter n handed on unchanged, `""` for anything else, or is empty when nothing is known; `guards` lists `[n, test]`, meaning the call runs only when the caller's parameter n is `"null"`, `"!null"`, `"true"` or `"false"`; a call with neither is left out). Parameters are counted as in `key`, so an extension receiver is parameter 0. A guard must be certain: when unsure, an indexer records none. |
| `apis` | The operations the code serves: `method` (`ANY` for a handler that answers every method), `path`, `name`, `summary`, `module`, and where it is handled: `fn` (the function that registers it), `file`, `line` and `endLine` (the handler's own lines), `edges` (the calls the handler makes), and optionally `edgeArgs` (each `[edge, args]`, `args` as in `callFacts`). |
| `layers` | The names used in `layer`. |
| `schema` | Optional: tables the code declares, used when the repository has no Flyway migrations, as name -> `{name, columns, refs, migration}` with `migration` the file that declares it (a Prisma schema, a Drizzle table). |

Two optional keys on a function: `modelAccess`, the tables it reads or writes through a model library such as Prisma, as `[table name, "r" or "w", line]`, which `atlas/domain.py` adds to what it finds in SQL; and `entry`, true for a function where the program starts, as `main` does, such as a TypeScript file's top level when nothing imports the file. A use case may carry `modelAccess` too, for a handler written inline in the function that registers it.

`atlas/build.py` adds the rest: the repository's name, tables and entities, recent commits, descriptions, the profile's rules and the calls that break them (`rules`, `breaches`), and the decision records (`decisions`). Each use case gets `never`: the calls, as `[function, line, callee]`, it cannot make because a guard around them cannot hold for the arguments it passes. It also adds a use case for each piece of work no request starts, such as a sweep on a timer, a loop an object starts as it is built, or a migration at start-up, found from the calls below `main`. Those have `kind` set to `background`, a `method` of `BACKGROUND` or `START-UP`, the function's name as `path` (for a constructor, its class's name and "constructor"), `fn` set to the start-up function that starts it, and one edge: that call. An indexer may return such use cases itself, for work a framework starts, such as a Nest `@Cron` method, with `kind`, `actor` (`Background` or `Start-up`) and `title` set; they are kept as they are. A use case of kind `action` is a server action a page calls.

## Licence

Apache License 2.0. See `LICENSE`.

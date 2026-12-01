# Python indexer

Reads a git repository written mostly in Python: one with a `pyproject.toml`, a packaging `setup.py` or `setup.cfg`, a Django `manage.py`, or a package (a folder with an `__init__.py`), and more Python sources than Kotlin, Java, TypeScript or Go ones.

## How it works

1. `sources.py` lists the sources (tests, migrations, Alembic, virtual environments and build output left out) and the places imports start from: the top, each folder with a package marker or a `manage.py`, and a `src/` beside one. A module is, deepest first, a Django app named in `INSTALLED_APPS`, a folder with its own package marker when there are several, or a top-level package. Files under none are one module, named after the project. A module depends on another when its files import the other's (`imports.py`).
2. `walk.py` reads each file with Python's own `ast`: every class (with its `<init>`, its `__init__` or one standing for the class), def, method, nested def and property (`<get-name>`). Code that runs when a file is imported (statements outside any def, decorators, class bodies) is the file's `<top level>`; it calls the top levels of the files it imports, and a file nothing imports is an `entry`. Django loads settings, URL configurations and apps by name, so those are such files.
3. `resolve.py` asks Pyright's language server, run headless (`pyright.py`), "go to definition" for every call's callee. A call that lands on a def is a call, on a class a construct of its `<init>`. Overloads give way to their implementation; each member of a union is a call of its own. A function passed by name, `scheduler.add_job(sweep)`, is a `reference`, found from the file's own names (`symbols.py`) and handed over to its receiver. A Protocol's methods list the methods of every class that has all of them, and a method lists those that override it.
4. A call that does not land in the repository is named: from where Pyright found it (`json.dumps`, `sqlalchemy.orm.Session.scalars`), else from the import its receiver comes through, one step back for a local (`httpx.Client.post` for `client = httpx.Client(); client.post()`), else as written. Calls into sqlite3, psycopg, SQLAlchemy, SQLModel, Mongo and the like are `Database` boundaries (a query builder such as `select(User)` is not), redis `Redis`, and requests, httpx, aiohttp and urllib `HTTP client` (`facts.py`).
5. The framework adapters in `frameworks/` find the entry points, one file each: Django (`django.py`, and REST framework ViewSets in `drf.py`), FastAPI, Flask, Celery and APScheduler. Each file's docstring says what it reads.
6. `models.py` reads the tables: Django models (by `db_table`, else `<app>_<model>`), SQLAlchemy classes with a `__tablename__`, SQLModel classes with `table=True`, and `CREATE TABLE` in tracked `.sql` files. Columns, keys and foreign keys come from the fields. `Order.objects.filter()` reads, `Order.objects.create()` and `order.save()` write; `select(Item)` reads, `session.add(item)` writes. These go to `atlas/domain.py` as `schema` and each function's `modelAccess`. `runs.py`'s `sql_text` keeps only the strings that read as a SQL statement, so a URL path `"orders/"` is not the `orders` table.
7. `regions.py` answers `code_regions` for `atlas/changes.py` with `ast` alone: functions named as the index names them, decorated route handlers, and each `path()` in a `urls.py`.

## What it needs

- Node.js 18 or later, for Pyright.
- Pyright, pinned in `package.json` (1.1.414). `pyright.py` installs it once with `npm ci`, here or under `ATLAS_HOME`. Nothing else is installed: not the repository's dependencies, and no Python environment is given to Pyright, so it knows the standard library and the repository, and Django, FastAPI and the rest only by name.
- Python 3.11 or later to run the indexer, whose own parser reads the code: a file in syntax it cannot read has no declarations.

## Why Pyright and not Jedi

Both were run over the same call sites with nothing installed (scripts in the work notes, not in this folder). On Django-Styleguide-Example (849 call sites) they agreed on 187 of 188 in-repository targets, Jedi taking 2.5 s and Pyright 5.1 s. On saleor (4,385 files, 42,632 call sites) they agreed on 14,914; Jedi took 77 s and 1.8 GB, Pyright 105 s and 2.8 GB. Where they differed, Pyright followed `super(Class, cls)` and the method resolution order correctly where Jedi did not, and answered every member of a union (334 sites); Jedi placed 67 calls Pyright did not, mostly by guessing an untyped parameter's type from its callers. Pyright's wrong answers were imports of packages that are not installed read as same-named local files, which `resolve.py` drops. Pyright is a type checker, it installs the way the TypeScript compiler does, and an untyped call stays an honest external one, so it is the resolver.

## What is approximate

- Without the repository's dependencies installed, a call on something from Django, Celery or another package is known by name, not by its declaration. A Django model's own methods and its manager's are found from the model's fields (`objects = OrderManager()`) and from locals made by `Order.objects.get()`, `Order(...)` or typed as one.
- A call on an untyped parameter or value is an external call, named as written (`customer.orders_waiting`).
- A REST framework action the ViewSet does not write itself, such as ModelViewSet's create, starts at the hooks it defines (`get_queryset`, `perform_create`) or its constructor; the serializer's writes are not seen. A generic view such as ListAPIView is the same.
- A path or prefix is what the code says: a string, a constant, an f-string of those, or a settings attribute whose class gives a default. A FastAPI or Flask prefix worked out at run time adds nothing; a Django route worked out at run time is left out.
- A file's `<top level>` runs from its first statement that makes a call to its last. Its calls to imported files' top levels are on the import's line.
- Layers are read from folder and file names (`facts.py`).

## What it does not see

- Wagtail pages, Django admin, Django REST framework's `@api_view` routers other than `DefaultRouter`/`SimpleRouter`-like ones, Starlette routes, Django Ninja, Litestar, aiohttp servers, GraphQL schemas and Channels consumers.
- Celery schedules kept in the database (django-celery-beat), signals' receivers, and `while True:` worker loops.
- Calls through `getattr`, a function held in a dict, or a value Pyright cannot type.
- Django reverse relations (`customer.orders.all()`), raw `Manager.raw()` SQL built from variables, and model inheritance from packages (a Wagtail `Page` subclass's parent table).
- Argument facts and guards (`defaults`, `callFacts`): none are recorded, which `indexers/README.md` allows.

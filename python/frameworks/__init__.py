"""Framework adapters. Each finds the entry points one framework serves (routes, tasks, jobs, commands) as
use cases shaped like indexers/README.md's `apis`, from what the reader found. A new framework is one new
file, added here.

Each adapter has `find(program)`, returning its use cases. One may also add calls the framework makes,
such as a request queuing a Celery task, before the calls are read."""
from frameworks import apscheduler, celery, cli, django, fastapi, flask

ADAPTERS = [django, fastapi, flask, celery, apscheduler, cli]

"""code_regions for atlas/changes.py: where functions and route handlers are in one file's text.

The reading is done by regions.mjs with the TypeScript parser. It is started once and asked about each
file in turn, since changes.py asks about many old versions of files.
"""
import atexit
import json

from node import start_script
from packages import is_source, is_test

_reader = []


def reader():
    if not _reader or _reader[0].poll() is not None:
        _reader[:] = [start_script("regions.mjs")]
        atexit.register(_reader[0].kill)
    return _reader[0]


def code_regions(path, text):
    """{functions, handlers, quiet} for a TypeScript file's text, or None for a file this indexer does not read,
    such as a test or generated code."""
    if not is_source(path) or is_test(text):
        return None
    process = reader()
    process.stdin.write(json.dumps(dict(path=path, text=text)) + "\n")
    process.stdin.flush()
    return json.loads(process.stdout.readline() or "null")

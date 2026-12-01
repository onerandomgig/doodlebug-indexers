"""code_regions for atlas/changes.py: where functions and route handlers are in one file's text.

The reading is done by the reader with go/parser alone (reader/regions.go). It is started once and
asked about each file in turn, since changes.py asks about many old versions of files.
"""
import atexit
import json

from gomods import is_source
from toolchain import start_regions

_reader = []


def reader():
    if not _reader or _reader[0].poll() is not None:
        _reader[:] = [start_regions()]
        atexit.register(_reader[0].kill)
    return _reader[0]


def code_regions(path, text):
    """{functions, handlers, quiet} for a Go file's text, or None for a file this indexer does not read,
    such as a test or protoc's generated code."""
    if not is_source(path):
        return None
    process = reader()
    process.stdin.write(json.dumps(dict(path=path, text=text)) + "\n")
    process.stdin.flush()
    return json.loads(process.stdout.readline() or "null")

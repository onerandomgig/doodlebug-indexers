"""The entry points a TypeScript repository serves. Each framework's adapter in frameworks/ finds its own;
an entry two of them find is kept once, and they are listed in path order."""
from frameworks import ADAPTERS


def extract_apis(extracted, functions, files, modules):
    operations = [api for adapter in ADAPTERS for api in adapter.find(extracted, functions, files, modules)]
    unique_ops = {}
    for api in operations:
        unique_ops.setdefault((api["method"], api["path"], api["fn"], api["line"]), api)
    return sorted(unique_ops.values(), key=lambda a: (a["path"], a["method"]))

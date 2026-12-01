"""Index one repository and write its facts as JSON, as Doodlebug does before it draws the map.

    python3 index.py path/to/repository              facts to stdout
    python3 index.py path/to/repository -o facts.json

It checks out the repository's current commit into a temporary folder, so uncommitted work is never read and
the repository itself is never touched, picks the first indexer whose understands() says yes, and writes what
its index() returns. What the facts hold is in README.md. Each language needs its own toolchain: see the
README in its folder.
"""
from pathlib import Path
import argparse
import importlib.util
import json
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def indexers():
    """Each folder with an indexer.py is one language's indexer, loaded on its own."""
    found = []
    for entry in sorted(HERE.glob("*/indexer.py")):
        sys.path.insert(0, str(entry.parent))
        spec = importlib.util.spec_from_file_location(entry.parent.name + "_indexer", entry)
        module = importlib.util.module_from_spec(spec)
        loaded = set(sys.modules)
        spec.loader.exec_module(module)
        sys.path.remove(str(entry.parent))
        # Indexers name their helpers alike (facts.py, runs.py): forget this one's before loading the next.
        for name in set(sys.modules) - loaded:
            if entry.parent in Path(getattr(sys.modules[name], "__file__", None) or "/").parents:
                del sys.modules[name]
        found.append(module)
    return found


def checkout(repo, into):
    revision = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    subprocess.run(["git", "clone", "--quiet", "--local", "--no-checkout", str(repo), str(into)], check=True)
    subprocess.run(["git", "-C", str(into), "checkout", "--quiet", "--detach", revision], check=True)
    return revision


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("repo", type=Path, help="a git repository")
    parser.add_argument("-o", "--out", type=Path, help="write the facts here instead of to stdout")
    args = parser.parse_args()
    repo = args.repo.resolve()
    with tempfile.TemporaryDirectory(prefix="doodlebug-index-") as tmp:
        source, work = Path(tmp) / "src", Path(tmp) / "work"
        work.mkdir()
        revision = checkout(repo, source)
        indexer = next((i for i in indexers() if i.understands(source)), None)
        if indexer is None:
            raise SystemExit("No indexer here reads this repository: see README.md for the languages.")
        facts = dict(revision=revision, **indexer.index(source, work))
    text = json.dumps(facts, ensure_ascii=False)
    if args.out:
        args.out.write_text(text)
        print(f"{len(facts.get('functions', []))} functions, {len(facts.get('apis', []))} use cases -> {args.out}",
              file=sys.stderr)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()

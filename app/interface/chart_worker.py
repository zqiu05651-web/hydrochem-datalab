"""Start one chart renderer with a Python-level no-symlink policy.

This guard covers Python audit events in this interpreter. It is not an OS
sandbox. The caller still validates each output independently.
"""
from pathlib import Path
import runpy
import sys


def main():
    entry = Path(sys.argv[1]).absolute()
    if entry.name != "charts.py" or entry.parent != Path.cwd():
        raise ValueError("Invalid chart entry point")
    denied = False

    def check(event, args):
        nonlocal denied
        if event == "os.symlink":
            denied = True
            raise RuntimeError("HC_LINK_DENIED")

    sys.addaudithook(check)
    sys.argv = sys.argv[1:]
    sys.path.insert(0, str(entry.parent))
    try:
        runpy.run_path(str(entry), run_name="__main__")
    finally:
        # A plugin may catch an exception and still write a complete manifest.
        if denied:
            print("HC_CHART_SYMLINK_DENIED", file=sys.stderr, flush=True)
            raise SystemExit(78)


if __name__ == "__main__":
    main()

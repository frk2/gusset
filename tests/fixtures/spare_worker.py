"""A kernel worker started ahead of the test that uses it (``tests/fixtures/spare_kernel.py``).

It imports build123d (the slow part of a worker's start: OCCT's libraries), then waits for one line on stdin: the
environment of the test that takes it, as JSON. Only then does it become ``gusset.kernel.worker``, so it reads that
test's environment (its config folder, its fake CLI, ...) exactly as a worker started by that test would.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.pop(0)  # this file's folder (tests/fixtures): only Gusset (on PYTHONPATH) and its dependencies import


def main() -> None:
    # anything an import writes to fd 1 goes to stderr: fd 1 carries the worker's protocol later
    saved = os.dup(1)
    os.dup2(2, 1)
    import build123d  # noqa: F401

    os.dup2(saved, 1)
    os.close(saved)
    line = sys.stdin.readline()
    if not line:
        return  # never taken: the test session ended
    env = json.loads(line)
    os.environ.clear()
    os.environ.update(env)
    from gusset.kernel import worker

    worker.main()


if __name__ == "__main__":
    main()

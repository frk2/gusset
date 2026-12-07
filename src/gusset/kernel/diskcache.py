"""The kernel's results kept on disk in a project's cache folder, keyed by what they were computed from.

A built shape is known by its BREP file's content hash (``content_hash``): the kernel writes each part's and
component's BREP on every build, the same build writes the same bytes (in another process too), and two different
shapes never share a file. A result computed from shapes alone (OCCT's metrics of a shape, the exact Common of two
shapes at two placements) is then the same for the same hashes, with the same OCCT build (``occt_version``).

Every file here is only a cache: one that is missing, unreadable or from another OCCT build is computed again.
Results stay in the project's own cache folder (``.gusset/cache``, a vendor's CAD never leaves its project; a task's
sandbox inside the project shares it: ``project.shared_cache_dir``), and the oldest files go when a folder holds more
than its limit (``prune``)."""

from __future__ import annotations

import functools
import hashlib
import json
import os
from pathlib import Path
from typing import Any


def content_hash(path: str | Path) -> str:
    """The hash of a file's bytes (a BREP the kernel wrote)."""
    h = hashlib.blake2b(digest_size=16)
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


@functools.cache
def occt_version() -> str:
    """The OCCT build's version, with Gusset's patch tag when it has one (``+frk2...``): a result from another
    build is not reused, since Booleans and checks can differ between builds."""
    try:
        from importlib.metadata import version

        return version("cadquery-ocp-novtk")
    except Exception:  # noqa: BLE001 - a frozen build may carry no metadata
        import OCP

        return f"OCP {getattr(OCP, '__version__', '?')}"


def read_json(path: Path) -> Any | None:
    """A cached JSON file, or None when there is none or it does not read; a read marks it as recently used."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    try:
        os.utime(path)
    except OSError:
        pass
    return data


def write_json(path: Path, data: Any) -> None:
    """Write atomically, so a reader in another kernel (the MCP server's) never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def prune(folder: Path, limit: int, group=lambda name: name) -> None:
    """Keep the ``limit`` most recently used groups of files in ``folder`` (``group`` maps a file name to its
    group: a pair's results and its common shapes go together); the rest are removed."""
    try:
        entries = [(e.name, e.stat().st_mtime_ns) for e in os.scandir(folder) if e.is_file()]
    except OSError:
        return
    newest: dict[str, int] = {}
    for name, mtime in entries:
        g = group(name)
        newest[g] = max(newest.get(g, 0), mtime)
    if len(newest) <= limit:
        return
    keep = set(sorted(newest, key=newest.__getitem__, reverse=True)[:limit])
    for name, _mtime in entries:
        if group(name) not in keep:
            try:
                (folder / name).unlink()
            except OSError:
                pass


# ------------------------------------------------------------------ metrics
METRICS_DIR = "metrics"
METRICS_LIMIT = 2000
METRICS_FORMAT = 1  # bump when geometry.metrics changes what it returns


def cached_metrics(shape, brep_hash: str | None, cache_dir: Path | None) -> dict[str, Any]:
    """``geometry.metrics(shape)``, kept per BREP content hash: a big STEP component's validity check and volume
    take seconds, and its BREP is the same on every open."""
    from ..geometry import metrics

    if not brep_hash or cache_dir is None:
        return metrics(shape)
    folder = Path(cache_dir) / METRICS_DIR
    path = folder / f"{brep_hash}.json"
    found = read_json(path)
    if isinstance(found, dict) and found.get("format") == METRICS_FORMAT and found.get("occt") == occt_version() \
            and isinstance(found.get("metrics"), dict):
        return found["metrics"]
    m = metrics(shape)
    try:
        write_json(path, {"format": METRICS_FORMAT, "occt": occt_version(), "metrics": m})
        prune(folder, METRICS_LIMIT)
    except OSError:
        pass  # only a cache
    return m

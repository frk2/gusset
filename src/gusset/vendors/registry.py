"""The registered vendors: Gusset's built-ins (McMaster-Carr) plus every addon a Python package
declares in the ``gusset.vendors`` entry point group, e.g. in its ``pyproject.toml``::

    [project.entry-points."gusset.vendors"]
    acme = "acme_gusset:AcmeVendor"

The entry point names a ``Vendor`` subclass (or an instance, or a function returning one). An addon
that fails to load is skipped and listed in ``load_errors()``; it never breaks the app.
"""

from __future__ import annotations

import threading
from importlib import metadata
from typing import Any

from .base import Vendor, VendorError

GROUP = "gusset.vendors"
_LOCK = threading.Lock()
_VENDORS: dict[str, Vendor] | None = None
_ERRORS: list[dict[str, str]] = []


def _builtins() -> list[Vendor]:
    from .mcmaster import McMasterVendor

    return [McMasterVendor()]


def _instantiate(obj: Any) -> Vendor:
    if isinstance(obj, type) and issubclass(obj, Vendor):
        obj = obj()
    elif callable(obj) and not isinstance(obj, Vendor):
        obj = obj()
    if not isinstance(obj, Vendor) or not obj.id:
        raise VendorError("the entry point is not a Vendor (or has no id)")
    return obj


def _load() -> dict[str, Vendor]:
    out: dict[str, Vendor] = {}
    _ERRORS.clear()
    for v in _builtins():
        out[v.id] = v
    for ep in metadata.entry_points(group=GROUP):
        try:
            v = _instantiate(ep.load())
            if v.id in out:
                raise VendorError(f"vendor id {v.id!r} is already registered")
            out[v.id] = v
        except Exception as exc:  # noqa: BLE001 - a broken addon must not break Gusset
            _ERRORS.append({"entry_point": f"{ep.name} = {ep.value}", "error": f"{type(exc).__name__}: {exc}"})
    return out


def vendors() -> dict[str, Vendor]:
    global _VENDORS
    with _LOCK:
        if _VENDORS is None:
            _VENDORS = _load()
        return dict(_VENDORS)


def get(vendor_id: str | None) -> Vendor | None:
    return vendors().get((vendor_id or "").strip().lower())


def require(vendor_id: str) -> Vendor:
    v = get(vendor_id)
    if v is None:
        raise VendorError(f"no vendor {vendor_id!r}; vendors: {', '.join(vendors())}")
    return v


def reload() -> dict[str, Vendor]:
    """Discover the vendors again (after installing an addon; tests)."""
    global _VENDORS
    with _LOCK:
        _VENDORS = None
    return vendors()


def load_errors() -> list[dict[str, str]]:
    vendors()
    return list(_ERRORS)

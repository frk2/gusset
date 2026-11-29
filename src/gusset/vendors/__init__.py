"""Vendor addons: McMaster-Carr built in, others through the ``gusset.vendors`` entry point group.
See ``base`` for the interface and docs/design.md ("Vendors", "McMaster-Carr rules")."""

from .base import (
    CAPABILITIES,
    ORIGIN_API,
    ORIGIN_DROPPED,
    ORIGIN_IN_APP,
    NotAllowed,
    NotConfigured,
    NotSupported,
    Product,
    RateLimited,
    SettingField,
    Vendor,
    VendorError,
    VendorPolicy,
)
from .registry import get, load_errors, reload, require, vendors

__all__ = ["CAPABILITIES", "ORIGIN_API", "ORIGIN_DROPPED", "ORIGIN_IN_APP", "NotAllowed", "NotConfigured",
           "NotSupported", "Product", "RateLimited", "SettingField", "Vendor", "VendorError", "VendorPolicy", "get",
           "load_errors", "reload", "require", "vendors"]

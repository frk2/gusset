"""Bridges: a made part that joins a floating component to a support (context, templates, tools)."""


class BridgeError(ValueError):
    """A bridge cannot be made as asked (defined here, free of OCCT, so the app imports it before OCCT loads)."""

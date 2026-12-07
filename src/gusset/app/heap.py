"""Short full garbage collections on the UI thread.

Python's full (generation-2) collection walks every container object the collector tracks, and holds the GIL while it
does, so it stalls the UI thread whichever thread triggered it. Gusset's process holds about 230,000 of them once the
window is built (the modules, classes and functions of PySide6, OCP and Gusset, and the window's widgets), and they
live as long as the app: each full collection walked them all for nothing (40 ms on the user's swing arm, freeing
nothing; 3-5 ms after the freeze). ``freeze_long_lived`` moves the objects alive once the window is built to the
collector's permanent generation, which later collections skip; reference counting still frees them. Only ``main``
calls it, once, before the first project opens, so a project's objects, which a later open replaces, stay
collectable (freezing after the first build too left 1,200 of the old project's objects in reference cycles that no
collection could free after one reopen).
"""

from __future__ import annotations

import gc


def freeze_long_lived() -> int:
    """Collect once, then freeze every object alive now. Returns how many objects are frozen."""
    gc.collect()
    gc.freeze()
    return gc.get_freeze_count()

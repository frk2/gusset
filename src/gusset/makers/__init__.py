"""Manufacturers ("makers"): who makes a made part.

``PART = made(by="oshcut", process=SheetMetal(...))`` names the maker; its stock, tooling and limits
then define the part's DFM. ``registry`` lists the makers (built-ins from ``data/makers.toml`` and
``gusset.makers`` addons), ``homegrown`` is the user's own shop, ``compare`` evaluates a part's
process and material at every maker, ``sendcutsend`` converts SendCutSend's public catalog (shipped,
and downloaded again on the user's request) and ``live`` checks and prices parts at OSH Cut and RMFG. See docs/design.md, "Manufacturers".
"""

from .base import KINDS, PROCESS_MACHINES, Maker, MakerError
from .registry import for_process, get, ids, makers, require

__all__ = ["KINDS", "PROCESS_MACHINES", "Maker", "MakerError", "for_process", "get", "ids", "makers", "require"]

"""What holds a component, in words: the model tree's marks (``revolute · 1 DOF``, ``constrained · 3 DOF``,
``⚠ floating``), the same words in the assembly checks' findings, the Checks panel and the status bar. "Floating" is
only for a component nothing holds (no joint, dimension or constraint); one that dimensions or constraints partly hold
says its DOF (decided with Faraz on 2026-12-09). Pure Python: the kernel and the UI both use it."""

from __future__ import annotations

from typing import Any


def hold_words(hold: dict[str, Any]) -> tuple[str, str]:
    """A component's ``hold`` (the kernel's ``hold_of``) as its words and its DOF (``""`` when it shows none):
    ``("revolute", "1 DOF")``, ``("constrained", "3 DOF")``, ``("floating", "")``."""
    kind = hold["kind"]
    dof = f'{hold.get("free", 0)} DOF'
    if kind == "full":
        return "fully constrained", ""
    if kind == "floating":
        return "floating", ""
    if kind == "on_floating":
        return f'on floating {hold["on"]}', dof
    if kind == "joint":
        return str(hold["joint"]), dof
    if kind == "on":
        return f'on {hold["on"]}', dof
    return "constrained", dof


def hold_text(hold: dict[str, Any]) -> str:
    """One line: ``constrained · 3 DOF``, ``floating``."""
    words, dof = hold_words(hold)
    return f"{words} · {dof}" if dof else words


def not_grounded_text(names: list[str], holds: dict[str, dict[str, Any] | None]) -> str:
    """The components no joint connects to the grounded one (the kernel's ``floating`` list), for a status line:
    ``floating: loose, cart; wheel on floating cart · 7 DOF; block constrained · 3 DOF``; ``nothing floating`` when
    none is. Only what nothing holds is called floating; a name without a hold (an older result) is too."""
    alone = [n for n in names if (holds.get(n) or {"kind": "floating"})["kind"] == "floating"]
    held = [f"{n} {hold_text(holds[n])}" for n in names if n not in alone]
    return "; ".join([f"floating: {', '.join(alone)}" if alone else "nothing floating", *held])


def holds_of(asm: dict[str, Any], names: list[str] | None = None) -> dict[str, dict[str, Any]]:
    """Each named instance's ``hold`` from a solved assembly (by default the ``floating`` ones)."""
    want = set((asm.get("floating") or []) if names is None else names)
    return {i["name"]: i["hold"] for i in asm.get("instances") or [] if i["name"] in want and i.get("hold")}

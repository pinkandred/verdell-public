"""Deterministic contract checks. Settles what evidence can settle; judgement stays with review.

A check that cannot be evaluated fails; an unreadable verdict is never a pass (frozen invariant I11).
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass

_SVG_NS = "{http://www.w3.org/2000/svg}"
_HEX = re.compile(r"#[0-9a-fA-F]{6}\b")


@dataclass(frozen=True, slots=True)
class CheckResult:
    check: str
    passed: bool
    detail: str


@dataclass(frozen=True, slots=True)
class ValidationReport:
    results: tuple[CheckResult, ...]

    @property
    def passed(self) -> bool:
        return bool(self.results) and all(r.passed for r in self.results)

    def as_dict(self) -> dict:
        return {"passed": self.passed, "results": [{"check": r.check, "passed": r.passed, "detail": r.detail}
                                                   for r in self.results]}

    def summary(self) -> str:
        ok = sum(r.passed for r in self.results)
        failed = [f"{r.check} ({r.detail})" for r in self.results if not r.passed]
        return f"{ok}/{len(self.results)} checks passed" + (f"; failed: {'; '.join(failed)}" if failed else "")


def validate(data: bytes, checks: tuple[str, ...], *, palette: tuple[str, ...] = ()) -> ValidationReport:
    root, parse_error = _parse_svg(data)
    results = []
    for check in checks:
        name, _, arg = check.partition(":")
        handler = _CHECKS.get(name)
        if handler is None:
            results.append(CheckResult(check, False, "unknown check"))
            continue
        results.append(CheckResult(check, *handler(data, root, parse_error, arg, palette)))
    return ValidationReport(tuple(results))


def _parse_svg(data: bytes):
    try:
        return ET.fromstring(data), ""
    except ET.ParseError as exc:
        return None, str(exc)


def _well_formed(data, root, err, arg, palette):
    if root is None:
        return False, f"not well-formed XML: {err}"
    return (root.tag in ("svg", f"{_SVG_NS}svg")), f"root element is {root.tag}"


def _viewbox(data, root, err, arg, palette):
    if root is None:
        return False, "unparseable"
    vb = root.get("viewBox", "")
    parts = vb.replace(",", " ").split()
    return (len(parts) == 4), f"viewBox={vb!r}"


def _element(data, root, err, arg, palette):
    if root is None:
        return False, "unparseable"
    found = any(el.get("id") == arg for el in root.iter())
    return found, f"element id={arg!r} {'present' if found else 'missing'}"


def _palette_subset(data, root, err, arg, palette):
    if not palette:
        return False, "no project palette to check against"
    used = {c.lower() for c in _HEX.findall(data.decode("utf-8", errors="replace"))}
    allowed = {c.lower() for c in palette}
    extra = sorted(used - allowed)
    return (bool(used) and not extra), f"colors used={sorted(used)}" + (f", outside palette={extra}" if extra else "")


def _max_bytes(data, root, err, arg, palette):
    limit = int(arg or 0)
    return (0 < len(data) <= limit), f"{len(data)} bytes (limit {limit})"


_CHECKS = {
    "svg.well_formed": _well_formed,
    "svg.viewbox": _viewbox,
    "svg.element": _element,
    "svg.palette_subset": _palette_subset,
    "svg.max_bytes": _max_bytes,
}

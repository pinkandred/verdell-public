"""Reading a craft handbook: split on second-level headings, find a section by number or name."""

from __future__ import annotations


def sections(text: str) -> dict[str, str]:
    """``{"5. The pose anchor": "...", ...}`` split on the handbook's second-level headings."""
    found: dict[str, str] = {}
    current, lines = "", []
    for line in text.splitlines():
        if line.startswith("## "):
            if current:
                found[current] = "\n".join(lines).strip()
            current, lines = line[3:].strip(), []
        elif current:
            lines.append(line)
    if current:
        found[current] = "\n".join(lines).strip()
    return found


def section(text: str, query: str) -> tuple[str, str] | None:
    wanted = (query or "").strip().lower()
    if not wanted:
        return None
    for title, body in sections(text).items():
        number, _, name = title.partition(". ")
        if wanted in (number, title.lower(), name.lower()) or wanted in title.lower():
            return title, body
    return None

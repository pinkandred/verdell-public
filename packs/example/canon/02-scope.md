---
category: Rules
title: Scope
---
One public function, `slugify(text: str, max_length: int | None = None) -> str`, in `slugify.py`, standard library
only. `max_length` cuts at a hyphen when it can, and never leaves a trailing hyphen. No command line, no package
upload, no configuration file.

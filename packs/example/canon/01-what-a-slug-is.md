---
category: Rules
title: What a slug is
---
A slug is lowercase ASCII letters, digits and single hyphens. It never starts or ends with a hyphen and never holds
two hyphens in a row. Accented letters become their plain ASCII letter ("é" becomes "e"). Any other character is a
separator. An input with nothing usable gives the empty string, never an error.

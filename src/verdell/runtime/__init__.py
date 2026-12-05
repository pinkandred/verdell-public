"""The runtime boundary.

Everything Verdell needs from its runtime passes through :mod:`verdell.runtime.hermes_backend`,
the only module permitted to import Hermes. The rest of this package is runtime-neutral:
:mod:`.spec` describes an execution in Verdell terms, and :mod:`.bridge` lets runtime-invoked
tool calls find the Verdell execution they belong to.
"""

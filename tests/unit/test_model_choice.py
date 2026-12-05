"""Choosing who does the work, in words."""

import pytest

from verdell.model_choice import read


@pytest.mark.parametrize("text,name,standing", [
    ("use Claude for this", "claude", False),
    ("have Grok try it", "grok", False),
    ("switch to claude code", "claude code", False),
    ("From now on use DeepSeek for this project", "deepseek", True),
    ("run it on gpt-5.6-sol", "gpt-5.6-sol", False),
    ("Have Claude and Astra work out the design", "claude", False),
])
def test_a_named_model_or_agent_is_a_choice(text, name, standing):
    request = read(text, {"gpt-5.6-sol"})
    assert (request.name, request.standing) == (name, standing)


@pytest.mark.parametrize("text", ["integrate with the Gemini API", "use the cache", "with care please",
                                  "use local storage", "call the Claude SDK", "fix the typo"])
def test_ordinary_words_are_not_a_choice(text):
    assert read(text) == read("")


def test_back_to_automatic():
    assert read("ok, back to automatic").automatic
    assert read("let Verdell choose").automatic

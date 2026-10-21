"""ClaudeLLM against a fake SDK client: the request we send and how we read the answer.

The fake mirrors the SDK objects the code touches (the stream context
manager, get_final_message, request_id), so attribute mistakes show up
here instead of in a paid run.
"""

from types import SimpleNamespace

import pytest

from app.agent import llm


class FakeStream:
    def __init__(self, message):
        self.message, self.request_id = message, "req_test"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.message


def message(text='{"ok": true}', stop_reason="end_turn"):
    usage = SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=0, cache_creation_input_tokens=0)
    # A plain namespace has no private SDK attributes such as _request_id.
    return SimpleNamespace(model="claude-sonnet-5-5", stop_reason=stop_reason, usage=usage,
                           content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text=text)])


def claude(answer):
    model = llm.ClaudeLLM(model="claude-sonnet-5-5", effort="high")
    sent = {}

    def stream(**kwargs):
        sent.update(kwargs)
        return FakeStream(answer)

    model.client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))
    return model, sent


REQUEST = llm.Request("generate", "instructions", "reference material", "the story", {"type": "object"})


def test_returns_parsed_json_and_sends_cached_reference():
    model, sent = claude(message())
    # The request ID links the call to its Coolhand trace, for review feedback.
    assert model.complete(REQUEST) == {"ok": True, "_request_id": "req_test"}
    assert sent["model"] == "claude-sonnet-5-5"
    assert sent["thinking"] == {"type": "adaptive"}
    assert sent["output_config"]["format"]["schema"] == {"type": "object"}
    # The reference goes first so every call type shares one cached prefix.
    assert sent["system"][0] == {"type": "text", "text": "reference material", "cache_control": {"type": "ephemeral"}}


@pytest.mark.parametrize("stop_reason", ["refusal", "max_tokens"])
def test_unusable_answers_raise(stop_reason):
    model, _ = claude(message(stop_reason=stop_reason))
    with pytest.raises(llm.LLMError):
        model.complete(REQUEST)

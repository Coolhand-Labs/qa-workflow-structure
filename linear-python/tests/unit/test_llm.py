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
    # The fixed metadata label, then the cached reference: the prefix is the same for every call.
    assert sent["system"][0] == {"type": "text", "text": llm.METADATA_BLOCK}
    assert sent["system"][1] == {"type": "text", "text": "reference material", "cache_control": {"type": "ephemeral"}}


def test_every_call_is_labelled_for_coolhand_both_ways():
    assert "<company>DemoCare</company>" in llm.METADATA_BLOCK
    assert "<category>QA</category>" in llm.METADATA_BLOCK
    assert "<agent>QA test plan agent</agent>" in llm.METADATA_BLOCK
    schema = llm.with_metadata({"type": "object", "properties": {"findings": {"type": "array"}}, "required": ["findings"]})
    assert list(schema["properties"]) == ["request_metadata", "findings"]
    assert schema["required"] == ["request_metadata", "findings"]
    label = schema["properties"]["request_metadata"]["properties"]
    assert {k: v["enum"] for k, v in label.items()} == {
        "company": ["DemoCare"], "category": ["QA"], "agent": ["QA test plan agent"]}


def test_the_label_is_removed_from_the_answer():
    model, sent = claude(message('{"request_metadata": {"company": "DemoCare"}, "findings": []}'))
    assert model.complete(REQUEST) == {"findings": [], "_request_id": "req_test"}
    assert "request_metadata" in sent["output_config"]["format"]["schema"]["properties"]


@pytest.mark.parametrize("stop_reason", ["refusal", "max_tokens"])
def test_unusable_answers_raise(stop_reason):
    model, _ = claude(message(stop_reason=stop_reason))
    with pytest.raises(llm.LLMError):
        model.complete(REQUEST)


@pytest.mark.parametrize("marker", ["[drill:policy]", "\\[drill:policy\\]"])
def test_stub_drill_markers_work_as_linear_stores_them(marker):
    # Linear escapes square brackets in Markdown descriptions.
    request = llm.Request(purpose="generate", system="s", reference="r", task=f"A story.\n\n{marker}", schema={})
    assert llm.StubLLM().complete(request)["policy_conflicts"]
    assert llm.SLOW_MARKER.search("x \\[drill:slow 30s\\]").group(1) == "30"

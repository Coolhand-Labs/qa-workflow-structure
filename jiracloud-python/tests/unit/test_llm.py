"""FoundryLLM through the real OpenAI SDK, against a fake Foundry endpoint (httpx MockTransport).

The SDK (on httpx2) builds and parses real HTTP, so the request body we send, the bearer
token instead of a key, and how we read the answer are all checked as they
would be on the wire, without a paid call.
"""

import json

import httpx2 as httpx   # openai 3.x is built on httpx2 (which Coolhand also captures)
import pytest

from app.agent import improvement, llm

ENDPOINT = "https://qa-demo-test.openai.azure.com"
REQUEST = llm.Request("generate", "instructions", "reference material", "the story", {"type": "object"})


def response_body(text='{"ok": true}', status="completed", refusal=None, incomplete=None):
    content = ([{"type": "refusal", "refusal": refusal}] if refusal
               else [{"type": "output_text", "text": text, "annotations": []}])
    return {
        "id": "resp_test", "object": "response", "created_at": 1_770_000_000, "model": "gpt-5", "status": status,
        "incomplete_details": {"reason": incomplete} if incomplete else None,
        "output": [{"type": "reasoning", "id": "rs_1", "summary": []},
                   {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed", "content": content}],
        "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
        "usage": {"input_tokens": 1200, "output_tokens": 30, "total_tokens": 1230,
                  "input_tokens_details": {"cached_tokens": 1024}, "output_tokens_details": {"reasoning_tokens": 10}},
    }


def foundry(body=None, status_code=200):
    sent = {}

    def handler(request: httpx.Request):
        sent["url"] = str(request.url)
        sent["headers"] = dict(request.headers)
        sent["body"] = json.loads(request.content)
        return httpx.Response(status_code, json=body if body is not None else response_body(),
                              headers={"x-request-id": "req-foundry-1"})

    tokens = []

    def token_provider():
        tokens.append("t")
        return "entra-token"

    model = llm.FoundryLLM(endpoint=ENDPOINT + "/", model="qa-gpt5", effort="high", token_provider=token_provider,
                           http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    model.client = model.client.with_options(max_retries=0)
    return model, sent, tokens


def test_returns_parsed_json_and_the_request_id():
    model, sent, _ = foundry()
    answer = model.complete(REQUEST)
    assert answer == {"ok": True, "_request_id": "req-foundry-1"}
    assert sent["url"] == ENDPOINT + "/openai/v1/responses"
    assert sent["body"]["model"] == "qa-gpt5"


def test_authenticates_with_an_entra_token_never_a_key():
    model, sent, tokens = foundry()
    model.complete(REQUEST)
    assert sent["headers"]["authorization"] == "Bearer entra-token"
    assert "api-key" not in sent["headers"]
    assert tokens, "the token provider is asked for a token on each request"


def test_stable_content_comes_first_for_prompt_caching():
    model, sent, _ = foundry()
    model.complete(REQUEST)
    body = sent["body"]
    assert [m["role"] for m in body["input"]] == ["developer", "developer", "developer", "user"]
    assert [m["content"] for m in body["input"]] == [llm.METADATA_BLOCK, "reference material", "instructions", "the story"]
    assert body["prompt_cache_key"] == f"{improvement.WORKLOAD['key']}/generate"
    assert body["reasoning"] == {"effort": "high"}
    assert body["store"] is False


def test_the_answer_must_follow_the_schema_strictly_with_the_label():
    model, sent, _ = foundry()
    model.complete(REQUEST)
    fmt = sent["body"]["text"]["format"]
    assert fmt["type"] == "json_schema" and fmt["strict"] is True and fmt["name"] == "generate"
    assert fmt["schema"] == llm.with_metadata(REQUEST.schema)
    assert fmt["schema"]["required"][0] == "request_metadata"


def test_the_label_is_removed_from_the_answer():
    text = json.dumps({"request_metadata": llm.METADATA, "ok": True})
    model, _, _ = foundry(response_body(text=text))
    assert model.complete(REQUEST) == {"ok": True, "_request_id": "req-foundry-1"}


@pytest.mark.parametrize("body, message", [
    (response_body(refusal="I can't help with that."), "declined"),
    (response_body(status="incomplete", incomplete="max_output_tokens"), "incomplete"),
    (response_body(text=""), "no text"),
])
def test_unusable_answers_raise(body, message):
    model, _, _ = foundry(body)
    with pytest.raises(llm.LLMError, match=message):
        model.complete(REQUEST)


@pytest.mark.parametrize("status_code, message", [(429, "rate limited"), (400, "Foundry API error 400"),
                                                  (401, "Foundry API error 401")])
def test_api_errors_become_llm_errors(status_code, message):
    model, _, _ = foundry({"error": {"message": "nope", "type": "invalid_request_error", "code": "x"}}, status_code)
    with pytest.raises(llm.LLMError, match=message):
        model.complete(REQUEST)


def test_from_env_picks_foundry_or_the_stub(monkeypatch):
    monkeypatch.setenv("LLM_MODE", "stub")
    assert isinstance(llm.from_env(), llm.StubLLM)
    monkeypatch.setenv("LLM_MODE", "claude")
    with pytest.raises(llm.LLMError, match="foundry"):
        llm.from_env()

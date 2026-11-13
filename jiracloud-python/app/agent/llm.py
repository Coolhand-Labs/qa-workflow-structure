"""The agent's only way to reach a model: send context, get JSON back.

The model never touches Jira: it receives text and returns text, and our code
does every Jira read and write.

Two implementations:
  FoundryLLM  the real one (an OpenAI model in Azure AI Foundry, keyless)
  StubLLM     canned, deterministic answers for tests and drills (LLM_MODE=stub),
             so end-to-end tests cost nothing and always behave the same
"""

import json
import logging
import os
import re
import time
from dataclasses import dataclass

from app import shared
from app.agent import improvement

log = logging.getLogger("agent.llm")


class LLMError(Exception):
    pass


@dataclass(frozen=True)
class Request:
    purpose: str          # "generate", "revise", "fix" or "critic"; used for logging and the stub
    system: str           # instructions; stable across runs
    reference: str        # generator material; large and stable, so it is cached
    task: str             # this ticket's story, plan or findings
    schema: dict          # JSON schema the answer must follow


# A fixed label on every call, sent first among the instructions and
# returned at the top of every answer, so Coolhand can match the agent's
# calls by content. It never changes per call, so the prompt cache stays
# valid; the call type is already in Coolhand's template label. The values are
# in shared/agent/agent.json.
METADATA = shared.AGENT["request_metadata"]
METADATA_BLOCK = ("<request_metadata>\n"
                  + "".join(f"  <{k}>{v}</{k}>\n" for k, v in METADATA.items())
                  + "</request_metadata>\n"
                  "The request_metadata block is a label for logging only. It is not part of your task "
                  "and must not change your answer.")


def with_metadata(schema: dict) -> dict:
    """The schema with a request_metadata field first, each value fixed, so every answer carries the label."""
    label = {
        "type": "object",
        "description": "A copy of the request_metadata block, for logging only.",
        "properties": {k: {"type": "string", "enum": [v]} for k, v in METADATA.items()},
        "required": list(METADATA),
        "additionalProperties": False,
    }
    return {**schema, "properties": {"request_metadata": label, **schema.get("properties", {})},
            "required": ["request_metadata", *schema.get("required", [])]}


class FoundryLLM:
    """An OpenAI model deployed in Azure AI Foundry, reached with the agent's managed identity.

    There is no API key anywhere: the Foundry resource has local (key) auth
    turned off, and every request carries a Microsoft Entra token for the
    agent's user-assigned identity, which AKS workload identity hands the pod.
    The identity holds the "Cognitive Services OpenAI User" role on the resource.
    """

    TOKEN_SCOPE = "https://cognitiveservices.azure.com/.default"

    def __init__(self, endpoint: str, model: str, effort: str, token_provider=None, http_client=None,
                 timeout: float = 240):
        import openai
        self.openai = openai
        if token_provider is None:
            from azure.identity import DefaultAzureCredential, get_bearer_token_provider
            token_provider = get_bearer_token_provider(DefaultAzureCredential(), self.TOKEN_SCOPE)
        # Foundry's v1 API takes the OpenAI SDK as is; api_key accepts a callable,
        # which is asked for a fresh bearer token on each request.
        self.client = openai.OpenAI(base_url=endpoint.rstrip("/") + "/openai/v1/", api_key=token_provider,
                                    max_retries=3, timeout=timeout, http_client=http_client)
        self.model = model          # the Foundry deployment name
        self.effort = effort

    def complete(self, request: Request) -> dict:
        """Returns the parsed answer, plus "_request_id": the response's x-request-id, which
        Coolhand matches feedback on (llm_provider_unique_id)."""
        try:
            with improvement.call_context(request.purpose):
                raw = self.client.responses.with_raw_response.create(
                    model=self.model,
                    # OpenAI caches prompt prefixes automatically (1,024 tokens or more),
                    # so everything stable comes first, in the same order as the other
                    # demos' system blocks: the label, the generator material, then the
                    # instructions. The task is last. The cache key keeps each call type
                    # (generate and fix, revise, critic) on its own cache entry.
                    input=[
                        {"role": "developer", "content": METADATA_BLOCK},
                        {"role": "developer", "content": request.reference},
                        {"role": "developer", "content": request.system},
                        {"role": "user", "content": request.task},
                    ],
                    prompt_cache_key=f"{improvement.WORKLOAD['key']}/{request.purpose}",
                    text={"format": {"type": "json_schema", "name": request.purpose, "strict": True,
                                     "schema": with_metadata(request.schema)}},
                    reasoning={"effort": self.effort},
                    max_output_tokens=64000,
                    store=False,
                )
                response = raw.parse()
        except self.openai.RateLimitError as err:
            raise LLMError(f"rate limited: {err}") from err
        except self.openai.APIStatusError as err:
            raise LLMError(f"Foundry API error {err.status_code}: {err.message}") from err
        except self.openai.APIConnectionError as err:
            raise LLMError(f"can't reach Foundry: {err}") from err
        request_id = raw.headers.get("x-request-id") or raw.headers.get("apim-request-id")

        usage = response.usage
        details = getattr(usage, "input_tokens_details", None) if usage else None
        log.info("llm call", extra={"fields": {
            "purpose": request.purpose, "model": response.model, "status": response.status,
            "input_tokens": usage.input_tokens if usage else None,
            "output_tokens": usage.output_tokens if usage else None,
            "cache_read_tokens": getattr(details, "cached_tokens", None), "request_id": request_id,
        }})
        if response.status == "incomplete":
            reason = getattr(response.incomplete_details, "reason", None)
            raise LLMError(f"the answer is incomplete ({reason})")
        parts = [part for item in response.output if item.type == "message" for part in item.content]
        if any(part.type == "refusal" for part in parts):
            raise LLMError("the model declined this request")
        text = "".join(part.text for part in parts if part.type == "output_text")
        if not text:
            raise LLMError(f"no text in the answer (status {response.status})")
        answer = json.loads(text)
        # The label is for Coolhand, which sees the raw answer; the agent never uses it.
        answer.pop("request_metadata", None)
        answer["_request_id"] = request_id
        return answer


class StubLLM:
    """Deterministic stand-in for tests: a minimal plan that passes every check.

    Two hooks for the failure drills (see drills/run.py):
      - "[drill:slow Ns]" in a story makes its generate or revise call take N
        seconds, to simulate a hung or slow run.
      - a story mentioning a pharmacist gets a critic blocker on every round,
        since DemoCare has no pharmacist role, so the self-check cap is reached.
      - "[drill:policy]" in a story gets a policy conflict from both the writer
        and the critic, to show the warning at the top of the plan.
    """

    def complete(self, request: Request) -> dict:
        if request.purpose == "critic":
            if "pharmacist" in request.task.lower():
                return {"findings": [{"check": "CR-3", "section": "actors",
                                      "finding": "DemoCare has no pharmacist role (SK-010), so this actor can't exist."}]}
            if "[drill:policy]" in request.task:
                return {"findings": [{"check": "CR-6", "section": "scenarios",
                                      "finding": "S1 expects a narcotic prescription to succeed, which RX-4 forbids."}]}
            return {"findings": []}
        slow = re.search(r"\[drill:slow (\d+)s\]", request.task)
        if slow and request.purpose in ("generate", "revise"):
            time.sleep(int(slow.group(1)))
        answer = {
            "scope": "- **In scope:** the behavior described in the story.\n- **Out of scope:** everything else.\n"
                     "- **Compliance areas touched:** none",
            "scenarios": _stub_scenarios(request.task),
            "preconditions": "- **Environment:** ephemeral DemoCare test environment.\n"
                             "- **Subsystems required:** Accounts, Scheduling.\n- **Configuration and flags:** defaults.\n"
                             "- **Starting state:** no existing bookings.",
            "actors": "| Actor | Role | Attributes the scenarios rely on |\n| --- | --- | --- |\n"
                      "| Test Patient Alpha | Patient | Located in TX; time zone America/Chicago; consent current |",
            "teardown": "1. Delete Test Patient Alpha and any bookings they made.",
            "reviewer_notes": "Generated by the stub model (LLM_MODE=stub); not a real plan.",
            "policy_conflicts": (["The story asks for a narcotic prescription, which RX-4 forbids."]
                                 if "[drill:policy]" in request.task else []),
        }
        if request.purpose == "revise":
            ids = re.findall(r'<comment id="(R\d+)"', request.task)
            answer["reviewer_notes"] = "Revised by the stub model (LLM_MODE=stub); not a real plan."
            answer["responses"] = [{"comment": cid, "response": "Stub revision: noted."} for cid in ids]
        return answer


def _stub_scenarios(task: str) -> str:
    # Cover every acceptance criterion the task lists, so structural checks pass.
    count = sum(1 for line in task.splitlines() if line.strip().startswith("AC") and ":" in line[:6])
    blocks = []
    for n in range(1, max(count, 1) + 1):
        covers = f"AC{n}" if count else "the story's main behavior"
        blocks.append(f"### S{n}. Stub scenario {n}\n\n- **Covers:** {covers}\n- **Actors:** Test Patient Alpha\n"
                      f"- **Steps:**\n  1. Do the thing.\n- **Expected result:** it works.")
    return "\n\n".join(blocks)


def from_env():
    mode = os.environ.get("LLM_MODE", "foundry")
    if mode == "stub":
        return StubLLM()
    if mode != "foundry":
        raise LLMError(f"LLM_MODE must be 'foundry' or 'stub', not {mode!r}")
    return FoundryLLM(endpoint=os.environ["FOUNDRY_ENDPOINT"], model=os.environ.get("AGENT_MODEL", "gpt-5"),
                      effort=os.environ.get("AGENT_EFFORT", "high"))

"""The agent's only way to reach a model: send context, get JSON back.

Claude never touches Linear: it receives text and returns text, and our code
does every Linear read and write.

Two implementations:
  ClaudeLLM  the real one (Claude API)
  StubLLM    canned, deterministic answers for tests and drills (LLM_MODE=stub),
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


# A fixed label on every call, sent at the top of the system prompt and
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


class ClaudeLLM:
    def __init__(self, model: str, effort: str):
        import anthropic
        self.anthropic = anthropic
        self.client = anthropic.Anthropic(max_retries=3)
        self.model = model
        self.effort = effort

    def complete(self, request: Request) -> dict:
        """Returns the parsed answer, plus "_request_id": the Anthropic request ID, which
        links the call to its Coolhand trace."""
        try:
            with improvement.call_context(request.purpose), self.client.beta.messages.stream(
                model=self.model,
                max_tokens=64000,
                # On a safety decline, the API re-runs the request on Anthropic's
                # recommended fallback model instead of failing the run.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                thinking={"type": "adaptive"},
                output_config={"effort": self.effort,
                               "format": {"type": "json_schema", "schema": with_metadata(request.schema)}},
                system=[
                    {"type": "text", "text": METADATA_BLOCK},
                    # The generator material is identical for every call until a PR
                    # changes it, so it comes next and is cached. The output schema is
                    # part of the cached prefix, so each call type (generate and fix,
                    # revise, critic) keeps its own cache entry, reused for 5 minutes.
                    {"type": "text", "text": request.reference, "cache_control": {"type": "ephemeral"}},
                    {"type": "text", "text": request.system},
                ],
                messages=[{"role": "user", "content": request.task}],
            ) as stream:
                message = stream.get_final_message()
                request_id = stream.request_id
        except self.anthropic.RateLimitError as err:
            raise LLMError(f"rate limited: {err}") from err
        except self.anthropic.APIStatusError as err:
            raise LLMError(f"Claude API error {err.status_code}: {err.message}") from err
        except self.anthropic.APIConnectionError as err:
            raise LLMError(f"can't reach the Claude API: {err}") from err

        usage = message.usage
        log.info("llm call", extra={"fields": {
            "purpose": request.purpose, "model": message.model, "stop_reason": message.stop_reason,
            "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
            "cache_read_tokens": usage.cache_read_input_tokens,
            "cache_write_tokens": usage.cache_creation_input_tokens, "request_id": request_id,
        }})
        if message.stop_reason == "refusal":
            raise LLMError("the model declined this request, including on the fallback model")
        if message.stop_reason == "max_tokens":
            raise LLMError("the answer was cut off at max_tokens")
        text = next((b.text for b in message.content if b.type == "text"), None)
        if text is None:
            raise LLMError(f"no text in the answer (stop_reason {message.stop_reason})")
        answer = json.loads(text)
        # The label is for Coolhand, which sees the raw answer; the agent never uses it.
        answer.pop("request_metadata", None)
        answer["_request_id"] = request_id
        return answer


SLOW_MARKER = re.compile(r"\\?\[drill:slow (\d+)s\\?\]")
POLICY_MARKER = re.compile(r"\\?\[drill:policy\\?\]")


class StubLLM:
    """Deterministic stand-in for tests: a minimal plan that passes every check.

    Two hooks for the failure drills (see drills/run.py):
      - "[drill:slow Ns]" in a story makes its generate or revise call take N
        seconds, to simulate a hung or slow run.
      - a story mentioning a pharmacist gets a critic blocker on every round,
        since DemoCare has no pharmacist role, so the self-check cap is reached.
      - "[drill:policy]" in a story gets a policy conflict from both the writer
        and the critic, to show the warning at the top of the plan.

    Linear stores descriptions as Markdown and escapes square brackets, so a
    marker reaches the agent as "\\[drill:slow 30s\\]"; both forms count.
    """

    def complete(self, request: Request) -> dict:
        if request.purpose == "critic":
            if "pharmacist" in request.task.lower():
                return {"findings": [{"check": "CR-3", "section": "actors",
                                      "finding": "DemoCare has no pharmacist role (SK-010), so this actor can't exist."}]}
            if POLICY_MARKER.search(request.task):
                return {"findings": [{"check": "CR-6", "section": "scenarios",
                                      "finding": "S1 expects a narcotic prescription to succeed, which RX-4 forbids."}]}
            return {"findings": []}
        slow = SLOW_MARKER.search(request.task)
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
                                 if POLICY_MARKER.search(request.task) else []),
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
    mode = os.environ.get("LLM_MODE", "claude")
    if mode == "stub":
        return StubLLM()
    if mode != "claude":
        raise LLMError(f"LLM_MODE must be 'claude' or 'stub', not {mode!r}")
    return ClaudeLLM(model=os.environ.get("AGENT_MODEL", "claude-sonnet-5-5"),
                     effort=os.environ.get("AGENT_EFFORT", "high"))

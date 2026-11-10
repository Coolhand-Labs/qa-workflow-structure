package com.example.qademo.agent;

import com.example.qademo.Json;
import com.example.qademo.Shared;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.util.Iterator;
import java.util.Map;

/**
 * The agent's only way to reach a model: send context, get JSON back.
 *
 * <p>Claude never touches Azure DevOps: it receives text and returns text, and our code
 * does every Azure DevOps read and write.
 *
 * <p>Two implementations:
 * <ul>
 *   <li>{@link ClaudeLlm} the real one (Claude API)
 *   <li>{@link StubLlm} canned, deterministic answers for tests and drills (LLM_MODE=stub),
 *       so end-to-end tests cost nothing and always behave the same
 * </ul>
 */
public interface Llm {

    /** The parsed answer, and the Anthropic request ID, which links the call to its Coolhand trace. */
    record Answer(ObjectNode json, String requestId) {}

    /**
     * purpose: "generate", "revise", "fix" or "critic"; used for logging and the stub.
     * system: instructions; stable across runs. reference: generator material; large and stable,
     * so it is cached. task: this ticket's story, plan or findings. schema: JSON schema the answer must follow.
     */
    record Request(String purpose, String system, String reference, String task, ObjectNode schema) {}

    class LlmError extends RuntimeException {
        public LlmError(String message) {
            super(message);
        }

        public LlmError(String message, Throwable cause) {
            super(message, cause);
        }
    }

    Answer complete(Request request);

    // A fixed label on every call, sent at the top of the system prompt and
    // returned at the top of every answer, so Coolhand can match the agent's
    // calls by content. It never changes per call, so the prompt cache stays
    // valid; the call type is already in Coolhand's template label. The values are
    // in shared/agent/agent.json.
    JsonNode METADATA = Shared.AGENT.get("request_metadata");
    String METADATA_BLOCK = metadataBlock();

    private static String metadataBlock() {
        StringBuilder out = new StringBuilder("<request_metadata>\n");
        for (Iterator<Map.Entry<String, JsonNode>> it = METADATA.fields(); it.hasNext(); ) {
            Map.Entry<String, JsonNode> e = it.next();
            out.append("  <").append(e.getKey()).append(">").append(e.getValue().asText()).append("</").append(e.getKey()).append(">\n");
        }
        return out.append("</request_metadata>\n")
                  .append("The request_metadata block is a label for logging only. It is not part of your task ")
                  .append("and must not change your answer.").toString();
    }

    /** The schema with a request_metadata field first, each value fixed, so every answer carries the label. */
    static ObjectNode withMetadata(ObjectNode schema) {
        ObjectNode label = Json.object();
        label.put("type", "object");
        label.put("description", "A copy of the request_metadata block, for logging only.");
        ObjectNode properties = label.putObject("properties");
        ArrayNode required = Json.array();
        METADATA.fields().forEachRemaining(e -> {
            ObjectNode value = properties.putObject(e.getKey());
            value.put("type", "string");
            value.putArray("enum").add(e.getValue().asText());
            required.add(e.getKey());
        });
        label.set("required", required);
        label.put("additionalProperties", false);

        ObjectNode out = schema.deepCopy();
        ObjectNode props = Json.object();
        props.set("request_metadata", label);
        if (schema.has("properties")) props.setAll((ObjectNode) schema.get("properties"));
        out.set("properties", props);
        ArrayNode req = Json.array().add("request_metadata");
        if (schema.has("required")) req.addAll((ArrayNode) schema.get("required"));
        out.set("required", req);
        return out;
    }

    static Llm fromEnv() {
        String mode = System.getenv().getOrDefault("LLM_MODE", "claude");
        if (mode.equals("stub")) return new StubLlm();
        if (!mode.equals("claude")) throw new LlmError("LLM_MODE must be 'claude' or 'stub', not '" + mode + "'");
        return new ClaudeLlm(System.getenv().getOrDefault("AGENT_MODEL", "claude-sonnet-5-5"),
                             System.getenv().getOrDefault("AGENT_EFFORT", "high"));
    }
}

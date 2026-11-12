using System.Text.Json.Nodes;

namespace QaDemo.Agent;

/// <summary>
/// The agent's only way to reach a model: send context, get JSON back.
///
/// Claude never touches Jira: it receives text and returns text, and our code does
/// every Jira read and write.
///
/// Two implementations:
///   ClaudeLlm  the real one (Claude API)
///   StubLlm    canned, deterministic answers for tests and drills (LLM_MODE=stub), so
///              end-to-end tests cost nothing and always behave the same
/// </summary>
public interface ILlm
{
    Task<Answer> CompleteAsync(Request request);
}

/// <param name="Purpose">"generate", "revise", "fix" or "critic"; used for logging, the Coolhand template and the stub.</param>
/// <param name="System">Instructions; stable across runs.</param>
/// <param name="Reference">Generator material; large and stable, so it is cached.</param>
/// <param name="Task">This ticket's story, plan or findings.</param>
/// <param name="Schema">JSON schema the answer must follow.</param>
public sealed record Request(string Purpose, string System, string Reference, string Task, JsonObject Schema);

/// <param name="Json">The parsed answer, without the request_metadata label.</param>
/// <param name="RequestId">The Anthropic request ID, which links the call to its Coolhand trace.</param>
public sealed record Answer(JsonObject Json, string? RequestId = null);

public sealed class LlmError(string message, Exception? inner = null) : Exception(message, inner);

public static class Llm
{
    /// <summary>
    /// A fixed label on every call, sent at the top of the system prompt and returned at
    /// the top of every answer, so Coolhand can match the agent's calls by content. It
    /// never changes per call, so the prompt cache stays valid; the call type is already
    /// in Coolhand's template label. The values are in shared/agent/agent.json.
    /// </summary>
    public static readonly JsonObject Metadata = Shared.Agent["request_metadata"]!.AsObject();

    public static readonly string MetadataBlock =
        "<request_metadata>\n"
        + string.Concat(Metadata.Select(e => $"  <{e.Key}>{e.Value!.GetValue<string>()}</{e.Key}>\n"))
        + "</request_metadata>\n"
        + "The request_metadata block is a label for logging only. It is not part of your task "
        + "and must not change your answer.";

    /// <summary>The schema with a request_metadata field first, each value fixed, so every answer carries the label.</summary>
    public static JsonObject WithMetadata(JsonObject schema)
    {
        var properties = new JsonObject();
        var required = new JsonArray();
        foreach (var (key, value) in Metadata)
        {
            properties[key] = new JsonObject { ["type"] = "string", ["enum"] = new JsonArray(value!.GetValue<string>()) };
            required.Add(key);
        }
        var label = new JsonObject
        {
            ["type"] = "object",
            ["description"] = "A copy of the request_metadata block, for logging only.",
            ["properties"] = properties,
            ["required"] = required,
            ["additionalProperties"] = false,
        };

        var output = schema.DeepClone().AsObject();
        var allProperties = new JsonObject { ["request_metadata"] = label };
        if (schema["properties"] is JsonObject existing)
            foreach (var (key, value) in existing) allProperties[key] = value?.DeepClone();
        var allRequired = new JsonArray("request_metadata");
        if (schema["required"] is JsonArray existingRequired)
            foreach (var item in existingRequired) allRequired.Add(item?.DeepClone());
        output["properties"] = allProperties;
        output["required"] = allRequired;
        return output;
    }

    public static ILlm FromEnv()
    {
        var mode = Environment.GetEnvironmentVariable("LLM_MODE") is { Length: > 0 } m ? m : "claude";
        return mode switch
        {
            "stub" => new StubLlm(),
            "claude" => new ClaudeLlm(Environment.GetEnvironmentVariable("AGENT_MODEL") is { Length: > 0 } model ? model : "claude-sonnet-5-5",
                                      Environment.GetEnvironmentVariable("AGENT_EFFORT") is { Length: > 0 } effort ? effort : "high"),
            _ => throw new LlmError($"LLM_MODE must be 'claude' or 'stub', not {Py.Repr(mode)}"),
        };
    }
}

using System.Text.Json;
using System.Text.Json.Nodes;
using Anthropic;
using Anthropic.Exceptions;
using Anthropic.Models.Beta.Messages;

namespace QaDemo.Agent;

/// <summary>
/// The real model: the Claude API through Anthropic's C# SDK.
///
/// The request body is built here as JSON, field for field what the Python runtime sends
/// (tests check it), and handed to the SDK raw. coolhand-csharp's Anthropic integration
/// captures every call at the SDK's HTTP layer, with no other changes here (the Python
/// runtime gets the same from <c>import coolhand</c>). Without a COOLHAND_API_KEY the
/// client is a plain one.
/// </summary>
public sealed class ClaudeLlm : ILlm
{
    static readonly Log log = Log.Get("agent.llm");
    const string FallbackBeta = "server-side-fallback-2026-07-01";

    readonly AnthropicClient _client;
    readonly string _model;
    readonly string _effort;

    public ClaudeLlm(string model, string effort, AnthropicClient? client = null)
    {
        _client = client ?? CoolhandSdk.AnthropicClient(options => options with { MaxRetries = 3 });
        _model = model;
        _effort = effort;
    }

    /// <summary>The request body, as the Python runtime's <c>client.beta.messages.stream(...)</c> sends it.</summary>
    public JsonObject Body(Request request) => new()
    {
        ["model"] = _model,
        ["max_tokens"] = 64000,
        // On a safety decline, the API re-runs the request on Anthropic's recommended
        // fallback model instead of failing the run.
        ["fallbacks"] = "default",
        ["thinking"] = new JsonObject { ["type"] = "adaptive" },
        ["output_config"] = new JsonObject
        {
            ["effort"] = _effort,
            ["format"] = new JsonObject { ["type"] = "json_schema", ["schema"] = Llm.WithMetadata(request.Schema) },
        },
        ["system"] = new JsonArray(
            new JsonObject { ["type"] = "text", ["text"] = Llm.MetadataBlock },
            // The generator material is identical for every call until a PR changes it,
            // so it comes next and is cached. The output schema is part of the cached
            // prefix, so each call type (generate and fix, revise, critic) keeps its own
            // cache entry, reused for 5 minutes.
            new JsonObject { ["type"] = "text", ["text"] = request.Reference, ["cache_control"] = new JsonObject { ["type"] = "ephemeral" } },
            new JsonObject { ["type"] = "text", ["text"] = request.System }),
        ["messages"] = new JsonArray(new JsonObject { ["role"] = "user", ["content"] = request.Task }),
    };

    /// <summary>The parsed answer and the Anthropic request ID, which links the call to its Coolhand trace.</summary>
    public Task<Answer> CompleteAsync(Request request) => Improvement.CallContextAsync(request.Purpose, () => CallAsync(request));

    async Task<Answer> CallAsync(Request request)
    {
        var body = Body(request).ToDictionary(e => e.Key, e => JsonSerializer.SerializeToElement(e.Value));
        var headers = new Dictionary<string, JsonElement> { ["anthropic-beta"] = JsonSerializer.SerializeToElement(new[] { FallbackBeta }) };
        var parameters = MessageCreateParams.FromRawUnchecked(headers, new Dictionary<string, JsonElement>(), body);

        BetaMessage message;
        string? requestId;
        try
        {
            using var response = await _client.WithRawResponse.Beta.Messages.CreateStreaming(parameters);
            requestId = response.RequestID;
            message = await response.Enumerate().Aggregate();
        }
        catch (AnthropicRateLimitException err)
        {
            throw new LlmError($"rate limited: {err.Message}", err);
        }
        catch (AnthropicApiException err)
        {
            throw new LlmError($"Claude API error {(int)err.StatusCode}: {err.Message}", err);
        }
        catch (Exception err) when (err is AnthropicIOException or HttpRequestException or TaskCanceledException)
        {
            throw new LlmError($"can't reach the Claude API: {err.Message}", err);
        }

        var stopReason = message.StopReason is { } reason ? reason.Raw() : null;
        var usage = message.Usage;
        log.Info("llm call", new
        {
            purpose = request.Purpose, model = message.Model.Raw(), stop_reason = stopReason,
            input_tokens = usage.InputTokens, output_tokens = usage.OutputTokens,
            cache_read_tokens = usage.CacheReadInputTokens, cache_write_tokens = usage.CacheCreationInputTokens,
            request_id = requestId,
        });
        if (stopReason == "refusal") throw new LlmError("the model declined this request, including on the fallback model");
        if (stopReason == "max_tokens") throw new LlmError("the answer was cut off at max_tokens");
        string? text = null;
        foreach (var block in message.Content)
        {
            if (block.TryPickText(out var textBlock))
            {
                text = textBlock.Text;
                break;
            }
        }
        if (text is null) throw new LlmError($"no text in the answer (stop_reason {stopReason})");
        var answer = JsonNode.Parse(text)!.AsObject();
        // The label is for Coolhand, which sees the raw answer; the agent never uses it.
        answer.Remove("request_metadata");
        return new Answer(answer, requestId);
    }
}

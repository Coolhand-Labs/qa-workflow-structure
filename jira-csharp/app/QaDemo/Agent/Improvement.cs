using System.Text.Json.Nodes;
using QaDemo.Jira;

namespace QaDemo.Agent;

/// <summary>
/// The improvement layer: what the agent tells Coolhand Labs. See "Improvement layer" in the plan.
///
/// Coolhand records every Claude API call by itself: <see cref="ClaudeLlm"/> builds its
/// Anthropic client through coolhand-csharp's Anthropic integration, which captures each
/// call at the SDK's HTTP layer (a DelegatingHandler). This class adds what it can't see
/// on its own:
///   - which part of the agent made each call (a workload for the agent and a template
///     per call type: generate, revise, fix, critic), and
///   - how the human review of each plan version went: Pass Review is a "like", Fail
///     Review a "dislike" with the review comments as the explanation. The feedback is
///     matched to the Claude call that produced the plan through its Anthropic request
///     ID, stored in plan_versions.
///
/// From traces, feedback and outcomes Coolhand finds recurring problems and proposes
/// changes to generator/ as pull requests. Without a COOLHAND_API_KEY everything here
/// does nothing.
/// </summary>
public static class Improvement
{
    static readonly Log log = Log.Get("agent.improvement");

    public static readonly string Reporter = Shared.Agent["coolhand"]!["reporter"]!.GetValue<string>();
    public static readonly JsonObject Workload = Shared.Agent["coolhand"]!["workload"]!.AsObject();

    /// <summary>The Coolhand client, or null when the improvement layer is off. Tests swap it for a fake.</summary>
    public static Func<ICoolhand?> Client { get; set; } = CoolhandSdk.FromEnvironment;

    /// <summary>Run one Claude call labelled with the agent's workload and the call type.</summary>
    public static Task<T> CallContextAsync<T>(string purpose, Func<Task<T>> call)
    {
        var coolhand = Client();
        if (coolhand is null) return call();
        var key = Workload["key"]!.GetValue<string>();
        return coolhand.WithContextAsync(new CallLabel(Reporter, key, Workload["name"]!.GetValue<string>(),
                                                       Workload["description"]!.GetValue<string>(), $"{key}/{purpose}", purpose), call);
    }

    /// <summary>What ReportReviewAsync sends: the like or dislike, matched on the Anthropic request ID.</summary>
    public static ReviewFeedback ReviewFeedbackFor(string requestId, string outcome, string ticketKey, int version, IReadOnlyList<Comment> comments)
    {
        string explanation;
        if (outcome == "pass")
            explanation = $"Passed human review in Jira ({ticketKey}, plan version {version}).";
        else if (comments.Count > 0)
            explanation = $"Failed human review in Jira ({ticketKey}, plan version {version}). Review comments:\n"
                          + string.Join('\n', comments.Select(c => $"- {c.Author}: {Py.Collapse(c.Body)}"));
        else
            explanation = $"Failed human review in Jira ({ticketKey}, plan version {version}) with no comments.";
        return new ReviewFeedback(requestId, outcome == "pass" ? "like" : "dislike", explanation, "human");
    }

    /// <summary>Send a review outcome to Coolhand as feedback on the call that wrote the plan. Never throws.</summary>
    public static async Task<bool> ReportReviewAsync(string? requestId, string outcome, string ticketKey, int version,
                                                     IReadOnlyList<Comment>? comments = null)
    {
        comments ??= [];
        var coolhand = Client();
        if (coolhand is null) return false;
        if (string.IsNullOrEmpty(requestId))
        {
            log.Warning("no Claude request ID for this plan version; review not reported", new { ticket = ticketKey, version });
            return false;
        }
        var feedback = ReviewFeedbackFor(requestId, outcome, ticketKey, version, comments);
        FeedbackSent? response;
        try
        {
            response = await coolhand.CreateFeedbackAsync(feedback);
        }
        catch (Exception err)   // the improvement layer must never break the review flow
        {
            log.Warning("couldn't send review feedback to Coolhand",
                        new { ticket = ticketKey, version, error = $"{err.GetType().Name}: {err.Message}" });
            return false;
        }
        // Coolhand fills llm_request_log_id when it matched the feedback to the traced call.
        log.Info("review reported to Coolhand", new
        {
            ticket = ticketKey, version, outcome, comments = comments.Count, sent = response is not null,
            matched_log = response?.MatchedLogId,
        });
        return response is not null;
    }
}

/// <summary>Coolhand's declared context for one call: the reporter, the agent's workload and the call type's template.</summary>
public sealed record CallLabel(string Reporter, string WorkloadKey, string WorkloadName, string WorkloadDescription,
                               string TemplateKey, string TemplateName);

/// <summary>Review feedback, in the order and with the names the Python runtime sends (shared/parity/cases.json).</summary>
public sealed record ReviewFeedback(string LlmProviderUniqueId, string Sentiment, string Explanation, string CreatorType)
{
    public JsonObject ToJson() => new()
    {
        ["llm_provider_unique_id"] = LlmProviderUniqueId,
        ["sentiment"] = Sentiment,
        ["explanation"] = Explanation,
        ["creator_type"] = CreatorType,
    };
}

/// <param name="MatchedLogId">The Coolhand log the feedback matched, when Coolhand matched it.</param>
public sealed record FeedbackSent(string? MatchedLogId);

/// <summary>The two things the agent asks of Coolhand. <see cref="CoolhandSdk"/> is the real one.</summary>
public interface ICoolhand
{
    Task<T> WithContextAsync<T>(CallLabel label, Func<Task<T>> call);

    /// <summary>Null when nothing was sent (the SDK logs why).</summary>
    Task<FeedbackSent?> CreateFeedbackAsync(ReviewFeedback feedback);
}

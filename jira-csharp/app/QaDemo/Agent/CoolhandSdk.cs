using Anthropic;
using Anthropic.Core;
using CoolhandLabs;
using CoolhandLabs.Anthropic;

namespace QaDemo.Agent;

/// <summary>
/// The demo's one use of coolhand-csharp (github.com/Coolhand-Labs/coolhand-csharp), behind
/// <see cref="ICoolhand"/> so tests can swap in a fake.
///
/// With COOLHAND_API_KEY set, the SDK's process-wide client (<see cref="Coolhand.Global"/>,
/// created from the environment) does three things: its Anthropic integration captures
/// every Claude call, <see cref="Coolhand.WithContextAsync{T}"/> labels each call with the
/// workload and template, and <see cref="Coolhand.CreateFeedbackAsync"/> sends the review
/// outcomes. Without the key there is no client and nothing is captured or sent.
/// </summary>
public sealed class CoolhandSdk(Coolhand coolhand) : ICoolhand
{
    public static ICoolhand? FromEnvironment() => Coolhand.Global is { } global ? new CoolhandSdk(global) : null;

    /// <summary>An Anthropic client whose calls Coolhand captures, or a plain one when Coolhand is off.</summary>
    public static AnthropicClient AnthropicClient(Func<ClientOptions, ClientOptions> configure) => CoolhandAnthropic.CreateClient(configure);

    public Task<T> WithContextAsync<T>(CallLabel label, Func<Task<T>> call)
    {
        var context = new DeclaredContext
        {
            Reporter = label.Reporter,
            Workload = new DeclaredWorkload(label.WorkloadKey, label.WorkloadName, label.WorkloadDescription),
            Template = new DeclaredTemplate(label.TemplateKey, label.TemplateName),
        };
        return Coolhand.WithContextAsync(context, call);
    }

    public async Task<FeedbackSent?> CreateFeedbackAsync(ReviewFeedback feedback)
    {
        var response = await coolhand.CreateFeedbackAsync(new LlmRequestLogFeedback
        {
            LlmProviderUniqueId = feedback.LlmProviderUniqueId,
            Sentiment = feedback.Sentiment == "like" ? Sentiment.Like : Sentiment.Dislike,
            Explanation = feedback.Explanation,
            CreatorType = CreatorType.Human,
        });
        return response is null ? null : new FeedbackSent(response.LlmRequestLogId);
    }
}

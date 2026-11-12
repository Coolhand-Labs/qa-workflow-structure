using System.Net;
using System.Text;
using System.Text.Json.Nodes;
using Anthropic;
using Anthropic.Core;
using QaDemo.Agent;
using QaDemo.Jira;

namespace QaDemo.Tests;

/// <summary>Tests that swap Improvement.Client share it, so they don't run in parallel.</summary>
[CollectionDefinition("coolhand", DisableParallelization = true)]
public sealed class CoolhandCollection;

sealed class FakeCoolhand : ICoolhand
{
    public readonly List<ReviewFeedback> Sent = [];
    public readonly List<CallLabel> Labels = [];
    public Exception? Fail;

    public async Task<T> WithContextAsync<T>(CallLabel label, Func<Task<T>> call)
    {
        Labels.Add(label);
        return await call();
    }

    public Task<FeedbackSent?> CreateFeedbackAsync(ReviewFeedback feedback)
    {
        if (Fail is not null) throw Fail;
        Sent.Add(feedback);
        return Task.FromResult<FeedbackSent?>(new FeedbackSent("abc123"));
    }
}

/// <summary>What the agent sends Coolhand, with a fake client (nothing leaves the test).</summary>
[Collection("coolhand")]
public sealed class ImprovementTests : IDisposable
{
    readonly FakeCoolhand _coolhand = new();

    public ImprovementTests() => Improvement.Client = () => _coolhand;
    public void Dispose() => Improvement.Client = CoolhandSdk.FromEnvironment;

    [Fact]
    public async Task OffWithoutAKey()
    {
        Improvement.Client = () => null;
        Assert.False(await Improvement.ReportReviewAsync("req_1", "pass", "QA-1", 1));
        Assert.Equal(7, await Improvement.CallContextAsync("generate", () => Task.FromResult(7)));
        Assert.Empty(_coolhand.Labels);
    }

    [Fact]
    public async Task PassIsALikeOnTheCallThatWroteThePlan()
    {
        Assert.True(await Improvement.ReportReviewAsync("req_1", "pass", "QA-1", 2));
        var feedback = Assert.Single(_coolhand.Sent);
        Assert.Equal("req_1", feedback.LlmProviderUniqueId);
        Assert.Equal("like", feedback.Sentiment);
        Assert.Contains("plan version 2", feedback.Explanation);
        Assert.Equal("human", feedback.CreatorType);
    }

    [Fact]
    public async Task FailCarriesTheReviewComments()
    {
        var now = DateTimeOffset.UtcNow;
        await Improvement.ReportReviewAsync("req_2", "fail", "QA-1", 1,
                                            [new Comment("reviewer", now, "Add an expired-consent\nscenario."), new Comment("dev", now, "Check TX too.")]);
        var feedback = Assert.Single(_coolhand.Sent);
        Assert.Equal("dislike", feedback.Sentiment);
        Assert.Contains("- reviewer: Add an expired-consent scenario.", feedback.Explanation);
        Assert.Contains("- dev: Check TX too.", feedback.Explanation);
    }

    [Fact]
    public async Task MissingRequestIdIsNotReported()
    {
        Assert.False(await Improvement.ReportReviewAsync(null, "pass", "QA-1", 1));
        Assert.Empty(_coolhand.Sent);
    }

    [Fact]
    public async Task CallsAreLabelledWithWorkloadAndCallType()
    {
        await Improvement.CallContextAsync("critic", () => Task.FromResult(0));
        var label = Assert.Single(_coolhand.Labels);
        Assert.Equal("qa-test-planning-demo", label.Reporter);
        Assert.Equal("qa-test-plan-agent", label.WorkloadKey);
        Assert.Equal(("qa-test-plan-agent/critic", "critic"), (label.TemplateKey, label.TemplateName));
    }

    [Fact]
    public async Task ErrorsNeverEscape()
    {
        _coolhand.Fail = new HttpRequestException("network down");
        Assert.False(await Improvement.ReportReviewAsync("req_1", "pass", "QA-1", 1));
    }
}

/// <summary>
/// ClaudeLlm through the real Anthropic SDK, against a fake HTTP server: the request we send
/// and how we read the streamed answer. Attribute mistakes show up here instead of in a paid run.
/// </summary>
[Collection("coolhand")]
public sealed class ClaudeLlmTests : IDisposable
{
    public ClaudeLlmTests() => Improvement.Client = () => null;
    public void Dispose() => Improvement.Client = CoolhandSdk.FromEnvironment;

    sealed class FakeAnthropic(string text, string stopReason) : HttpMessageHandler
    {
        public JsonObject? Body;
        public HttpRequestMessage? Sent;

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            Sent = request;
            Body = JsonNode.Parse(await request.Content!.ReadAsStringAsync(cancellationToken))!.AsObject();
            string Event(string type, JsonObject data) => $"event: {type}\ndata: {data.ToJsonString()}\n\n";
            var stream = new StringBuilder()
                .Append(Event("message_start", new JsonObject
                {
                    ["type"] = "message_start",
                    ["message"] = new JsonObject
                    {
                        ["id"] = "msg_1", ["type"] = "message", ["role"] = "assistant", ["model"] = "claude-sonnet-5-5",
                        ["content"] = new JsonArray(), ["stop_reason"] = null, ["stop_sequence"] = null,
                        ["usage"] = new JsonObject { ["input_tokens"] = 10, ["output_tokens"] = 1 },
                    },
                }))
                .Append(Event("content_block_start", new JsonObject
                {
                    ["type"] = "content_block_start", ["index"] = 0,
                    ["content_block"] = new JsonObject { ["type"] = "thinking", ["thinking"] = "", ["signature"] = "" },
                }))
                .Append(Event("content_block_stop", new JsonObject { ["type"] = "content_block_stop", ["index"] = 0 }))
                .Append(Event("content_block_start", new JsonObject
                {
                    ["type"] = "content_block_start", ["index"] = 1, ["content_block"] = new JsonObject { ["type"] = "text", ["text"] = "" },
                }))
                .Append(Event("content_block_delta", new JsonObject
                {
                    ["type"] = "content_block_delta", ["index"] = 1, ["delta"] = new JsonObject { ["type"] = "text_delta", ["text"] = text },
                }))
                .Append(Event("content_block_stop", new JsonObject { ["type"] = "content_block_stop", ["index"] = 1 }))
                .Append(Event("message_delta", new JsonObject
                {
                    ["type"] = "message_delta", ["delta"] = new JsonObject { ["stop_reason"] = stopReason, ["stop_sequence"] = null },
                    ["usage"] = new JsonObject { ["output_tokens"] = 5 },
                }))
                .Append(Event("message_stop", new JsonObject { ["type"] = "message_stop" }));
            var response = new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent(stream.ToString(), Encoding.UTF8, "text/event-stream") };
            response.Headers.Add("request-id", "req_test");
            return response;
        }
    }

    static (ClaudeLlm, FakeAnthropic) Claude(string text = """{"ok": true}""", string stopReason = "end_turn")
    {
        var fake = new FakeAnthropic(text, stopReason);
        var client = new AnthropicClient(new ClientOptions { ApiKey = "test-key", HttpClient = new HttpClient(fake), MaxRetries = 0 });
        return (new ClaudeLlm("claude-sonnet-5-5", "high", client), fake);
    }

    static readonly Request Request = new("generate", "instructions", "reference material", "the story", new JsonObject { ["type"] = "object" });

    [Fact]
    public async Task ReturnsParsedJsonAndSendsCachedReference()
    {
        var (model, fake) = Claude();
        var answer = await model.CompleteAsync(Request);
        // The request ID links the call to its Coolhand trace, for review feedback.
        Assert.True(JsonNode.DeepEquals(new JsonObject { ["ok"] = true }, answer.Json));
        Assert.Equal("req_test", answer.RequestId);
        var body = fake.Body!;
        Assert.Equal("claude-sonnet-5-5", (string?)body["model"]);
        Assert.True((bool?)body["stream"]);
        Assert.Equal("default", (string?)body["fallbacks"]);
        Assert.True(JsonNode.DeepEquals(new JsonObject { ["type"] = "adaptive" }, body["thinking"]));
        Assert.Equal("high", (string?)body["output_config"]!["effort"]);
        // The fixed metadata label, then the cached reference: the prefix is the same for every call.
        Assert.True(JsonNode.DeepEquals(new JsonObject { ["type"] = "text", ["text"] = Llm.MetadataBlock }, body["system"]![0]));
        Assert.True(JsonNode.DeepEquals(new JsonObject
        {
            ["type"] = "text", ["text"] = "reference material", ["cache_control"] = new JsonObject { ["type"] = "ephemeral" },
        }, body["system"]![1]));
        Assert.Equal("the story", (string?)body["messages"]![0]!["content"]);
        Assert.Contains("server-side-fallback-2026-07-01", string.Join(",", fake.Sent!.Headers.GetValues("anthropic-beta")));
    }

    [Fact]
    public void EveryCallIsLabelledForCoolhandBothWays()
    {
        Assert.Contains("<company>DemoCare</company>", Llm.MetadataBlock);
        Assert.Contains("<category>QA</category>", Llm.MetadataBlock);
        Assert.Contains("<agent>QA test plan agent</agent>", Llm.MetadataBlock);
        var schema = Llm.WithMetadata(new JsonObject
        {
            ["type"] = "object", ["properties"] = new JsonObject { ["findings"] = new JsonObject { ["type"] = "array" } },
            ["required"] = new JsonArray("findings"),
        });
        Assert.Equal(["request_metadata", "findings"], schema["properties"]!.AsObject().Select(p => p.Key));
        Assert.Equal(["request_metadata", "findings"], schema["required"]!.AsArray().Select(r => (string)r!));
        var label = schema["properties"]!["request_metadata"]!["properties"]!.AsObject();
        Assert.Equal(new Dictionary<string, string> { ["company"] = "DemoCare", ["category"] = "QA", ["agent"] = "QA test plan agent" },
                     label.ToDictionary(p => p.Key, p => (string)p.Value!["enum"]![0]!));
    }

    [Fact]
    public async Task TheLabelIsRemovedFromTheAnswer()
    {
        var (model, fake) = Claude("""{"request_metadata": {"company": "DemoCare"}, "findings": []}""");
        var answer = await model.CompleteAsync(Request);
        Assert.True(JsonNode.DeepEquals(new JsonObject { ["findings"] = new JsonArray() }, answer.Json));
        Assert.True(fake.Body!["output_config"]!["format"]!["schema"]!["properties"]!.AsObject().ContainsKey("request_metadata"));
    }

    [Theory]
    [InlineData("refusal")]
    [InlineData("max_tokens")]
    public async Task UnusableAnswersRaise(string stopReason)
    {
        var (model, _) = Claude(stopReason: stopReason);
        await Assert.ThrowsAsync<LlmError>(() => model.CompleteAsync(Request));
    }

    [Fact]
    public async Task EachCallRunsInsideItsCoolhandLabel()
    {
        var coolhand = new FakeCoolhand();
        Improvement.Client = () => coolhand;
        var (model, _) = Claude();
        await model.CompleteAsync(Request with { Purpose = "fix" });
        Assert.Equal("qa-test-plan-agent/fix", Assert.Single(coolhand.Labels).TemplateKey);
    }
}

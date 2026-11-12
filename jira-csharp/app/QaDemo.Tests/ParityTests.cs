using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using QaDemo.Agent;
using QaDemo.Jira;
using QaDemo.Listener;

namespace QaDemo.Tests;

/// <summary>
/// The C# agent matches shared/parity/cases.json, the contract every demo's agent shares.
///
/// The cases are built from the Jira demo's Python agent by jira-python/tests/parity/build_cases.py
/// (<c>make parity-cases</c> there), which also checks the Python code against them;
/// azuredevops-java's ParityTest checks the Java agent. Together they make every demo send
/// Claude and Coolhand the same thing and write the same plans. This demo talks to Jira too,
/// so unlike the Java one it checks every case exactly: webhook bodies, Jira times, the JQL
/// query and the announcements in Jira markup.
/// </summary>
[Collection("coolhand")]
public sealed class ParityTests : IDisposable
{
    static readonly JsonObject Cases = JsonNode.Parse(Shared.Read(Path.Combine(Shared.SharedDir, "parity", "cases.json")))!.AsObject();

    public void Dispose() => Improvement.Client = CoolhandSdk.FromEnvironment;

    // -- What reaches Claude -----------------------------------------------------

    [Fact]
    public void ReferenceMaterialIsTheSame()
    {
        var reference = Generate.ReferenceMaterial();
        Assert.Equal((string)Cases["reference_material"]!["sha256"]!, Sha256(reference));
        Assert.Equal((int)Cases["reference_material"]!["length"]!, Py.Len(reference));
    }

    [Fact]
    public void MetadataLabelAndSchemas()
    {
        Assert.Equal((string)Cases["metadata_block"]!, Llm.MetadataBlock);
        AssertJson(Cases["schemas"]!["sections"], Llm.WithMetadata(Generate.SectionsSchema));
        AssertJson(Cases["schemas"]!["revision"], Llm.WithMetadata(Generate.RevisionSchema));
        AssertJson(Cases["schemas"]!["critic"], Llm.WithMetadata(Generate.CriticSchema));
    }

    [Fact]
    public void SharedAgentSettingsAgreeWithEachOther()
    {
        Assert.Equal((string)Llm.Metadata["agent"]!, (string)Improvement.Workload["name"]!);
        var criticItem = Generate.CriticSchema["properties"]!["findings"]!["items"]!["properties"]!;
        Assert.Equal(Generate.CriticSeverity.Select(e => e.Key), Strings(criticItem["check"]!["enum"]));
        Assert.Equal(Plan.GenerationOrder, Strings(criticItem["section"]!["enum"]));
        Assert.Equal(Plan.GenerationOrder, Generate.SectionsSchema["properties"]!.AsObject().Select(p => p.Key).Take(5));
        Assert.Equal([.. Strings(Generate.SectionsSchema["required"]), "responses"], Strings(Generate.RevisionSchema["required"]));
    }

    /// <summary>The stub model, recording every request as the real model would receive it.</summary>
    sealed class Recorder : ILlm
    {
        public readonly JsonArray Requests = [];

        public async Task<Answer> CompleteAsync(Request request)
        {
            Requests.Add(new JsonObject
            {
                ["purpose"] = request.Purpose, ["system"] = request.System, ["reference_sha256"] = Sha256(request.Reference),
                ["task"] = request.Task, ["schema"] = Llm.WithMetadata(request.Schema),
            });
            return new Answer(await StubLlm.AnswerAsync(request), $"req_stub_{Requests.Count}");
        }
    }

    [Fact]
    public async Task StubRunsSendTheSameRequestsAndGetTheSameResults()
    {
        foreach (var c in Cases["runs"]!.AsArray())
        {
            var ticket = TicketFrom(c!["ticket"]!);
            var model = new Recorder();
            var step = (int)c["clock_step"]!;
            var tick = 0;
            var result = await Generate.GeneratePlanAsync(ticket, model, (int)c["max_iterations"]!, (double)c["time_budget_s"]!,
                                                          () => tick++ * step, RevisionFrom(c["revision"]));
            var expected = c["requests"]!.AsArray();
            Assert.Equal(expected.Count, model.Requests.Count);
            for (int i = 0; i < expected.Count; i++) AssertJson(expected[i], model.Requests[i], $"{ticket.Key}: request {i}");
            AssertJson(c["result"], ResultJson(result), $"{ticket.Key}: result");
        }
    }

    // -- What reaches Jira --------------------------------------------------------

    [Fact]
    public void AcceptanceCriteriaAndStructuralChecks()
    {
        foreach (var c in Cases["plan"]!["acceptance_criteria"]!.AsArray())
            Assert.Equal(Strings(c!["criteria"]), Plan.AcceptanceCriteria((string)c["description"]!));
        foreach (var c in Cases["plan"]!["structural"]!.AsArray())
            AssertJson(c!["findings"], Json(Plan.StructuralFindings(StringMap(c["sections"]), Strings(c["criteria"]))), (string)c["name"]!);
        foreach (var c in Cases["plan"]!["actor_names"]!.AsArray())
            Assert.Equal(Strings(c!["names"]), Plan.ActorNames((string)c["section"]!));
    }

    [Fact]
    public void AssembleAndParsePlans()
    {
        foreach (var c in Cases["plan"]!["assemble"]!.AsArray())
        {
            var markdown = Plan.Assemble((string)c!["ticket_key"]!, (string)c["summary"]!, (int)c["version"]!, (string)c["generated_at"]!,
                                         StringMap(c["sections"]), Findings(c["blockers"]), Findings(c["minors"]), Strings(c["policy_conflicts"]));
            Assert.Equal((string)c["markdown"]!, markdown);
            Assert.Equal(StringMap(c["parsed"]), Plan.ParsePlan(markdown));
        }
        var missing = Cases["plan"]!["parse_plan_missing"]!;
        var err = Assert.Throws<ArgumentException>(() => Plan.ParsePlan((string)missing["markdown"]!));
        Assert.Equal((string)missing["error"]!, err.Message);
    }

    [Fact]
    public void Messages()
    {
        Assert.Equal((string)Cases["messages"]!["missing_criteria"]!, Run.MissingCriteriaComment);
        Assert.Equal((string)Cases["messages"]!["no_feedback_v2"]!, Run.NoFeedbackComment(2));
    }

    [Fact]
    public void AnnouncementsAreTheSameJiraComments()
    {
        foreach (var c in Cases["announcements"]!.AsArray())
        {
            var r = c!["result"]!;
            var result = new Generate.Result(StringMap(r["sections"]), Findings(r["blockers"]), [], (int)r["iterations"]!,
                                             (bool)r["missing_criteria"]!, Responses(r["responses"]), (string?)r["request_id"],
                                             Strings(r["policy_conflicts"]));
            var revision = c["revision"] is null ? null
                : new Generate.Revision(new Dictionary<string, string>(), (int)c["revision"]!["version"]!, Comments(c["revision"]!["comments"]));
            Assert.Equal((string)c["text"]!, Run.Announcement((int)c["version"]!, (string)c["filename"]!, result, revision));
        }
    }

    [Fact]
    public void ReviewRounds()
    {
        foreach (var c in Cases["review_rounds"]!.AsArray())
        {
            var history = c!["history"]!.AsArray()
                .Select(h => new StatusChange(Time(h!["at"]), (string?)h["from"], (string?)h["to"])).ToList();
            var rounds = Feedback.ReviewRounds(history, Comments(c["comments"]), (string)c["agent"]!);
            var where = (string)c["name"]!;
            if (c["current"] is null) Assert.Null(rounds.Current);
            else Assert.Equal(Round(c["current"]!), rounds.Current);
            Assert.Equal(c["earlier"]!.AsArray().Select(r => Round(r!)).ToList(), rounds.Earlier);
            _ = where;
        }
    }

    [Fact]
    public void WebhookParsingAndSignatures()
    {
        foreach (var c in Cases["webhooks"]!["events"]!.AsArray())
        {
            var e = Webhook.Parse(Encoding.UTF8.GetBytes((string)c!["body"]!));
            var actual = new JsonObject
            {
                ["event"] = e.EventName, ["ticket_id"] = e.TicketId, ["ticket_key"] = e.TicketKey, ["status"] = e.Status,
                ["status_change"] = e.StatusChange is { } change ? new JsonArray(change.From, change.To) : null,
                ["assignee_changed"] = e.AssigneeChanged, ["actor"] = e.Actor,
            };
            AssertJson(c["event"], actual, (string)c["body"]!);
        }
        var signature = Cases["webhooks"]!["signature"]!;
        var secret = Encoding.UTF8.GetBytes((string)signature["secret"]!);
        var body = Encoding.UTF8.GetBytes((string)signature["body"]!);
        foreach (var h in signature["headers"]!.AsArray())
            Assert.Equal((bool)h!["valid"]!, Webhook.SignatureValid(secret, body, (string?)h["header"]));
    }

    [Fact]
    public void JiraTimes()
    {
        foreach (var c in Cases["jira_time"]!.AsArray())
        {
            var parsed = JiraTime.Parse((string)c!["text"]!);
            var iso = DateTimeOffset.Parse((string)c["iso"]!, CultureInfo.InvariantCulture);
            Assert.Equal(iso, parsed);
            Assert.Equal(iso.Offset, parsed.Offset);
            Assert.Equal((string)c["formatted"]!, JiraTime.Format(parsed));
        }
    }

    [Fact]
    public void PollerQueryAndAlerts()
    {
        var p = Cases["poller"]!;
        Assert.Equal((string)p["jql"]!, Poller.Jql);
        var alerts = new[]
        {
            Poller.AlertMessage(["QA-1 (Generating): its claim expired: the run crashed or hung. Started a new run."],
                                ["QA-2 (Revising): 4 failed attempts in this status. No more runs will start; it needs manual attention."]),
            Poller.AlertMessage(["QA-3 (Ready for Test Planning): no run had started after 16 min: a missed webhook? Started a new run."], []),
        };
        for (int i = 0; i < alerts.Length; i++)
        {
            var expected = p["alerts"]![i]!;
            Assert.Equal("techops@example.com", (string)expected["to"]!);
            Assert.Equal((string)expected["subject"]!, alerts[i].Subject);
            Assert.Equal((string)expected["body"]!, alerts[i].Body);
        }
        foreach (var a in p["ages"]!.AsArray())
            Assert.Equal((string)a!["text"]!, Poller.Age(DateTimeOffset.UtcNow.AddSeconds(-(int)a["seconds"]!)));
    }

    // -- What reaches Coolhand ----------------------------------------------------

    [Fact]
    public async Task ReviewFeedbackForCoolhand()
    {
        foreach (var c in Cases["feedback"]!.AsArray())
        {
            var coolhand = new FakeCoolhand();
            Improvement.Client = () => coolhand;
            var returned = await Improvement.ReportReviewAsync((string?)c!["request_id"], (string)c["outcome"]!, (string)c["ticket_key"]!,
                                                               (int)c["version"]!, Comments(c["comments"]));
            Assert.Equal((bool)c["returned"]!, returned);
            AssertJson(c["feedback"], coolhand.Sent.Count == 0 ? null : Assert.Single(coolhand.Sent).ToJson());
        }
    }

    // -- Helpers ------------------------------------------------------------------

    static void AssertJson(JsonNode? expected, JsonNode? actual, string? where = null)
    {
        if (!JsonNode.DeepEquals(expected, actual))
            Assert.Fail($"{where}\nexpected: {expected?.ToJsonString()}\n  actual: {actual?.ToJsonString()}");
    }

    static string Sha256(string text) => Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(text)));

    static DateTimeOffset Time(JsonNode? iso) => DateTimeOffset.Parse((string)iso!, CultureInfo.InvariantCulture);

    static List<string> Strings(JsonNode? array) => array!.AsArray().Select(s => (string)s!).ToList();

    static Dictionary<string, string> StringMap(JsonNode? node) => node!.AsObject().ToDictionary(e => e.Key, e => (string)e.Value!);

    static List<Plan.Finding> Findings(JsonNode? array) => array!.AsArray()
        .Select(f => new Plan.Finding((string)f!["check"]!, (string)f["severity"]!, (string)f["section"]!, (string)f["finding"]!)).ToList();

    static List<Comment> Comments(JsonNode? array) => array!.AsArray()
        .Select(c => new Comment((string)c!["author"]!, Time(c["created"]), (string)c["body"]!)).ToList();

    static List<Generate.Response> Responses(JsonNode? array) => array!.AsArray()
        .Select(r => new Generate.Response((string)r!["comment"]!, (string)r["response"]!)).ToList();

    static Feedback.Round Round(JsonNode r) => new(Comments(r["comments"]), Comments(r["responses"]));

    static Ticket TicketFrom(JsonNode t) => new((string)t["id"]!, (string)t["key"]!, (string)t["summary"]!, (string)t["description"]!,
                                                (string)t["status"]!, Strings(t["labels"]), (string?)t["assignee"]);

    static Generate.Revision? RevisionFrom(JsonNode? v) => v is null ? null
        : new Generate.Revision(StringMap(v["sections"]), (int)v["version"]!, Comments(v["comments"]),
                                v["earlier_rounds"]!.AsArray().Select(r => Round(r!)).ToList());

    static JsonNode? Json<T>(T value) => JsonSerializer.SerializeToNode(value);

    static JsonObject ResultJson(Generate.Result r) => new()
    {
        ["sections"] = Json(r.Sections), ["blockers"] = Json(r.Blockers), ["minors"] = Json(r.Minors), ["iterations"] = r.Iterations,
        ["missing_criteria"] = r.MissingCriteria, ["responses"] = Json(r.Responses), ["request_id"] = r.RequestId,
        ["policy_conflicts"] = Json(r.PolicyConflicts),
    };
}

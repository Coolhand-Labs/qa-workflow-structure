using System.Text.Json.Nodes;
using QaDemo.Agent;
using QaDemo.Jira;
using static QaDemo.Tests.Fixtures;

namespace QaDemo.Tests;

public class GenerateTests
{
    static readonly Ticket TicketUnderTest = new("1", "QA-9", "Cancel a visit", Story, "Generating");

    static JsonObject PlanAnswer(params (string Key, string Value)[] changes) => Good().With(("reviewer_notes", "None")).With(changes).ToJson();

    static JsonObject Findings(params (string Check, string Section, string Finding)[] findings)
    {
        var array = new JsonArray();
        foreach (var (check, section, finding) in findings)
            array.Add(new JsonObject { ["check"] = check, ["section"] = section, ["finding"] = finding });
        return new JsonObject { ["findings"] = array };
    }

    static JsonObject Blocker(string section = "actors") => Findings(("CR-3", section, "Not a DemoCare role."));
    static JsonObject Clean() => Findings();

    static JsonObject WithConflicts(JsonObject answer, params string[] conflicts)
    {
        answer["policy_conflicts"] = new JsonArray(conflicts.Select(c => (JsonNode?)c).ToArray());
        return answer;
    }

    static List<string> Purposes(ScriptedModel model) => model.Requests.Select(r => r.Purpose).ToList();

    [Fact]
    public async Task CleanPlanInOneIteration()
    {
        var model = new ScriptedModel().Add("generate", PlanAnswer()).Add("critic", Clean());
        var result = await Generate.GeneratePlanAsync(TicketUnderTest, model);
        Assert.Equal(1, result.Iterations);
        Assert.Empty(result.Blockers);
        Assert.False(result.MissingCriteria);
    }

    [Fact]
    public async Task MinorFindingsNeverTriggerAFixRound()
    {
        var model = new ScriptedModel().Add("generate", PlanAnswer()).Add("critic", Findings(("CR-5", "scenarios", "vague")));
        var result = await Generate.GeneratePlanAsync(TicketUnderTest, model);
        Assert.Equal(1, result.Iterations);
        Assert.Single(result.Minors);
        Assert.Equal(["generate", "critic"], Purposes(model));
    }

    [Fact]
    public async Task FixRoundChangesOnlyFlaggedSections()
    {
        var model = new ScriptedModel().Add("generate", PlanAnswer())
            .Add("fix", PlanAnswer(("scope", "CHANGED BY MODEL BUT NOT FLAGGED")))
            .Add("critic", Blocker("actors")).Add("critic", Clean());
        var result = await Generate.GeneratePlanAsync(TicketUnderTest, model);
        Assert.Equal(2, result.Iterations);
        Assert.Empty(result.Blockers);
        Assert.Equal(Good()["scope"], result.Sections["scope"]);
    }

    [Fact]
    public async Task IterationCapPostsWithBlockers()
    {
        var model = new ScriptedModel().Add("generate", PlanAnswer()).Add("fix", PlanAnswer()).Add("fix", PlanAnswer())
            .Add("critic", Blocker()).Add("critic", Blocker()).Add("critic", Blocker());
        var result = await Generate.GeneratePlanAsync(TicketUnderTest, model, maxIterations: 3);
        Assert.Equal(3, result.Iterations);
        Assert.Equal(["CR-3"], result.Blockers.Select(b => b.Check));
        Assert.Equal(2, Purposes(model).Count(p => p == "fix"));
    }

    [Fact]
    public async Task TimeBudgetStopsBeforeAnotherRound()
    {
        var ticks = new Queue<double>([0, 700, 700, 700]);
        var model = new ScriptedModel().Add("generate", PlanAnswer()).Add("critic", Blocker());
        var result = await Generate.GeneratePlanAsync(TicketUnderTest, model, timeBudgetSeconds: 600, clock: ticks.Dequeue);
        Assert.Equal(1, result.Iterations);
        Assert.NotEmpty(result.Blockers);
        Assert.DoesNotContain("fix", Purposes(model));
    }

    [Fact]
    public async Task StructuralFailureSkipsCriticAndFixes()
    {
        var model = new ScriptedModel().Add("generate", PlanAnswer(("scenarios", Good()["scenarios"].Replace("AC2", "slot"))))
            .Add("fix", PlanAnswer()).Add("critic", Clean());
        var result = await Generate.GeneratePlanAsync(TicketUnderTest, model);
        Assert.Equal(["generate", "fix", "critic"], Purposes(model));
        Assert.Empty(result.Blockers);
    }

    [Fact]
    public async Task MissingCriteriaFlaggedAndNotInvented()
    {
        var ticket = new Ticket("2", "QA-10", "Travel", "As a patient I travel.", "Generating");
        var model = new ScriptedModel()
            .Add("generate", PlanAnswer(("scenarios", Good()["scenarios"].Replace("AC1", "story").Replace("AC2", "story"))))
            .Add("critic", Clean());
        var result = await Generate.GeneratePlanAsync(ticket, model);
        Assert.True(result.MissingCriteria);
        Assert.Contains("no acceptance criteria", model.Requests[0].Task);
    }

    [Fact]
    public void ReferenceMaterialIsStableAndComplete()
    {
        var first = Generate.ReferenceMaterial();
        Assert.Equal(first, Generate.ReferenceMaterial());
        foreach (var name in new[] { "test-plan.md", "test-actors.md", "telemedicine-rules.md", "critic-checklist.md",
                                     "system-knowledge.md", "lessons.md", "example-reschedule-visit.md" })
            Assert.Contains(name, first);
    }

    static Generate.Revision Revision(params string[] comments) =>
        new(Good(), 1, (comments.Length > 0 ? comments : ["Add an expired-consent scenario."])
            .Select(body => new Comment("reviewer", DateTimeOffset.UtcNow, body)).ToList());

    static JsonObject Revised()
    {
        var answer = PlanAnswer();
        answer["responses"] = new JsonArray(new JsonObject { ["comment"] = "R1", ["response"] = "Added S3." });
        return answer;
    }

    [Fact]
    public async Task ReviseModeSendsPlanAndCommentsAndKeepsResponses()
    {
        var model = new ScriptedModel().Add("revise", Revised()).Add("critic", Clean());
        var result = await Generate.GeneratePlanAsync(TicketUnderTest, model, revision: Revision());
        var request = model.Requests[0];
        Assert.Equal("revise", request.Purpose);
        Assert.True(request.Schema["properties"]!.AsObject().ContainsKey("responses"));
        Assert.Contains("<comment id=\"R1\" author=\"reviewer\">", request.Task);
        Assert.Contains("plan version 1", request.Task);
        Assert.Contains(Good()["actors"], request.Task);
        Assert.Equal([new Generate.Response("R1", "Added S3.")], result.Responses);
        Assert.False(result.Sections.ContainsKey("responses"));
    }

    [Fact]
    public async Task ReviseModeRunsTheSameSelfCheck()
    {
        var model = new ScriptedModel().Add("revise", Revised()).Add("fix", PlanAnswer()).Add("critic", Blocker()).Add("critic", Clean());
        var result = await Generate.GeneratePlanAsync(TicketUnderTest, model, revision: Revision());
        Assert.Equal(["revise", "critic", "fix", "critic"], Purposes(model));
        Assert.Empty(result.Blockers);
    }

    [Fact]
    public async Task CriticAndFixRoundsSeeTheReviewComments()
    {
        // A reviewer asking for an Aetna patient adds a requirement the story doesn't have.
        var model = new ScriptedModel().Add("revise", Revised()).Add("fix", PlanAnswer()).Add("critic", Blocker()).Add("critic", Clean());
        await Generate.GeneratePlanAsync(TicketUnderTest, model, revision: Revision("One patient needs Aetna insurance."));
        foreach (var request in model.Requests.Skip(1))
            Assert.Contains("One patient needs Aetna insurance.", request.Task);
    }

    static JsonObject Flag(string finding = "S1 expects a narcotic prescription to succeed (RX-4).") =>
        Findings(("CR-6", "scenarios", finding));

    [Fact]
    public async Task PolicyConflictsFromWriterAndCriticReachTheResultWithoutAFixRound()
    {
        var model = new ScriptedModel().Add("generate", WithConflicts(PlanAnswer(), "The story asks for a narcotic prescription (RX-4)."))
            .Add("critic", Flag());
        var result = await Generate.GeneratePlanAsync(TicketUnderTest, model);
        Assert.Equal(["generate", "critic"], Purposes(model));
        Assert.Empty(result.Blockers);
        Assert.Equal(2, result.PolicyConflicts.Count);
        Assert.All(result.PolicyConflicts, c => Assert.Contains("RX-4", c));
        Assert.False(result.Sections.ContainsKey("policy_conflicts"));
    }

    [Fact]
    public async Task PolicyConflictsFollowTheFinalPlan()
    {
        // The fix round's writer says the conflict is gone and the last critic agrees.
        var critic = Flag("S1 books an unlicensed provider (LIC-1).");
        critic["findings"]!.AsArray().Add(Blocker()["findings"]![0]!.DeepClone());
        var model = new ScriptedModel().Add("generate", WithConflicts(PlanAnswer(), "S1 books an unlicensed provider (LIC-1)."))
            .Add("fix", WithConflicts(PlanAnswer())).Add("critic", critic).Add("critic", Clean());
        var result = await Generate.GeneratePlanAsync(TicketUnderTest, model);
        Assert.Equal(2, result.Iterations);
        Assert.Empty(result.PolicyConflicts);
    }

    [Fact]
    public void AnnouncementLeadsWithThePolicyWarning()
    {
        var result = new Generate.Result(Good(), ["S1 expects a narcotic prescription to succeed (RX-4)."]);
        var text = Run.Announcement(1, "test-plan-QA-2-v1.md", result, null);
        Assert.StartsWith("*WARNING: this plan may be invalid.*", text);
        Assert.Contains("RX-4", text);
        Assert.DoesNotContain("WARNING", Run.Announcement(1, "test-plan-QA-2-v1.md", new Generate.Result(Good()), null));
    }

    [Fact]
    public async Task GenerateModeChecksAgainstTheStoryOnly()
    {
        var model = new ScriptedModel().Add("generate", PlanAnswer()).Add("critic", Clean());
        await Generate.GeneratePlanAsync(TicketUnderTest, model);
        Assert.DoesNotContain("Review comments", model.Requests[1].Task);
    }

    [Fact]
    public async Task RequestIdIsTheLastCallThatChangedTheSections()
    {
        var model = new ScriptedModel().Add("generate", PlanAnswer(), "req_gen").Add("fix", PlanAnswer(), "req_fix")
            .Add("critic", Blocker(), "req_c1").Add("critic", Clean(), "req_c2");
        var result = await Generate.GeneratePlanAsync(TicketUnderTest, model);
        Assert.Equal("req_fix", result.RequestId);
    }

    [Fact]
    public async Task RequestIdWithoutFixRoundsIsTheDraft()
    {
        var model = new ScriptedModel().Add("generate", PlanAnswer(), "req_gen").Add("critic", Clean(), "req_c1");
        Assert.Equal("req_gen", (await Generate.GeneratePlanAsync(TicketUnderTest, model)).RequestId);
    }
}

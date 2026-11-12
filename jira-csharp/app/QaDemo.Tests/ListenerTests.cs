using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;
using QaDemo.Agent;
using QaDemo.Jira;
using QaDemo.Listener;
using static QaDemo.Tests.Fixtures;

namespace QaDemo.Tests;

public class WebhookTests
{
    static readonly byte[] Secret = "test-secret"u8.ToArray();

    static string Sign(byte[] body, byte[]? secret = null) => "sha256=" + Convert.ToHexStringLower(HMACSHA256.HashData(secret ?? Secret, body));

    static byte[] Body(JsonObject json) => Encoding.UTF8.GetBytes(json.ToJsonString());

    [Fact]
    public void ValidSignatureAccepted()
    {
        var body = """{"webhookEvent": "jira:issue_updated"}"""u8.ToArray();
        Assert.True(Webhook.SignatureValid(Secret, body, Sign(body)));
    }

    [Fact]
    public void MissingSignatureRejected()
    {
        Assert.False(Webhook.SignatureValid(Secret, "{}"u8.ToArray(), null));
        Assert.False(Webhook.SignatureValid(Secret, "{}"u8.ToArray(), ""));
    }

    [Fact]
    public void WrongSecretRejected() =>
        Assert.False(Webhook.SignatureValid(Secret, "{}"u8.ToArray(), Sign("{}"u8.ToArray(), "other"u8.ToArray())));

    [Fact]
    public void TamperedBodyRejected() =>
        Assert.False(Webhook.SignatureValid(Secret, """{"status": "Generating"}"""u8.ToArray(), Sign("""{"status": "Backlog"}"""u8.ToArray())));

    [Fact]
    public void ParseStatusChange()
    {
        var e = Webhook.Parse(Body(new JsonObject
        {
            ["webhookEvent"] = "jira:issue_updated",
            ["issue"] = new JsonObject { ["id"] = "10001", ["key"] = "QA-7", ["fields"] = new JsonObject { ["status"] = new JsonObject { ["name"] = "Ready for Test Planning" } } },
            ["changelog"] = new JsonObject
            {
                ["items"] = new JsonArray(
                    new JsonObject { ["field"] = "labels", ["fromString"] = "", ["toString"] = "x" },
                    new JsonObject { ["field"] = "status", ["fromString"] = "Backlog", ["toString"] = "Ready for Test Planning" }),
            },
        }));
        Assert.Equal("10001", e.TicketId);
        Assert.Equal("QA-7", e.TicketKey);
        Assert.Equal("Ready for Test Planning", e.Status);
        Assert.Equal(("Backlog", "Ready for Test Planning"), e.StatusChange);
    }

    [Fact]
    public void ParseEventWithoutStatusChange()
    {
        var e = Webhook.Parse("""{"webhookEvent": "jira:issue_created", "issue": {"id": "1", "key": "QA-1", "fields": {"status": {"name": "Backlog"}}}}"""u8.ToArray());
        Assert.Null(e.StatusChange);
        Assert.Equal("Backlog", e.Status);
    }

    [Fact]
    public void ParseAssigneeChange()
    {
        var e = Webhook.Parse("""
            {"webhookEvent": "jira:issue_updated", "issue": {"id": "1", "key": "QA-1", "fields": {"status": {"name": "Revising"}}},
             "user": {"name": "reviewer"},
             "changelog": {"items": [{"field": "assignee", "fromString": "Demo Reviewer", "toString": null}]}}
            """u8.ToArray());
        Assert.True(e.AssigneeChanged);
        Assert.Null(e.StatusChange);
        Assert.Equal("reviewer", e.Actor);
    }
}

public class FeedbackTests
{
    static IReadOnlyList<StatusChange> History(params (int Minutes, string From, string To)[] changes) =>
        [new StatusChange(T0, null, "Backlog"), .. changes.Select(c => new StatusChange(At(c.Minutes), c.From, c.To))];

    static readonly IReadOnlyList<StatusChange> FirstFail = History((1, "Backlog", "Ready for Test Planning"),
        (1, "Ready for Test Planning", "Generating"), (3, "Generating", "In Review"), (10, "In Review", "Revising"));

    static Comment C(int minutes, string body, string author = "reviewer", int seconds = 0) => new(author, At(minutes, seconds), body);

    [Fact]
    public void CountsHumanCommentsInTheReviewWindowOnly()
    {
        var comments = new[] { C(0, "before planning started"), C(3, "Test plan version 1 is attached.", AgentName),
                               C(5, "Add an expired-consent scenario."), C(6, "Developer view: also check TX.", "dev"),
                               C(10, "From the Fail Review screen.", seconds: 1) };
        var rounds = Feedback.ReviewRounds(FirstFail, comments, AgentName);
        Assert.Equal(["Add an expired-consent scenario.", "Developer view: also check TX.", "From the Fail Review screen."],
                     rounds.Current!.Comments.Select(c => c.Body));
        Assert.Empty(rounds.Earlier);
    }

    [Fact]
    public void NoCommentsMeansNoFeedback()
    {
        var rounds = Feedback.ReviewRounds(FirstFail, [C(3, "Test plan version 1 is attached.", AgentName)], AgentName);
        Assert.NotNull(rounds.Current);
        Assert.Empty(rounds.Current.Comments);
    }

    [Fact]
    public void MovedToRevisingByHandHasNoCurrentRound()
    {
        var rounds = Feedback.ReviewRounds(History((1, "Backlog", "Revising")), [C(0, "hello")], AgentName);
        Assert.Null(rounds.Current);
        Assert.Empty(rounds.Earlier);
    }

    [Fact]
    public void SecondRoundKeepsTheFirstAsHistory()
    {
        var second = History((1, "Backlog", "Ready for Test Planning"), (1, "Ready for Test Planning", "Generating"),
                             (3, "Generating", "In Review"), (10, "In Review", "Revising"), (12, "Revising", "In Review"), (20, "In Review", "Revising"));
        var comments = new[] { C(5, "Round one: add consent."), C(11, "Version 2 revises version 1.", AgentName), C(15, "Round two: remove the nurse actor.") };
        var rounds = Feedback.ReviewRounds(second, comments, AgentName);
        Assert.Equal(["Round two: remove the nurse actor."], rounds.Current!.Comments.Select(c => c.Body));
        Assert.Equal(["Round one: add consent."], rounds.Earlier[0].Comments.Select(c => c.Body));
        Assert.Equal(["Version 2 revises version 1."], rounds.Earlier[0].Responses.Select(c => c.Body));
    }
}

/// <summary>The agent assigns itself only to unassigned tickets, and hands them back unassigned.</summary>
public class AssignmentTests
{
    static FakeJira Jira(string? assignee = null)
    {
        var jira = new FakeJira();
        jira.Add("QA-1", "Generating", TimeSpan.Zero, assignee);
        return jira;
    }

    static Ticket TicketFor(string? assignee) => new("id-QA-1", "QA-1", "", "", "Generating", [], assignee);
    static string? Assignee(FakeJira jira) => jira.Tickets["QA-1"].Ticket.Assignee;

    [Fact]
    public async Task UnassignedTicketIsTakenAndHandedBack()
    {
        var jira = Jira();
        await Run.TakeAssignmentAsync(jira, TicketFor(null));
        Assert.Equal(AgentName, Assignee(jira));
        await Run.HandBackAsync(jira, "QA-1");
        Assert.Null(Assignee(jira));
        Assert.Equal([AgentName, null], jira.Assignments);
    }

    [Fact]
    public async Task APersonWhoIsAssignedStaysAssigned()
    {
        var jira = Jira("reviewer");
        await Run.TakeAssignmentAsync(jira, TicketFor("reviewer"));
        await Run.HandBackAsync(jira, "QA-1");
        Assert.Equal("reviewer", Assignee(jira));
        Assert.Empty(jira.Assignments);
    }

    [Fact]
    public async Task APersonWhoTakesTheTicketDuringTheRunKeepsIt()
    {
        var jira = Jira();
        await Run.TakeAssignmentAsync(jira, TicketFor(null));
        jira.Tickets["QA-1"] = (jira.Tickets["QA-1"].Ticket with { Assignee = "reviewer" }, jira.Tickets["QA-1"].Entered);
        await Run.HandBackAsync(jira, "QA-1");
        Assert.Equal("reviewer", Assignee(jira));
    }

    [Fact]
    public async Task LeftAssignedByACrashedRunIsStillHandedBack()
    {
        var jira = Jira(AgentName);
        await Run.TakeAssignmentAsync(jira, TicketFor(AgentName));
        await Run.HandBackAsync(jira, "QA-1");
        Assert.Null(Assignee(jira));
        Assert.Equal([null], jira.Assignments);
    }

    [Fact]
    public async Task AssignmentErrorsNeverStopARun()
    {
        var jira = Jira();
        jira.FailAssign = true;
        await Run.TakeAssignmentAsync(jira, TicketFor(null));
        await Run.HandBackAsync(jira, "QA-1");
    }
}

public class PollerMessageTests
{
    [Fact]
    public void PollerQuerySkipsRevisingTicketsAssignedToPeople() =>
        Assert.Contains("NOT (status = \"Revising\" AND assignee is not EMPTY AND assignee != currentUser())", Poller.Jql);

    [Theory]
    [InlineData(5, "5 s")]
    [InlineData(119, "119 s")]
    [InlineData(120, "2 min")]
    [InlineData(961, "16 min")]
    public void Ages(int seconds, string text) => Assert.Equal(text, Poller.Age(DateTimeOffset.UtcNow.AddSeconds(-seconds)));
}

public class ConfigTests
{
    static Func<string, string?> Env(params (string Name, string Value)[] values) =>
        name => values.FirstOrDefault(v => v.Name == name).Value;

    [Fact]
    public void DefaultsMatchThePlan()
    {
        var settings = Settings.Load(Env(("COORD_DB_URL", "postgresql://coord:pw@coord-db:5432/coord")));
        Assert.Equal(TimeSpan.FromMinutes(5), settings.ClaimExpiry);
        Assert.Equal(240, settings.TimeBudgetSeconds);
        Assert.Equal(3, settings.MaxIterations);
        Assert.Equal(3, settings.FailedAttemptLimit);
        Assert.Equal(60, settings.PollIntervalSeconds);
        Assert.Equal(TimeSpan.FromMinutes(5), settings.StateAge);
    }

    [Fact]
    public void TheTimeBudgetMustFitInsideTheClaim() =>
        Assert.Throws<ArgumentException>(() => Settings.Load(Env(("COORD_DB_URL", "x"), ("CLAIM_EXPIRY_SECONDS", "15"), ("TIME_BUDGET_SECONDS", "15"))));

    [Fact]
    public void PostgresUrlsBecomeNpgsqlConnectionStrings()
    {
        var connection = Coord.ConnectionString("postgresql://coord:coord-db-demo@coord-db:5432/coord");
        Assert.Contains("Host=coord-db", connection);
        Assert.Contains("Database=coord", connection);
        Assert.Contains("Username=coord", connection);
        Assert.Contains("Password=coord-db-demo", connection);
    }
}

public class PyTests
{
    [Fact]
    public void SplitAndStripFollowPython()
    {
        Assert.Equal(["a", "b", "c"], Py.Split(" a\tb c\n"));
        Assert.Equal("x", Py.Strip(" x　"));
        Assert.Equal(["a", "", "b", "c"], Py.SplitLines("a\n\nb\r\nc"));
        Assert.Equal(["a"], Py.SplitLines("a\n"));
    }

    [Fact]
    public void ReprQuotesAsPythonDoes()
    {
        Assert.Equal("'Dr. Nobody'", Py.Repr("Dr. Nobody"));
        Assert.Equal("\"O'Brien\"", Py.Repr("O'Brien"));
        Assert.Equal("['Begin Generation', 'Submit for Review']", Py.Repr(["Begin Generation", "Submit for Review"]));
    }

    [Fact]
    public void SlicingCountsCodePoints()
    {
        Assert.Equal(2, Py.Len("a😀"));
        Assert.Equal("a😀", Py.Head("a😀b", 2));
    }
}

/// <summary>The Jira time format both ways.</summary>
public class JiraTimeTests
{
    [Fact]
    public void ParsesAndFormatsJiraTimes()
    {
        var parsed = JiraTime.Parse("2026-10-21T09:31:09.000-0500");
        Assert.Equal(new DateTimeOffset(2026, 10, 21, 9, 31, 9, TimeSpan.FromHours(-5)), parsed);
        Assert.Equal("2026-10-21T09:31:09.000-0500", JiraTime.Format(parsed));
        Assert.Equal("2026-01-02T03:04:05.006+0530", JiraTime.Format(JiraTime.Parse("2026-01-02T03:04:05.006+0530")));
    }
}

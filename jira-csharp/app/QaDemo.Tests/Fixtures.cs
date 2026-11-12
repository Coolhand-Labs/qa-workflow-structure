using System.Text.Json.Nodes;
using QaDemo.Agent;
using QaDemo.Jira;

namespace QaDemo.Tests;

static class Fixtures
{
    public const string Story = """
        As a patient, I want to cancel a visit.

        Acceptance criteria:
        * A patient can cancel any visit that hasn't started.
        * The slot is offered again.

        All data is fictional.
        """;

    public static Dictionary<string, string> Good() => new()
    {
        ["scope"] = "- **In scope:** cancelling.",
        ["scenarios"] = "### S1. Cancel\n- **Covers:** AC1\n- **Actors:** Test Patient Alpha, Dr. Test Provider One\n\n"
                        + "### S2. Slot offered\n- **Covers:** AC2\n- **Actors:** Test Patient Alpha",
        ["preconditions"] = "- **Subsystems required:** Accounts, Scheduling.",
        ["actors"] = "| Actor | Role | Attributes the scenarios rely on |\n| --- | --- | --- |\n"
                     + "| Test Patient Alpha | Patient | test.patient.alpha@example.com, 555-0142, TEST-MBR-0001 |\n"
                     + "| Dr. Test Provider One | Provider | Licensed TX (TEST-LIC-TX-0001) |",
        ["teardown"] = "1. Delete Test Patient Alpha.\n2. Delete Dr. Test Provider One.",
    };

    public static Dictionary<string, string> With(this Dictionary<string, string> sections, params (string Key, string Value)[] changes)
    {
        var copy = new Dictionary<string, string>(sections);
        foreach (var (key, value) in changes) copy[key] = value;
        return copy;
    }

    public static JsonObject ToJson(this IReadOnlyDictionary<string, string> sections)
    {
        var json = new JsonObject();
        foreach (var (key, value) in sections) json[key] = value;
        return json;
    }

    public static readonly DateTimeOffset T0 = new(2026, 10, 21, 12, 0, 0, TimeSpan.Zero);
    public const string AgentName = "qa-agent";

    public static DateTimeOffset At(int minutes, int seconds = 0) => T0.AddMinutes(minutes).AddSeconds(seconds);
}

/// <summary>Returns queued answers per purpose and records every request.</summary>
sealed class ScriptedModel : ILlm
{
    public readonly Dictionary<string, Queue<Answer>> Answers = new()
    {
        ["generate"] = new(), ["revise"] = new(), ["fix"] = new(), ["critic"] = new(),
    };
    public readonly List<Request> Requests = [];

    public ScriptedModel Add(string purpose, JsonObject answer, string? requestId = null)
    {
        Answers[purpose].Enqueue(new Answer(answer, requestId));
        return this;
    }

    public Task<Answer> CompleteAsync(Request request)
    {
        Requests.Add(request);
        var answer = Answers[request.Purpose].Dequeue();
        return Task.FromResult(answer with { Json = answer.Json.DeepClone().AsObject() });
    }
}

/// <summary>Records what dispatch submits instead of running it.</summary>
sealed class RecordingBackground : IBackground
{
    public readonly List<string> Started = [];
    public readonly List<(string Key, int Version, string Outcome)> Reported = [];

    public void Submit(string kind, Ticket ticket, Func<Task> work, params object[] details)
    {
        if (kind == "report") Reported.Add((ticket.Key, (int)details[0], (string)details[1]));
        else Started.Add(ticket.Key);
    }
}

/// <summary>A Jira with tickets in memory, for dispatch, the poller and runs.</summary>
class FakeJira : IJira
{
    public readonly Dictionary<string, (Ticket Ticket, DateTimeOffset Entered)> Tickets = new();
    public readonly List<(string Key, string Name)> Transitions = [];
    public readonly Dictionary<string, string> CameFrom = new();   // key -> the status before the current one
    public readonly List<(string Key, string Body)> AddedComments = [];
    public readonly List<string?> Assignments = [];
    public readonly Dictionary<string, object?> Fields = new();
    public bool FailAssign;

    public Ticket Add(string key, string status, TimeSpan age, string? assignee = null)
    {
        var ticket = new Ticket($"id-{key}", key, "s", "d", status, [], assignee);
        Tickets[key] = (ticket, Coord.Now() - age);
        return ticket;
    }

    (Ticket Ticket, DateTimeOffset Entered) Find(string reference) =>
        Tickets.First(t => t.Key == reference || t.Value.Ticket.Id == reference).Value;

    public Task<string> UsernameAsync() => Task.FromResult(Fixtures.AgentName);
    public Task<Ticket> GetTicketAsync(string keyOrId) => Task.FromResult(Find(keyOrId).Ticket);
    public Task<DateTimeOffset> StatusEnteredAtAsync(string keyOrId) => Task.FromResult(Find(keyOrId).Entered);

    public Task<IReadOnlyList<StatusChange>> StatusHistoryAsync(string keyOrId)
    {
        var (ticket, entered) = Find(keyOrId);
        var cameFrom = CameFrom.GetValueOrDefault(ticket.Key, "Generating");
        return Task.FromResult<IReadOnlyList<StatusChange>>(
            [new StatusChange(entered - TimeSpan.FromHours(1), null, "Backlog"), new StatusChange(entered, cameFrom, ticket.Status)]);
    }

    public Task<IReadOnlyList<SearchHit>> SearchAsync(string jql, int limit = 100) =>
        Task.FromResult<IReadOnlyList<SearchHit>>(Tickets.Values.Select(t => new SearchHit(t.Ticket.Id, t.Ticket.Key, t.Ticket.Status)).ToList());

    public Task TransitionAsync(string keyOrId, string name)
    {
        Transitions.Add((keyOrId, name));
        return Task.CompletedTask;
    }

    public Task SetFieldsAsync(string keyOrId, IReadOnlyDictionary<string, object?> values)
    {
        foreach (var (key, value) in values) Fields[key] = value;
        return Task.CompletedTask;
    }

    public Task AssignAsync(string keyOrId, string? username)
    {
        if (FailAssign) throw new InvalidOperationException("no permission");
        Assignments.Add(username);
        var (ticket, entered) = Find(keyOrId);
        Tickets[ticket.Key] = (ticket with { Assignee = username }, entered);
        return Task.CompletedTask;
    }

    public Task<string> AttachmentAsync(string attachmentId) => throw new NotSupportedException();
    public Task<IReadOnlyList<Comment>> CommentsAsync(string keyOrId) => Task.FromResult<IReadOnlyList<Comment>>([]);

    public Task AddCommentAsync(string keyOrId, string body)
    {
        AddedComments.Add((keyOrId, body));
        return Task.CompletedTask;
    }

    public Task<string> AttachAsync(string keyOrId, string filename, byte[] content) => Task.FromResult("10000");
}

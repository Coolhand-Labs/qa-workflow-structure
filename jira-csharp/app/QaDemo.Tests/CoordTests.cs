using Npgsql;
using QaDemo.Jira;
using QaDemo.Listener;

namespace QaDemo.Tests;

/// <summary>
/// A database of its own (coord_test_cs) next to the demo's, so these tests never touch demo
/// data. Skipped when the coordination database isn't reachable; `make test` starts it.
/// </summary>
public sealed class CoordDatabase : IAsyncLifetime
{
    public string? Url { get; private set; }
    public string? SkipReason { get; private set; }

    public async ValueTask InitializeAsync()
    {
        var baseUrl = Environment.GetEnvironmentVariable("COORD_DB_URL");
        if (string.IsNullOrEmpty(baseUrl))
        {
            SkipReason = "COORD_DB_URL isn't set";
            return;
        }
        try
        {
            await using var conn = await Coord.ConnectAsync(baseUrl);
            await using var exists = new NpgsqlCommand("SELECT 1 FROM pg_database WHERE datname = 'coord_test_cs'", conn);
            if (await exists.ExecuteScalarAsync() is null)
            {
                await using var create = new NpgsqlCommand("CREATE DATABASE coord_test_cs", conn);
                await create.ExecuteNonQueryAsync();
            }
        }
        catch (Exception err) when (err is NpgsqlException or System.Net.Sockets.SocketException or TimeoutException)
        {
            SkipReason = $"coordination database not reachable: {err.Message}";
            return;
        }
        Url = baseUrl[..baseUrl.LastIndexOf('/')] + "/coord_test_cs";
        await Migrate.RunAsync(Url);
    }

    public ValueTask DisposeAsync() => ValueTask.CompletedTask;

    public async Task<NpgsqlConnection> CleanAsync()
    {
        if (Url is null) Assert.Skip(SkipReason!);
        var conn = await Coord.ConnectAsync(Url);
        await Exec(conn, "TRUNCATE claims, runs, failed_attempts, plan_versions, cutoff_alerts");
        return conn;
    }

    public static async Task Exec(NpgsqlConnection conn, string sql, params (string, object)[] parameters)
    {
        await using var command = new NpgsqlCommand(sql, conn);
        foreach (var (name, value) in parameters) command.Parameters.AddWithValue(name, value);
        await command.ExecuteNonQueryAsync();
    }
}

[CollectionDefinition("coord", DisableParallelization = true)]
public sealed class CoordCollection : ICollectionFixture<CoordDatabase>;

/// <summary>The claim against a real Postgres: exactly one winner, expiry, takeover.</summary>
[Collection("coord")]
public sealed class CoordTests(CoordDatabase db)
{
    static readonly TimeSpan Fifteen = TimeSpan.FromMinutes(15);

    [Fact]
    public async Task ExactlyOneOfManyConcurrentClaimersWins()
    {
        await using var _ = await db.CleanAsync();
        var results = await Task.WhenAll(Enumerable.Range(0, 20).Select(async i =>
        {
            await using var c = await Coord.ConnectAsync(db.Url!);
            return (await Coord.ClaimAsync(c, "T1", "QA-1", Guid.NewGuid(), $"listener-{i % 2}", Fifteen)).Won;
        }));
        Assert.Equal(1, results.Count(won => won));
    }

    [Fact]
    public async Task LiveClaimBlocksOthers()
    {
        await using var conn = await db.CleanAsync();
        Assert.True((await Coord.ClaimAsync(conn, "T2", "QA-2", Guid.NewGuid(), "a", Fifteen)).Won);
        Assert.False((await Coord.ClaimAsync(conn, "T2", "QA-2", Guid.NewGuid(), "b", Fifteen)).Won);
    }

    [Fact]
    public async Task ReleasedClaimCanBeReclaimedWithoutAFailure()
    {
        await using var conn = await db.CleanAsync();
        var first = Guid.NewGuid();
        await Coord.ClaimAsync(conn, "T3", "QA-3", first, "a", Fifteen);
        await Coord.ReleaseAsync(conn, "T3", first);
        var result = await Coord.ClaimAsync(conn, "T3", "QA-3", Guid.NewGuid(), "b", Fifteen);
        Assert.True(result.Won);
        Assert.Null(result.TookOverExpiredRun);
        Assert.Equal(0, await Coord.FailuresSinceAsync(conn, "T3", Coord.Now().AddHours(-1)));
    }

    [Fact]
    public async Task ExpiredClaimIsTakenOverAndCountedAsAFailure()
    {
        await using var conn = await db.CleanAsync();
        var stuck = Guid.NewGuid();
        await Coord.ClaimAsync(conn, "T4", "QA-4", stuck, "a", TimeSpan.FromSeconds(1));
        await Task.Delay(1200);
        var result = await Coord.ClaimAsync(conn, "T4", "QA-4", Guid.NewGuid(), "b", Fifteen);
        Assert.True(result.Won);
        Assert.Equal(stuck, result.TookOverExpiredRun);
        Assert.Equal(1, await Coord.FailuresSinceAsync(conn, "T4", Coord.Now().AddHours(-1)));
        Assert.False(await Coord.HoldsClaimAsync(conn, "T4", stuck));
    }

    [Fact]
    public async Task FailuresOnlyCountInTheCurrentStatusWindow()
    {
        await using var conn = await db.CleanAsync();
        await Coord.RecordFailureAsync(conn, "T5", "QA-5", Guid.NewGuid(), "late_finish");
        var windowStart = Coord.Now();
        await Task.Delay(50);
        await Coord.RecordFailureAsync(conn, "T5", "QA-5", Guid.NewGuid(), "expired_claim");
        Assert.Equal(1, await Coord.FailuresSinceAsync(conn, "T5", windowStart));
    }

    [Fact]
    public async Task PlanVersionsAndReview()
    {
        await using var conn = await db.CleanAsync();
        var run = Guid.NewGuid();
        await Coord.ClaimAsync(conn, "T6", "QA-6", run, "a", Fifteen);
        await Coord.StartRunAsync(conn, run, "T6", "QA-6", "generate", "webhook", Coord.Now(), "a");
        Assert.Equal(1, await Coord.NextPlanVersionAsync(conn, "T6"));
        await Coord.RecordPlanVersionAsync(conn, "T6", "QA-6", 1, run, "10001");
        Assert.Equal(2, await Coord.NextPlanVersionAsync(conn, "T6"));
        Assert.Equal((1, "10001"), await Coord.LatestPlanVersionAsync(conn, "T6"));
        // Fail Review with no comments leaves v1 in review; the next review (a new window) replaces the outcome.
        var t0 = Coord.Now();
        Assert.Equal(1, await Coord.RecordReviewAsync(conn, "T6", "fail", t0));
        Assert.Null(await Coord.RecordReviewAsync(conn, "T6", "fail", t0));   // the same review seen again: recorded once
        Assert.Equal(1, await Coord.RecordReviewAsync(conn, "T6", "pass", t0.AddMinutes(5)));
        await Coord.RecordPlanVersionAsync(conn, "T6", "QA-6", 2, run, "10002");
        // A late delivery of v1's Pass Review window, after v2 exists, must not touch v2.
        Assert.Null(await Coord.RecordReviewAsync(conn, "T6", "pass", t0.AddMinutes(5)));
        Assert.Equal(2, await Coord.RecordReviewAsync(conn, "T6", "fail", t0.AddMinutes(9)));
        Assert.Equal([(1, "pass"), (2, "fail")], await Outcomes(conn, "T6"));
        Assert.Null(await Coord.RecordReviewAsync(conn, "T-none", "pass", t0));
    }

    static async Task<List<(int, string)>> Outcomes(NpgsqlConnection conn, string ticketId)
    {
        await using var command = new NpgsqlCommand("SELECT version, review_outcome FROM plan_versions WHERE ticket_id = @t ORDER BY version", conn);
        command.Parameters.AddWithValue("t", ticketId);
        await using var reader = await command.ExecuteReaderAsync();
        var rows = new List<(int, string)>();
        while (await reader.ReadAsync()) rows.Add((reader.GetInt32(0), reader.GetString(1)));
        return rows;
    }

    [Fact]
    public async Task OneFailurePerRunAndLateFinishWins()
    {
        await using var conn = await db.CleanAsync();
        var run = Guid.NewGuid();
        var start = Coord.Now();
        await Coord.RecordFailureAsync(conn, "T7", "QA-7", run, "expired_claim");   // the server taking over
        await Coord.RecordFailureAsync(conn, "T7", "QA-7", run, "late_finish");     // the slow run itself, later
        await Coord.RecordFailureAsync(conn, "T7", "QA-7", run, "expired_claim");   // a duplicate takeover record
        Assert.Equal(1, await Coord.FailuresSinceAsync(conn, "T7", start.AddSeconds(-1)));
        await using var command = new NpgsqlCommand("SELECT kind FROM failed_attempts WHERE run_id = @r", conn);
        command.Parameters.AddWithValue("r", run);
        Assert.Equal("late_finish", await command.ExecuteScalarAsync());
    }

    [Fact]
    public async Task ClaimState()
    {
        await using var conn = await db.CleanAsync();
        Assert.Equal("none", await Coord.ClaimStateAsync(conn, "T8"));
        var run = Guid.NewGuid();
        await Coord.ClaimAsync(conn, "T8", "QA-8", run, "a", Fifteen);
        Assert.Equal("live", await Coord.ClaimStateAsync(conn, "T8"));
        await CoordDatabase.Exec(conn, "UPDATE claims SET expires_at = now() - interval '1 second' WHERE ticket_id = 'T8'");
        Assert.Equal("expired", await Coord.ClaimStateAsync(conn, "T8"));
        await Coord.ReleaseAsync(conn, "T8", run);
        Assert.Equal("none", await Coord.ClaimStateAsync(conn, "T8"));
    }

    [Fact]
    public async Task CutoffAlertSentOncePerWindow()
    {
        await using var conn = await db.CleanAsync();
        var window = Coord.Now();
        Assert.True(await Coord.RecordCutoffAlertAsync(conn, "T9", "QA-9", window));
        Assert.False(await Coord.RecordCutoffAlertAsync(conn, "T9", "QA-9", window));
        Assert.True(await Coord.RecordCutoffAlertAsync(conn, "T9", "QA-9", window.AddMinutes(5)));
    }

    [Fact]
    public async Task ARunThatCrashesIsRecordedAndKeepsItsClaim()
    {
        await using var conn = await db.CleanAsync();
        var jira = new FakeJira();
        var ticket = jira.Add("QA-10", "Generating", TimeSpan.FromMinutes(1));
        var ctx = new TestContext(db.Url!, jira) { };
        var run = Guid.NewGuid();
        await Coord.ClaimAsync(conn, ticket.Id, ticket.Key, run, "a", Fifteen);
        await Coord.StartRunAsync(conn, run, ticket.Id, ticket.Key, "generate", "webhook", Coord.Now(), "a");
        // The model throws mid-run: the run logs it and records outcome error, and the claim stays until it expires.
        Assert.Equal("error", await Agent.Run.RunAgentAsync(ctx, ticket, run));
        Assert.True(await Coord.HoldsClaimAsync(conn, ticket.Id, run));
        await using var command = new NpgsqlCommand("SELECT outcome FROM runs WHERE run_id = @r", conn);
        command.Parameters.AddWithValue("r", run);
        Assert.Equal("error", await command.ExecuteScalarAsync());
    }
}

/// <summary>A listener copy's context with a fake Jira, a recording background and captured emails.</summary>
sealed class TestContext : Context
{
    public readonly List<(string To, string Subject, string Body)> Sent = [];

    public TestContext(string url, FakeJira jira, Agent.ILlm? llm = null)
        : base(new Settings { CoordDbUrl = url, InstanceId = "test", ClaimExpiry = TimeSpan.FromMinutes(15), StateAge = TimeSpan.FromMinutes(15) },
               llm ?? new ThrowingLlm(), new RecordingBackground())
    {
        Jira = jira;
        SendEmail = (to, subject, body) =>
        {
            Sent.Add((to, subject, body));
            return Task.CompletedTask;
        };
    }

    public FakeJira FakeJira => (FakeJira)Jira;
    public RecordingBackground Recorded => (RecordingBackground)Background;

    sealed class ThrowingLlm : Agent.ILlm
    {
        public Task<Agent.Answer> CompleteAsync(Agent.Request request) => throw new OutOfMemoryException("simulated crash");
    }
}

/// <summary>
/// The poller's decisions, against a real Postgres and a fake Jira: which tickets it starts
/// (old and unclaimed, or expired claims), which it leaves alone (young, or claimed by a live
/// run), and the cutoff alert.
/// </summary>
[Collection("coord")]
public sealed class PollerTests(CoordDatabase db)
{
    static readonly TimeSpan Fifteen = TimeSpan.FromMinutes(15);

    async Task<(TestContext, NpgsqlConnection)> Setup()
    {
        var conn = await db.CleanAsync();
        return (new TestContext(db.Url!, new FakeJira()), conn);
    }

    [Fact]
    public async Task PicksUpOldUnclaimedTicketsAndLeavesYoungOnes()
    {
        var (ctx, conn) = await Setup();
        await using var _ = conn;
        ctx.FakeJira.Add("QA-1", "Ready for Test Planning", TimeSpan.FromMinutes(20));
        ctx.FakeJira.Add("QA-2", "Ready for Test Planning", TimeSpan.FromMinutes(1));
        Assert.Equal(new Poller.Summary(true, 1, 0), await Poller.PollOnceAsync(ctx));
        Assert.Equal(["QA-1"], ctx.Recorded.Started);
        Assert.Equal([("QA-1", "Begin Generation")], ctx.FakeJira.Transitions);
        var (to, subject, body) = Assert.Single(ctx.Sent);
        Assert.Equal("techops@example.com", to);
        Assert.Contains("1 stuck", subject);
        Assert.Contains("QA-1", body);
        Assert.DoesNotContain("QA-2", body);
    }

    [Fact]
    public async Task LiveClaimIsLeftAloneAndExpiredClaimIsTakenOver()
    {
        var (ctx, conn) = await Setup();
        await using var _ = conn;
        var live = ctx.FakeJira.Add("QA-3", "Generating", TimeSpan.FromMinutes(30));
        var dead = ctx.FakeJira.Add("QA-4", "Generating", TimeSpan.FromMinutes(30));
        foreach (var ticket in new[] { live, dead })
            await Coord.ClaimAsync(conn, ticket.Id, ticket.Key, Guid.NewGuid(), "other", Fifteen);
        await CoordDatabase.Exec(conn, "UPDATE claims SET expires_at = now() - interval '1 minute' WHERE ticket_id = @t", ("t", dead.Id));
        await Poller.PollOnceAsync(ctx);
        Assert.Equal(["QA-4"], ctx.Recorded.Started);
        Assert.Equal(1, await Coord.FailuresSinceAsync(conn, dead.Id, Coord.Now().AddHours(-1)));
        Assert.Contains("crashed or hung", ctx.Sent[0].Body);
        Assert.Equal(1, ctx.FakeJira.Fields["failed_attempt_count"]);   // mirrored to Jira for people to see
    }

    [Fact]
    public async Task CutoffReportedOnceAndNoRunStarted()
    {
        var (ctx, conn) = await Setup();
        await using var _ = conn;
        var ticket = ctx.FakeJira.Add("QA-5", "Generating", TimeSpan.FromMinutes(30));
        for (int i = 0; i < 4; i++) await Coord.RecordFailureAsync(conn, ticket.Id, ticket.Key, Guid.NewGuid(), "expired_claim");
        Assert.Equal(1, (await Poller.PollOnceAsync(ctx)).CutOff);
        Assert.Equal(0, (await Poller.PollOnceAsync(ctx)).CutOff);   // already reported for this window
        Assert.Empty(ctx.Recorded.Started);
        Assert.Single(ctx.Sent);
        Assert.Contains("manual attention", ctx.Sent[0].Body);
    }

    [Fact]
    public async Task OnlyOneCopySweepsAtATime()
    {
        var (ctx, conn) = await Setup();
        await using var _ = conn;
        await using var otherCopy = await Coord.ConnectAsync(db.Url!);
        await using var transaction = await otherCopy.BeginTransactionAsync();
        await using (var hold = new NpgsqlCommand($"SELECT pg_advisory_xact_lock({Poller.PollLock})", otherCopy, transaction))
            await hold.ExecuteNonQueryAsync();
        Assert.Equal(new Poller.Summary(false), await Poller.PollOnceAsync(ctx));
    }

    [Fact]
    public async Task ARevisingTicketAssignedToAPersonIsLeftAlone()
    {
        var (ctx, conn) = await Setup();
        await using var _ = conn;
        ctx.FakeJira.Add("QA-5", "Revising", TimeSpan.FromMinutes(20), assignee: "reviewer");
        Assert.Equal("assigned to a person", await Dispatch.HandleChangeAsync(ctx, "QA-5", null, trigger: "poller"));
        Assert.Empty(ctx.Recorded.Started);
    }

    [Fact]
    public async Task UnassignedOrAgentAssignedRevisingTicketsArePickedUp()
    {
        var (ctx, conn) = await Setup();
        await using var _ = conn;
        ctx.FakeJira.Add("QA-6", "Revising", TimeSpan.FromMinutes(20));
        ctx.FakeJira.Add("QA-7", "Revising", TimeSpan.FromMinutes(20), assignee: Fixtures.AgentName);
        Assert.StartsWith("started", await Dispatch.HandleChangeAsync(ctx, "QA-6"));
        Assert.StartsWith("started", await Dispatch.HandleChangeAsync(ctx, "QA-7"));
    }

    [Fact]
    public async Task APersonAssignedOutsideRevisingDoesntStopGeneration()
    {
        var (ctx, conn) = await Setup();
        await using var _ = conn;
        ctx.FakeJira.Add("QA-8", "Ready for Test Planning", TimeSpan.FromMinutes(20), assignee: "reviewer");
        Assert.StartsWith("started", await Dispatch.HandleChangeAsync(ctx, "QA-8"));
    }

    [Fact]
    public async Task ATicketThatMovedOnBeforeTheClaimIsReleased()
    {
        // Read while Generating; by the time the claim is won, the last run has moved it to In Review.
        var (ctx, conn) = await Setup();
        await using var _ = conn;
        var stale = ctx.FakeJira.Add("QA-9", "Generating", TimeSpan.FromMinutes(1));
        ctx.FakeJira.Add("QA-9", "In Review", TimeSpan.FromSeconds(1));
        Assert.Equal("ticket changed; not starting", await Dispatch.StartRunAsync(ctx, stale, "webhook"));
        Assert.Empty(ctx.Recorded.Started);
        Assert.Equal("none", await Coord.ClaimStateAsync(conn, stale.Id));
    }

    [Fact]
    public async Task AReviewIsRecordedFromHistoryOnceWhicheverDeliverySeesIt()
    {
        // Fail Review is read from the ticket's history, so a late or out-of-order delivery still records it, once.
        var (ctx, conn) = await Setup();
        await using var _ = conn;
        var ticket = ctx.FakeJira.Add("QA-9", "Revising", TimeSpan.FromMinutes(1));
        ctx.FakeJira.CameFrom["QA-9"] = "In Review";
        var run = Guid.NewGuid();
        await Coord.ClaimAsync(conn, ticket.Id, "QA-9", run, "a", Fifteen);
        await Coord.StartRunAsync(conn, run, ticket.Id, "QA-9", "generate", "webhook", Coord.Now(), "a");
        await Coord.RecordPlanVersionAsync(conn, ticket.Id, "QA-9", 1, run, "10009");
        await Coord.ReleaseAsync(conn, ticket.Id, run);
        // An unrelated delivery (say, an assignee change) arrives first, with no status change in its body.
        Assert.StartsWith("started", await Dispatch.HandleChangeAsync(ctx, "QA-9"));
        Assert.Equal("already claimed", await Dispatch.HandleChangeAsync(ctx, "QA-9", ("In Review", "Revising")));
        await using var command = new NpgsqlCommand("SELECT review_outcome FROM plan_versions WHERE ticket_id = @t", conn);
        command.Parameters.AddWithValue("t", ticket.Id);
        Assert.Equal("fail", await command.ExecuteScalarAsync());
        Assert.Equal([("QA-9", 1, "fail")], ctx.Recorded.Reported);   // Coolhand hears about it once
    }
}

using Npgsql;

namespace QaDemo.Listener;

/// <summary>
/// The poller: the safety net behind the webhooks. See "Triggering and recovery" in the plan.
///
/// Every listener copy runs it on a schedule, but each poll first takes a Postgres
/// advisory lock, so only one copy sweeps at a time. A sweep looks at every ticket in a
/// working status (Ready for Test Planning, Generating, Revising) and starts work, through
/// the same dispatch and claim as the webhook path, on any ticket that is:
///   - unclaimed for longer than the state age (its webhook was missed, or webhooks are
///     off), or
///   - held by an expired claim (its run crashed or hung).
///
/// A Revising ticket assigned to a person is left out: they are working on it.
///
/// Each sweep that finds stuck tickets emails TechOps. A ticket over the failed-attempt
/// cutoff gets no more runs; it is reported once per status window as needing manual attention.
/// </summary>
public static class Poller
{
    static readonly Log log = Log.Get("listener.poller");

    public const long PollLock = 7_100_002;   // advisory lock key; 7_100_001 is the migration lock

    static readonly string[] Working = [Dispatch.Ready, Dispatch.Generating, Dispatch.Revising];

    /// <summary>A Revising ticket assigned to a person is theirs to work on (see Dispatch.AssignedToAPersonAsync).</summary>
    public static readonly string Jql =
        $"project = QA AND status in ({string.Join(", ", Working.Select(s => $"\"{s}\""))}) AND NOT (status = \"{Dispatch.Revising}\" "
        + "AND assignee is not EMPTY AND assignee != currentUser()) ORDER BY updated ASC";

    public sealed record Summary(bool Swept, int PickedUp = 0, int CutOff = 0);

    /// <summary>One sweep. Returns a summary for logging and tests.</summary>
    public static async Task<Summary> PollOnceAsync(Context ctx)
    {
        var settings = ctx.Settings;
        var pickedUp = new List<string>();
        var cutOff = new List<string>();
        // The lock is held by this transaction and released when it ends, even if this copy dies mid-sweep.
        await using (var lockConn = await Coord.ConnectAsync(settings.CoordDbUrl))
        await using (var transaction = await lockConn.BeginTransactionAsync())
        {
            await using (var tryLock = new NpgsqlCommand($"SELECT pg_try_advisory_xact_lock({PollLock})", lockConn, transaction))
            {
                if (await tryLock.ExecuteScalarAsync() is not true) return new Summary(false);
            }
            await using var conn = await ctx.ConnectAsync();
            foreach (var issue in await ctx.Jira.SearchAsync(Jql))
            {
                var state = await Coord.ClaimStateAsync(conn, issue.Id);
                if (state == "live") continue;   // a run is working on it
                var entered = await ctx.Jira.StatusEnteredAtAsync(issue.Key);
                if (state == "none" && Coord.Now() - entered < settings.StateAge) continue;   // young enough that its webhook may still be handled
                var action = await Dispatch.HandleChangeAsync(ctx, issue.Id, null, trigger: "poller");
                if (action.StartsWith("started", StringComparison.Ordinal))
                {
                    var reason = state == "expired" ? "its claim expired: the run crashed or hung"
                                                    : $"no run had started after {Age(entered)}: a missed webhook?";
                    pickedUp.Add($"{issue.Key} ({issue.Status}): {reason}. Started a new run.");
                }
                else if (action == "cutoff" && await Coord.RecordCutoffAlertAsync(conn, issue.Id, issue.Key, entered))
                {
                    var failures = await Coord.FailuresSinceAsync(conn, issue.Id, entered);
                    cutOff.Add($"{issue.Key} ({issue.Status}): {failures} failed attempts "
                               + "in this status. No more runs will start; it needs manual attention.");
                }
            }
            await transaction.CommitAsync();
        }
        if (pickedUp.Count > 0 || cutOff.Count > 0)
            await AlertAsync(ctx, pickedUp, cutOff);
        var summary = new Summary(true, pickedUp.Count, cutOff.Count);
        log.Info("poll", new { swept = true, picked_up = summary.PickedUp, cut_off = summary.CutOff });
        return summary;
    }

    public static string Age(DateTimeOffset entered)
    {
        var seconds = (long)Math.Floor((DateTimeOffset.UtcNow - entered).TotalSeconds);
        return seconds >= 120 ? $"{seconds / 60} min" : $"{seconds} s";
    }

    public sealed record Alert(string Subject, string Body);

    public static Alert AlertMessage(IReadOnlyList<string> pickedUp, IReadOnlyList<string> cutOff)
    {
        var count = pickedUp.Count + cutOff.Count;
        var lines = new List<string> { $"The test planning poller found {count} stuck ticket(s).", "" };
        if (pickedUp.Count > 0) lines.AddRange(["Picked up again:", .. pickedUp.Select(line => $"- {line}"), ""]);
        if (cutOff.Count > 0) lines.AddRange(["Needs manual attention:", .. cutOff.Select(line => $"- {line}"), ""]);
        return new Alert($"Test planning: {count} stuck ticket(s)", string.Join('\n', lines));
    }

    static async Task AlertAsync(Context ctx, List<string> pickedUp, List<string> cutOff)
    {
        var alert = AlertMessage(pickedUp, cutOff);
        await ctx.SendEmail(ctx.Settings.TechopsEmail, alert.Subject, alert.Body);
        log.Warning("stuck tickets", new { picked_up = pickedUp, cut_off = cutOff });
    }

    /// <summary>Run the poller in the background for the life of the process.</summary>
    public static async Task LoopAsync(Context ctx, CancellationToken stop)
    {
        // Copies started together would poll in lockstep; a random first delay spreads
        // them out (the lock keeps it safe either way).
        var interval = TimeSpan.FromSeconds(ctx.Settings.PollIntervalSeconds);
        try
        {
            await Task.Delay(interval * (0.2 + Random.Shared.NextDouble() * 0.8), stop);
            while (!stop.IsCancellationRequested)
            {
                try
                {
                    await PollOnceAsync(ctx);
                }
                catch (Exception err)   // Jira or the database down: try again next interval
                {
                    log.Warning("poll failed", new { error = $"{err.GetType().Name}: {err.Message}" });
                }
                await Task.Delay(interval, stop);
            }
        }
        catch (OperationCanceledException)
        {
            // shutting down
        }
    }
}

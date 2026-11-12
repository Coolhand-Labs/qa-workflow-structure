using QaDemo.Agent;
using QaDemo.Jira;

namespace QaDemo.Listener;

/// <summary>
/// Decide what a webhook means and start work. Shared by the webhook path and the poller.
///
/// The webhook body is only a hint that a ticket changed: the ticket is re-read from Jira
/// before anything happens, so a stale, duplicate or replayed delivery can't start the
/// wrong work. Starting work always goes through the atomic claim, so duplicates on any
/// number of listener copies start at most one run.
/// </summary>
public static class Dispatch
{
    static readonly Log log = Log.Get("listener.dispatch");

    public const string Ready = "Ready for Test Planning", Generating = "Generating", InReview = "In Review", Revising = "Revising",
                        Passed = "Ready for Development";

    /// <summary>
    /// Returns what happened, for logging and tests.
    ///
    /// statusChange (from the webhook body) is only logged. Whether Pass Review or Fail
    /// Review just happened is read from the ticket's status history, so any delivery for
    /// the ticket, or the poller, records it, in whatever order deliveries arrive. Each
    /// review is recorded once (see Coord.RecordReviewAsync).
    /// </summary>
    public static async Task<string> HandleChangeAsync(Context ctx, string ticketRef, (string? From, string? To)? statusChange = null,
                                                       string trigger = "webhook")
    {
        var ticket = await ctx.Jira.GetTicketAsync(ticketRef);

        if (ticket.Status is Passed or Revising)
        {
            var latest = (await ctx.Jira.StatusHistoryAsync(ticket.Key))[^1];
            if (latest.FromStatus == InReview && latest.ToStatus == ticket.Status)
            {
                // Pass Review, or Fail Review (which then falls through to start the revise run).
                var recorded = await RecordReviewAsync(ctx, ticket, ticket.Status == Passed ? "pass" : "fail", latest.At);
                if (ticket.Status == Passed) return recorded;
            }
        }

        if (ticket.Status is Ready or Generating or Revising)
            return await StartRunAsync(ctx, ticket, trigger);
        return "nothing to do";
    }

    static async Task<string> RecordReviewAsync(Context ctx, Ticket ticket, string outcome, DateTimeOffset windowStart)
    {
        int? version;
        await using (var conn = await ctx.ConnectAsync())
            version = await Coord.RecordReviewAsync(conn, ticket.Id, outcome, windowStart);
        if (version is not { } recorded) return $"{outcome} already recorded";
        log.Info($"review {outcome}", new { ticket = ticket.Key, version = recorded });
        // Reporting to Coolhand reads Jira and calls an outside service, so it runs off the webhook's path.
        ctx.Background.Submit("report", ticket, () => ReportReviewAsync(ctx, ticket, recorded, outcome), recorded, outcome);
        return $"recorded {outcome}";
    }

    /// <summary>Send the review outcome, and for a fail the round's review comments, to Coolhand.</summary>
    public static async Task ReportReviewAsync(Context ctx, Ticket ticket, int version, string outcome)
    {
        try
        {
            string? requestId;
            await using (var conn = await ctx.ConnectAsync())
                requestId = await Coord.PlanVersionTraceAsync(conn, ticket.Id, version);
            IReadOnlyList<Comment> comments = [];
            if (outcome == "fail")
            {
                var rounds = Feedback.ReviewRounds(await ctx.Jira.StatusHistoryAsync(ticket.Key), await ctx.Jira.CommentsAsync(ticket.Key),
                                                   await ctx.Jira.UsernameAsync());
                comments = rounds.Current?.Comments ?? [];
            }
            await Improvement.ReportReviewAsync(requestId, outcome, ticket.Key, version, comments);
        }
        catch (Exception err)   // the improvement layer must never break the review flow
        {
            log.Warning("couldn't report the review to Coolhand", new { ticket = ticket.Key, error = err.Message });
        }
    }

    /// <summary>
    /// A person assigned to a Revising ticket means to work on it, so the agent leaves it alone.
    ///
    /// Fail Review unassigns the ticket (a workflow post-function), so anyone assigned in
    /// Revising took it on after the review. Unassigning it hands it back: that change
    /// starts the revise run.
    /// </summary>
    static async Task<bool> AssignedToAPersonAsync(Context ctx, Ticket ticket) =>
        ticket.Status == Revising && ticket.Assignee is not null && ticket.Assignee != await ctx.Jira.UsernameAsync();

    /// <summary>Claim the ticket and start a generate run (Ready, Generating) or a revise run (Revising).</summary>
    public static async Task<string> StartRunAsync(Context ctx, Ticket ticket, string trigger)
    {
        var settings = ctx.Settings;
        var mode = ticket.Status == Revising ? "revise" : "generate";
        if (await AssignedToAPersonAsync(ctx, ticket))
        {
            log.Info("assigned to a person; not starting a run", new { ticket = ticket.Key, assignee = ticket.Assignee });
            return "assigned to a person";
        }
        var runId = Guid.NewGuid();
        Coord.ClaimResult claim;
        await using (var conn = await ctx.ConnectAsync())
        {
            var entered = await ctx.Jira.StatusEnteredAtAsync(ticket.Key);
            var failures = await Coord.FailuresSinceAsync(conn, ticket.Id, entered);
            if (failures > settings.FailedAttemptLimit)
            {
                log.Warning("failed-attempt cutoff reached; not starting a run", new { ticket = ticket.Key, failures });
                return "cutoff";
            }
            claim = await Coord.ClaimAsync(conn, ticket.Id, ticket.Key, runId, settings.InstanceId, settings.ClaimExpiry);
            if (!claim.Won) return "already claimed";
            // The ticket was read before the claim. If another run finished and released its
            // claim in between, the ticket may have moved on (for example to In Review), so
            // check again before doing any work.
            var fresh = await ctx.Jira.GetTicketAsync(ticket.Key);
            if (fresh.Status != ticket.Status || await AssignedToAPersonAsync(ctx, fresh))
            {
                await Coord.ReleaseAsync(conn, ticket.Id, runId);
                log.Info("ticket changed before the run started; claim released",
                         new { ticket = ticket.Key, was = ticket.Status, now = fresh.Status, assignee = fresh.Assignee });
                return "ticket changed; not starting";
            }
            ticket = fresh;
            await Coord.StartRunAsync(conn, runId, ticket.Id, ticket.Key, mode, trigger, entered, settings.InstanceId);
            if (claim.TookOverExpiredRun is not null)
                await Run.MirrorFailuresAsync(ctx, conn, ticket);
        }

        log.Info("claimed", new
        {
            ticket = ticket.Key, run_id = runId.ToString(), trigger, mode, status = ticket.Status,
            took_over = claim.TookOverExpiredRun?.ToString() ?? "",
        });
        if (ticket.Status == Ready)
        {
            // The listener makes this move itself (no Jira Automation): about 3 seconds.
            await ctx.Jira.TransitionAsync(ticket.Key, "Begin Generation");
            ticket = await ctx.Jira.GetTicketAsync(ticket.Key);
        }
        var started = ticket;
        ctx.Background.Submit("run", started, () => Run.RunAgentAsync(ctx, started, runId));
        return $"started {mode} run";
    }
}

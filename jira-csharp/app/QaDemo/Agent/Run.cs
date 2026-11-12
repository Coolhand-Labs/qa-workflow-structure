using System.Globalization;
using Npgsql;
using QaDemo.Jira;

namespace QaDemo.Agent;

/// <summary>
/// One stateless agent run: claim already won, produce and post a plan, release.
///
/// Called by the listener (webhook path) and by the poller. Nothing stays resident when
/// it ends. See "Triggering and recovery" in the plan.
///
/// Two modes, chosen by the ticket's status:
///   generate  (Generating)  write a plan from the story; Submit for Review
///   revise    (Revising)    revise the latest plan from the review comments; Resubmit for Review
/// </summary>
public static class Run
{
    static readonly Log log = Log.Get("agent.run");

    const string Generating = "Generating", Revising = "Revising";
    static readonly Dictionary<string, string> NextTransition = new()
    {
        [Generating] = "Submit for Review",
        [Revising] = "Resubmit for Review",
    };

    public const string MissingCriteriaComment =
        "This story has no acceptance criteria, so the test plan was written from the story text and the "
        + "compliance rules alone. Adding acceptance criteria would make the next plan more specific. "
        + "(Posted by the test plan agent; this is not review feedback.)";

    public static string NoFeedbackComment(int version) =>
        $"Plan version {version} failed review, but there are no review comments from that review, so I can't "
        + "tell what to change. Please add a comment saying what the plan needs, then use Fail Review again. "
        + $"Plan version {version} is unchanged. (Posted by the test plan agent.)";

    static string Utc(DateTimeOffset at, string format) => at.UtcDateTime.ToString(format, CultureInfo.InvariantCulture) + " UTC";

    /// <summary>Run the agent for a ticket in Generating or Revising. Returns the run outcome.</summary>
    public static async Task<string> RunAgentAsync(Context ctx, Ticket ticket, Guid runId)
    {
        var jira = ctx.Jira;
        await using var conn = await ctx.ConnectAsync();
        var started = DateTimeOffset.UtcNow;
        try
        {
            await jira.SetFieldsAsync(ticket.Key, new Dictionary<string, object?> { ["agent_run_id"] = runId.ToString(), ["agent_started_at"] = started });
            await TakeAssignmentAsync(jira, ticket);

            Generate.Revision? revision = null;
            if (ticket.Status == Revising)
            {
                // A ticket moved to Revising by hand before it ever had a plan gets a first
                // plan, written as a generate run would.
                if (await Coord.LatestPlanVersionAsync(conn, ticket.Id) is (int version, string attachmentId))
                {
                    var rounds = Feedback.ReviewRounds(await jira.StatusHistoryAsync(ticket.Key), await jira.CommentsAsync(ticket.Key),
                                                       await jira.UsernameAsync());
                    if (rounds.Current is null || rounds.Current.Comments.Count == 0)
                        return await AskForFeedbackAsync(ctx, conn, ticket, runId, version);
                    revision = new Generate.Revision(Plan.ParsePlan(await jira.AttachmentAsync(attachmentId)), version,
                                                     rounds.Current.Comments, rounds.Earlier);
                }
            }

            var result = await Generate.GeneratePlanAsync(ticket, ctx.Llm, ctx.Settings.MaxIterations, ctx.Settings.TimeBudgetSeconds,
                                                          revision: revision);

            // Late-finisher check: only the run that still holds the claim may write.
            if (!await Coord.HoldsClaimAsync(conn, ticket.Id, runId))
                return await LateFinishAsync(ctx, conn, ticket, runId);

            var next = await Coord.NextPlanVersionAsync(conn, ticket.Id);
            var generatedAt = Utc(DateTimeOffset.UtcNow, "yyyy-MM-dd HH:mm");
            var markdown = Plan.Assemble(ticket.Key, ticket.Summary, next, generatedAt, result.Sections, result.Blockers, result.Minors,
                                         result.PolicyConflicts);
            var filename = $"test-plan-{ticket.Key}-v{next}.md";
            var newAttachment = await jira.AttachAsync(ticket.Key, filename, System.Text.Encoding.UTF8.GetBytes(markdown));
            await Coord.RecordPlanVersionAsync(conn, ticket.Id, ticket.Key, next, runId, newAttachment, result.RequestId);

            await jira.AddCommentAsync(ticket.Key, Announcement(next, filename, result, revision));
            if (result.MissingCriteria && next == 1)
                await jira.AddCommentAsync(ticket.Key, MissingCriteriaComment);

            await jira.SetFieldsAsync(ticket.Key, new Dictionary<string, object?>
            {
                ["test_plan_version"] = next,
                ["critic_blockers_unresolved"] = result.Blockers.Count > 0 ? "true" : "false",
                ["agent_finished_at"] = DateTimeOffset.UtcNow,
            });
            await HandBackAsync(jira, ticket.Key);
            await jira.TransitionAsync(ticket.Key, NextTransition[ticket.Status]);
            var outcome = result.Blockers.Count > 0 ? "posted_with_blockers" : "posted";
            await Coord.ReleaseAsync(conn, ticket.Id, runId);
            await Coord.FinishRunAsync(conn, runId, outcome);
            log.Info("run finished", new
            {
                ticket = ticket.Key, run_id = runId.ToString(), outcome, mode = revision is not null ? "revise" : "generate", version = next,
                iterations = result.Iterations, policy_conflicts = result.PolicyConflicts.Count,
                seconds = (long)Math.Round((DateTimeOffset.UtcNow - started).TotalSeconds),
            });
            return outcome;
        }
        catch (Exception err)
        {
            // A crash leaves the claim in place on purpose: when it expires, the next
            // pickup records an expired-claim failure, which counts toward the
            // failed-attempt cutoff.
            log.Error("run crashed", new { ticket = ticket.Key, run_id = runId.ToString(), error = err.ToString() });
            await Coord.FinishRunAsync(conn, runId, "error");
            return "error";
        }
    }

    /// <summary>
    /// Assign the agent to the ticket while it works, but only if nobody is assigned.
    ///
    /// A person assigned to the ticket stays assigned. A ticket already assigned to the
    /// agent (left by a run that crashed) stays as it is. Assignment is for people to see
    /// who is working; the claim in Postgres decides who may write, so this never stops a run.
    /// </summary>
    public static async Task TakeAssignmentAsync(IJira jira, Ticket ticket)
    {
        if (ticket.Assignee is not null) return;
        try
        {
            await jira.AssignAsync(ticket.Key, await jira.UsernameAsync());
        }
        catch (Exception err)
        {
            log.Warning("couldn't assign the agent", new { ticket = ticket.Key, error = err.Message });
        }
    }

    /// <summary>
    /// Unassign the ticket before it goes to In Review, if the agent is still the assignee.
    /// Read fresh: if a person assigned themselves during the run, they keep it.
    /// </summary>
    public static async Task HandBackAsync(IJira jira, string key)
    {
        try
        {
            if ((await jira.GetTicketAsync(key)).Assignee == await jira.UsernameAsync())
                await jira.AssignAsync(key, null);
        }
        catch (Exception err)
        {
            log.Warning("couldn't unassign the agent", new { ticket = key, error = err.Message });
        }
    }

    public static string Announcement(int version, string filename, Generate.Result result, Generate.Revision? revision)
    {
        var text = $"Test plan version {version} is attached: [^{filename}].";
        if (revision is not null)
        {
            text = $"Test plan version {version} is attached: [^{filename}]. It revises version {revision.Version}.";
            var answers = new Dictionary<string, string>();
            foreach (var r in result.Responses) answers[r.Comment] = r.Text;
            var lines = new List<string>();
            foreach (var (id, comment) in Generate.CommentIds(revision.Comments).Zip(revision.Comments))
            {
                var excerpt = Py.Collapse(comment.Body);
                excerpt = Py.Len(excerpt) <= 120 ? excerpt : Py.Head(excerpt, 117) + "...";
                lines.Add($"* *{comment.Author}:* \"{excerpt}\"\n** {answers.GetValueOrDefault(id, "No response was given for this comment.")}");
            }
            text += "\n\nReview comments and how this version handles them:\n" + string.Join('\n', lines);
        }
        if (result.PolicyConflicts.Count > 0)
        {
            var warning = "*WARNING: this plan may be invalid.* It may conflict with DemoCare company policy:\n"
                          + string.Join('\n', result.PolicyConflicts.Select(c => $"* {c}"))
                          + "\nThe same list is at the top of the plan.";
            text = $"{warning}\n\n{text}";
        }
        if (result.Blockers.Count > 0)
        {
            text += $"\n\nThe self-check stopped after {result.Iterations} rounds with "
                    + $"{result.Blockers.Count} unresolved blocker(s), listed at the top of the plan.";
        }
        return text;
    }

    /// <summary>
    /// Fail Review with no comments: don't guess. Ask, keep the version, send it back to review.
    /// Not a failed attempt: the run finished and did what the plan says.
    /// </summary>
    static async Task<string> AskForFeedbackAsync(Context ctx, NpgsqlConnection conn, Ticket ticket, Guid runId, int version)
    {
        if (!await Coord.HoldsClaimAsync(conn, ticket.Id, runId))
            return await LateFinishAsync(ctx, conn, ticket, runId);
        await ctx.Jira.AddCommentAsync(ticket.Key, NoFeedbackComment(version));
        await ctx.Jira.SetFieldsAsync(ticket.Key, new Dictionary<string, object?> { ["agent_finished_at"] = DateTimeOffset.UtcNow });
        await HandBackAsync(ctx.Jira, ticket.Key);
        await ctx.Jira.TransitionAsync(ticket.Key, NextTransition[Revising]);
        await Coord.ReleaseAsync(conn, ticket.Id, runId);
        await Coord.FinishRunAsync(conn, runId, "asked_for_feedback");
        log.Info("run finished", new { ticket = ticket.Key, run_id = runId.ToString(), outcome = "asked_for_feedback", version });
        return "asked_for_feedback";
    }

    static async Task<string> LateFinishAsync(Context ctx, NpgsqlConnection conn, Ticket ticket, Guid runId)
    {
        var when = Utc(DateTimeOffset.UtcNow, "yyyy-MM-dd HH:mm:ss");
        log.Warning("late finish: claim lost, output discarded", new { ticket = ticket.Key, run_id = runId.ToString() });
        await Coord.RecordFailureAsync(conn, ticket.Id, ticket.Key, runId, "late_finish");
        await Coord.FinishRunAsync(conn, runId, "late_finish");
        await MirrorFailuresAsync(ctx, conn, ticket);
        await ctx.Jira.AddCommentAsync(ticket.Key, $"An agent run ({runId}) finished at {when} after its claim had expired, so its "
                                                   + "plan was discarded. Another run has taken over. (Posted by the test plan agent.)");
        await ctx.SendEmail(ctx.Settings.OpsEmail, $"Late finish on {ticket.Key}",
                            $"Agent run {runId} on {ticket.Key} finished at {when} after its claim expired. Its output was discarded.");
        return "late_finish";
    }

    /// <summary>Copy the failed-attempt count for the ticket's current status window to Jira, for people to see.</summary>
    public static async Task MirrorFailuresAsync(Context ctx, NpgsqlConnection conn, Ticket ticket)
    {
        try
        {
            var count = await Coord.FailuresSinceAsync(conn, ticket.Id, await ctx.Jira.StatusEnteredAtAsync(ticket.Key));
            await ctx.Jira.SetFieldsAsync(ticket.Key, new Dictionary<string, object?> { ["failed_attempt_count"] = count });
        }
        catch (Exception err)   // visibility only; never let it stop a run
        {
            log.Warning("couldn't update failed_attempt_count", new { ticket = ticket.Key, error = err.Message });
        }
    }
}

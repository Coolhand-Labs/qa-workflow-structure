using QaDemo.Jira;

namespace QaDemo.Agent;

/// <summary>
/// Which Jira comments count as review feedback. See "Feedback source" in the plan.
///
/// A comment counts if it was written during the latest In Review window (from
/// entering In Review to Fail Review) and not by the agent's service account. Earlier
/// windows' comments, and the agent's answers to them, are passed to a revise run as
/// history only.
///
/// Everything here is computed from Jira's status history and comments, so it stays
/// correct when someone moves a ticket by hand.
/// </summary>
public static class Feedback
{
    const string InReview = "In Review", Revising = "Revising";

    /// <summary>
    /// A comment typed on the Fail Review screen is saved with the transition, so its
    /// timestamp can land a moment after the status change.
    /// </summary>
    public static readonly TimeSpan ScreenCommentSlack = TimeSpan.FromSeconds(10);

    /// <param name="Comments">Human review comments in this In Review window.</param>
    /// <param name="Responses">The agent's comments while revising for this round.</param>
    public sealed record Round(IReadOnlyList<Comment> Comments, IReadOnlyList<Comment> Responses)
    {
        public bool Equals(Round? other) =>
            other is not null && Comments.SequenceEqual(other.Comments) && Responses.SequenceEqual(other.Responses);

        public override int GetHashCode() => HashCode.Combine(Comments.Count, Responses.Count);
    }

    /// <param name="Current">
    /// The In Review window that the latest Fail Review closed; null when the ticket's
    /// latest status change isn't In Review -> Revising (for example, someone moved it to
    /// Revising by hand).
    /// </param>
    public sealed record Rounds(Round? Current, IReadOnlyList<Round> Earlier);

    public static Rounds ReviewRounds(IReadOnlyList<StatusChange> history, IReadOnlyList<Comment> comments, string agentUsername)
    {
        // (entered In Review, entered Revising, left Revising or null)
        var windows = new List<(DateTimeOffset Start, DateTimeOffset FailedAt, DateTimeOffset? RevisedUntil)>();
        DateTimeOffset? enteredReview = null;
        foreach (var change in history)
        {
            if (change.ToStatus == InReview)
            {
                enteredReview = change.At;
                if (windows.Count > 0 && windows[^1].RevisedUntil is null)
                    windows[^1] = windows[^1] with { RevisedUntil = change.At };
            }
            else if (change.FromStatus == InReview && change.ToStatus == Revising && enteredReview is { } start)
            {
                windows.Add((start, change.At, null));
                enteredReview = null;
            }
        }

        var rounds = new List<Round>();
        foreach (var (start, failedAt, revisedUntil) in windows)
        {
            var end = failedAt + ScreenCommentSlack;
            rounds.Add(new Round(
                comments.Where(c => c.Author != agentUsername && start <= c.Created && c.Created <= end).ToList(),
                comments.Where(c => c.Author == agentUsername && failedAt <= c.Created
                                    && (revisedUntil is null || c.Created <= revisedUntil)).ToList()));
        }

        var latest = history.Count > 0 ? history[^1] : null;
        var closedByFail = latest is not null && latest.FromStatus == InReview && latest.ToStatus == Revising;
        if (!closedByFail || rounds.Count == 0) return new Rounds(null, rounds);
        return new Rounds(rounds[^1], rounds[..^1]);
    }
}

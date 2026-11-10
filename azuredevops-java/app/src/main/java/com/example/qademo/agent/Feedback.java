package com.example.qademo.agent;

import com.example.qademo.tickets.Comment;
import com.example.qademo.tickets.StatusChange;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;

/**
 * Which ticket comments count as review feedback. See "Feedback source" in the plan.
 *
 * <p>A comment counts if it was written during the latest In Review window
 * (from entering In Review to Fail Review) and not by the agent (its
 * comments start with a marker line). Earlier windows' comments, and the agent's answers to them, are
 * passed to a revise run as history only.
 *
 * <p>Everything here is computed from the ticket's status history and comments, so it
 * stays correct when someone moves a ticket by hand.
 */
public final class Feedback {
    static final String IN_REVIEW = "In Review", REVISING = "Revising";

    // A comment typed on the Fail Review screen is saved with the transition, so
    // its timestamp can land a moment after the status change.
    static final Duration SCREEN_COMMENT_SLACK = Duration.ofSeconds(10);

    private Feedback() {}

    /** comments: human review comments in this In Review window; responses: the agent's comments while revising for it. */
    public record Round(List<Comment> comments, List<Comment> responses) {}

    /** current is null when the ticket's latest status change isn't In Review -> Revising. */
    public record Rounds(Round current, List<Round> earlier) {}

    private record Window(Instant enteredReview, Instant failedAt, Instant revisedUntil) {}

    /**
     * The current round is the In Review window that the latest Fail Review
     * closed; it is null when the ticket's latest status change isn't
     * In Review -> Revising (for example, someone moved it to Revising by hand).
     */
    public static Rounds reviewRounds(List<StatusChange> history, List<Comment> comments, String agentUsername) {
        List<Window> windows = new ArrayList<>();
        Instant enteredReview = null;
        for (StatusChange change : history) {
            if (IN_REVIEW.equals(change.toStatus())) {
                enteredReview = change.at();
                if (!windows.isEmpty() && windows.getLast().revisedUntil() == null) {
                    Window last = windows.removeLast();
                    windows.add(new Window(last.enteredReview(), last.failedAt(), change.at()));
                }
            } else if (IN_REVIEW.equals(change.fromStatus()) && REVISING.equals(change.toStatus()) && enteredReview != null) {
                windows.add(new Window(enteredReview, change.at(), null));
                enteredReview = null;
            }
        }

        List<Round> rounds = new ArrayList<>();
        for (Window w : windows) {
            Instant end = w.failedAt().plus(SCREEN_COMMENT_SLACK);
            rounds.add(new Round(
                    comments.stream().filter(c -> !c.author().equals(agentUsername)
                                                  && !c.created().isBefore(w.enteredReview()) && !c.created().isAfter(end)).toList(),
                    comments.stream().filter(c -> c.author().equals(agentUsername) && !c.created().isBefore(w.failedAt())
                                                  && (w.revisedUntil() == null || !c.created().isAfter(w.revisedUntil()))).toList()));
        }

        StatusChange latest = history.isEmpty() ? null : history.getLast();
        boolean closedByFail = latest != null && IN_REVIEW.equals(latest.fromStatus()) && REVISING.equals(latest.toStatus());
        if (!closedByFail || rounds.isEmpty()) return new Rounds(null, rounds);
        return new Rounds(rounds.getLast(), rounds.subList(0, rounds.size() - 1));
    }
}

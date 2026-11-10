package com.example.qademo.agent;

import com.example.qademo.Config;
import com.example.qademo.Coord;
import com.example.qademo.Log;
import com.example.qademo.Py;
import com.example.qademo.agent.Generate.Result;
import com.example.qademo.agent.Generate.Revision;
import com.example.qademo.tickets.Comment;
import com.example.qademo.tickets.TicketSystem;
import com.example.qademo.tickets.Ticket;
import com.example.qademo.listener.Dispatch.Context;
import jakarta.mail.Message;
import jakarta.mail.MessagingException;
import jakarta.mail.Session;
import jakarta.mail.Transport;
import jakarta.mail.internet.InternetAddress;
import jakarta.mail.internet.MimeMessage;

import java.io.PrintWriter;
import java.io.StringWriter;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Properties;
import java.util.UUID;

/**
 * One stateless agent run: claim already won, produce and post a plan, release.
 *
 * <p>Called by the listener (webhook path) and by the poller. Nothing stays
 * resident when it ends. See "Triggering and recovery" in the plan.
 *
 * <p>Two modes, chosen by the ticket's status:
 * <ul>
 *   <li>generate (Generating): write a plan from the story; Submit for Review
 *   <li>revise (Revising): revise the latest plan from the review comments; Resubmit for Review
 * </ul>
 */
public final class Run {
    private static final Log log = Log.get("agent.run");

    static final String GENERATING = "Generating", REVISING = "Revising";
    static final Map<String, String> NEXT_TRANSITION = Map.of(GENERATING, "Submit for Review", REVISING, "Resubmit for Review");
    private static final DateTimeFormatter MINUTES = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm 'UTC'").withZone(ZoneOffset.UTC);
    private static final DateTimeFormatter SECONDS = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss 'UTC'").withZone(ZoneOffset.UTC);

    public static final String MISSING_CRITERIA_COMMENT =
            "This story has no acceptance criteria, so the test plan was written from the story text and the "
            + "compliance rules alone. Adding acceptance criteria would make the next plan more specific. "
            + "(Posted by the test plan agent; this is not review feedback.)";

    public static String noFeedbackComment(int version) {
        return "Plan version " + version + " failed review, but there are no review comments from that review, so I can't "
               + "tell what to change. Please add a comment saying what the plan needs, then use Fail Review again. "
               + "Plan version " + version + " is unchanged. (Posted by the test plan agent.)";
    }

    private Run() {}

    /**
     * Read the shared prompts, schemas and agent settings (shared/agent/) now. The listener calls this at startup.
     *
     * <p>They are held in static fields, so without this they were first read by the first run. If the folder
     * couldn't be read then (for example, a bind mount left empty after the folder was replaced on the host),
     * the class failed to load and every later run in that JVM failed too, until a restart. Loading at startup
     * makes a missing folder stop the listener with a clear error, and keeps a later change on the host from
     * reaching a running listener. generator/ is still read on every run, so a merged change takes effect
     * without a restart.
     */
    public static void loadSharedMaterial() {
        Objects.requireNonNull(Generate.CRITIC_SEVERITY, "critic_severity missing from shared/agent/agent.json");
        Objects.requireNonNull(Generate.CRITIC_SYSTEM);
        Objects.requireNonNull(Llm.METADATA_BLOCK);
        Objects.requireNonNull(Improvement.WORKLOAD, "coolhand.workload missing from shared/agent/agent.json");
    }

    /** Run the agent for a ticket in Generating or Revising. Returns the run outcome. */
    public static String runAgent(Context ctx, Ticket ticket, UUID runId) {
        TicketSystem tickets = ctx.tickets();
        Instant started = Instant.now();
        try (Connection conn = ctx.connect()) {
            try {
                // The agent never assigns itself (it acts as the token's owner, a real person); these fields
                // show people which run is working.
                tickets.setFields(ticket.key(), fields("agent_run_id", runId.toString(), "agent_started_at", started));

                Revision revision = null;
                if (ticket.status().equals(REVISING)) {
                    Coord.PlanVersion latest = Coord.latestPlanVersion(conn, ticket.id());
                    // A ticket moved to Revising by hand before it ever had a plan gets
                    // a first plan, written as a generate run would.
                    if (latest != null) {
                        Feedback.Rounds rounds = Feedback.reviewRounds(tickets.statusHistory(ticket.key()), tickets.comments(ticket.key()),
                                                                      tickets.username());
                        if (rounds.current() == null || rounds.current().comments().isEmpty()) {
                            return askForFeedback(ctx, conn, ticket, runId, latest.version());
                        }
                        revision = new Revision(Plan.parsePlan(tickets.attachment(latest.attachmentId())), latest.version(),
                                                rounds.current().comments(), rounds.earlier());
                    }
                }

                Result result = Generate.generatePlan(ticket, ctx.llm(), ctx.settings().maxIterations(),
                                                      ctx.settings().timeBudgetS(), () -> System.nanoTime() / 1e9, revision);

                // Late-finisher check: only the run that still holds the claim may write.
                if (!Coord.holdsClaim(conn, ticket.id(), runId)) return lateFinish(ctx, conn, ticket, runId);

                int version = Coord.nextPlanVersion(conn, ticket.id());
                String generatedAt = MINUTES.format(Instant.now());
                String markdown = Plan.assemble(ticket.key(), ticket.summary(), version, generatedAt, result.sections(),
                                                result.blockers(), result.minors(), result.policyConflicts());
                String filename = "test-plan-" + ticket.key() + "-v" + version + ".md";
                String attachmentId = tickets.attach(ticket.key(), filename, markdown.getBytes(StandardCharsets.UTF_8));
                Coord.recordPlanVersion(conn, ticket.id(), ticket.key(), version, runId, attachmentId, result.requestId());

                tickets.addComment(ticket.key(), announcement(version, filename, tickets.attachmentLink(attachmentId, filename),
                                                              result, revision));
                if (result.missingCriteria() && version == 1) tickets.addComment(ticket.key(), MISSING_CRITERIA_COMMENT);

                tickets.setFields(ticket.key(), fields(
                        "test_plan_version", version,
                        "critic_blockers_unresolved", result.blockers().isEmpty() ? "false" : "true",
                        "agent_finished_at", Instant.now()));
                tickets.transition(ticket.key(), NEXT_TRANSITION.get(ticket.status()));
                String outcome = result.blockers().isEmpty() ? "posted" : "posted_with_blockers";
                Coord.release(conn, ticket.id(), runId);
                Coord.finishRun(conn, runId, outcome);
                log.info("run finished", Log.fields(
                        "ticket", ticket.key(), "run_id", runId.toString(), "outcome", outcome,
                        "mode", revision != null ? "revise" : "generate", "version", version, "iterations", result.iterations(),
                        "policy_conflicts", result.policyConflicts().size(),
                        "seconds", Math.round(Duration.between(started, Instant.now()).toMillis() / 1000.0)));
                return outcome;
            } catch (Throwable err) {
                // A crash leaves the claim in place on purpose: when it expires, the
                // next pickup records an expired-claim failure, which counts toward
                // the failed-attempt cutoff.
                // Throwable, not Exception: the run is submitted to an executor, which keeps
                // anything thrown in a Future nobody reads, so an Error (such as a class that
                // couldn't load) would otherwise end the run with nothing logged.
                log.error("run crashed", Log.fields("ticket", ticket.key(), "run_id", runId.toString(), "error", traceback(err)));
                Coord.finishRun(conn, runId, "error");
                return "error";
            }
        } catch (Throwable err) {   // the coordination database is down: the claim expires and the poller retries
            log.error("run crashed", Log.fields("ticket", ticket.key(), "run_id", runId.toString(), "error", traceback(err)));
            return "error";
        }
    }

    /** The comment posted with each plan version, in Markdown (the Jira demo posts the same text in Jira markup). */
    public static String announcement(int version, String filename, String link, Result result, Revision revision) {
        String attached = "Test plan version " + version + " is attached: [" + filename + "](" + link + ").";
        String text = attached;
        if (revision != null) {
            text = attached + " It revises version " + revision.version() + ".";
            Map<String, String> answers = new HashMap<>();
            result.responses().forEach(r -> answers.put(r.get("comment"), r.get("response")));
            List<String> lines = new ArrayList<>();
            List<String> ids = Generate.commentIds(revision.comments());
            for (int i = 0; i < ids.size(); i++) {
                Comment comment = revision.comments().get(i);
                String excerpt = Py.collapse(comment.body());
                if (excerpt.codePointCount(0, excerpt.length()) > 120) {   // Python counts code points
                    excerpt = excerpt.substring(0, excerpt.offsetByCodePoints(0, 117)) + "...";
                }
                lines.add("- **" + comment.author() + ":** \"" + excerpt + "\"\n  - "
                          + answers.getOrDefault(ids.get(i), "No response was given for this comment."));
            }
            text += "\n\nReview comments and how this version handles them:\n" + String.join("\n", lines);
        }
        if (!result.policyConflicts().isEmpty()) {
            String warning = "**WARNING: this plan may be invalid.** It may conflict with DemoCare company policy:\n"
                             + String.join("\n", result.policyConflicts().stream().map(c -> "- " + c).toList())
                             + "\nThe same list is at the top of the plan.";
            text = warning + "\n\n" + text;
        }
        if (!result.blockers().isEmpty()) {
            text += "\n\nThe self-check stopped after " + result.iterations() + " rounds with "
                    + result.blockers().size() + " unresolved blocker(s), listed at the top of the plan.";
        }
        return text;
    }

    /**
     * Fail Review with no comments: don't guess. Ask, keep the version, send it back to review.
     *
     * <p>Not a failed attempt: the run finished and did what the plan says.
     */
    static String askForFeedback(Context ctx, Connection conn, Ticket ticket, UUID runId, int version) throws Exception {
        if (!Coord.holdsClaim(conn, ticket.id(), runId)) return lateFinish(ctx, conn, ticket, runId);
        ctx.tickets().addComment(ticket.key(), noFeedbackComment(version));
        ctx.tickets().setFields(ticket.key(), fields("agent_finished_at", Instant.now()));
        ctx.tickets().transition(ticket.key(), NEXT_TRANSITION.get(REVISING));
        Coord.release(conn, ticket.id(), runId);
        Coord.finishRun(conn, runId, "asked_for_feedback");
        log.info("run finished", Log.fields("ticket", ticket.key(), "run_id", runId.toString(),
                                            "outcome", "asked_for_feedback", "version", version));
        return "asked_for_feedback";
    }

    static String lateFinish(Context ctx, Connection conn, Ticket ticket, UUID runId) throws Exception {
        String when = SECONDS.format(Instant.now());
        log.warning("late finish: claim lost, output discarded", Log.fields("ticket", ticket.key(), "run_id", runId.toString()));
        Coord.recordFailure(conn, ticket.id(), ticket.key(), runId, "late_finish");
        Coord.finishRun(conn, runId, "late_finish");
        mirrorFailures(ctx, conn, ticket);
        ctx.tickets().addComment(ticket.key(), "An agent run (" + runId + ") finished at " + when + " after its claim had expired, so its "
                                            + "plan was discarded. Another run has taken over. (Posted by the test plan agent.)");
        sendEmail(ctx.settings(), ctx.settings().opsEmail(), "Late finish on " + ticket.key(),
                  "Agent run " + runId + " on " + ticket.key() + " finished at " + when + " after its claim expired. Its output was discarded.");
        return "late_finish";
    }

    /** Copy the failed-attempt count for the ticket's current status window to the ticket, for people to see. */
    public static void mirrorFailures(Context ctx, Connection conn, Ticket ticket) {
        try {
            int count = Coord.failuresSince(conn, ticket.id(), ctx.tickets().statusEnteredAt(ticket.key()));
            ctx.tickets().setFields(ticket.key(), fields("failed_attempt_count", count));
        } catch (Exception err) {   // visibility only; never let it stop a run
            log.warning("couldn't update failed_attempt_count", Log.fields("ticket", ticket.key(), "error", String.valueOf(err.getMessage())));
        }
    }

    public static void sendEmail(Config settings, String to, String subject, String body) {
        Properties props = new Properties();
        props.put("mail.smtp.host", settings.smtpHost());
        props.put("mail.smtp.port", String.valueOf(settings.smtpPort()));
        props.put("mail.smtp.connectiontimeout", "10000");
        props.put("mail.smtp.timeout", "10000");
        try {
            MimeMessage message = new MimeMessage(Session.getInstance(props));
            message.setFrom(new InternetAddress("qa-agent@example.com"));
            message.setRecipients(Message.RecipientType.TO, to);
            message.setSubject(subject, "utf-8");
            message.setText(body, "utf-8");
            Transport.send(message);
        } catch (MessagingException err) {
            log.error("couldn't send email", Log.fields("subject", subject, "error", String.valueOf(err.getMessage())));
        }
    }

    private static Map<String, Object> fields(Object... keysAndValues) {
        Map<String, Object> out = new LinkedHashMap<>();
        for (int i = 0; i < keysAndValues.length; i += 2) out.put((String) keysAndValues[i], keysAndValues[i + 1]);
        return out;
    }

    private static String traceback(Throwable err) {
        StringWriter out = new StringWriter();
        err.printStackTrace(new PrintWriter(out));
        String[] lines = out.toString().split("\n");
        return String.join("\n", java.util.Arrays.copyOf(lines, Math.min(lines.length, 12)));
    }
}

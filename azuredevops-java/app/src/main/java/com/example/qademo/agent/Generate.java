package com.example.qademo.agent;

import com.example.qademo.Json;
import com.example.qademo.Log;
import com.example.qademo.Py;
import com.example.qademo.Shared;
import com.example.qademo.agent.Feedback.Round;
import com.example.qademo.agent.Plan.Finding;
import com.example.qademo.tickets.Comment;
import com.example.qademo.tickets.Ticket;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.function.DoubleSupplier;
import java.util.stream.Collectors;
import java.util.stream.Stream;

/**
 * Turn a story into a checked test plan.
 *
 * <p>Stages (see "Agent design" in the plan):
 * <ol>
 *   <li>Gather context: the story, its acceptance criteria, and the generator
 *       material in generator/ (templates, compliance rules, criteria,
 *       examples, memory).
 *   <li>Generate the sections in dependency order, or in revise mode, revise
 *       the current plan version from the review comments.
 *   <li>Self-validate: deterministic structural checks, then a separate critic
 *       call. Blockers trigger a fix round that changes only flagged sections,
 *       bounded by an iteration cap and a time budget.
 * </ol>
 */
public final class Generate {
    private static final Log log = Log.get("agent.generate");

    // A Flag never triggers a fix round (the story itself may ask for the
    // conflict); it is shown at the very top of the plan for the reviewer.
    public static final JsonNode CRITIC_SEVERITY = Shared.AGENT.get("critic_severity");

    // The prompts and output schemas are in shared/agent/, read by both runtimes.
    // Property order in the sections schema is the dependency order: each
    // section feeds the next.
    public static final ObjectNode SECTIONS_SCHEMA = Shared.schema("sections");
    public static final ObjectNode REVISION_SCHEMA = Shared.schema("revision");
    public static final ObjectNode CRITIC_SCHEMA = Shared.schema("critic");
    public static final String GENERATOR_SYSTEM = Shared.prompt("generator-system");
    public static final String CRITIC_SYSTEM = Shared.prompt("critic-system");

    private Generate() {}

    /** Revise-mode input: the plan the reviewer read and what they said about it. */
    public record Revision(Map<String, String> sections, int version,
                           List<Comment> comments,          // this round's review comments: the changes to make
                           List<Round> earlierRounds) {}    // history only

    /**
     * blockers: unresolved at the cap or time budget. responses: revise mode, {"comment": "R1", "response": ...}.
     * requestId: the Claude call that last changed the sections; Coolhand feedback attaches here.
     * policyConflicts: shown first in the plan and the ticket comment.
     */
    public record Result(Map<String, String> sections, List<Finding> blockers, List<Finding> minors, int iterations,
                         boolean missingCriteria, List<Map<String, String>> responses, String requestId,
                         List<String> policyConflicts) {}

    /** A model answer split into its text sections and the writer's declared policy conflicts. */
    private record Draft(Map<String, String> sections, List<String> policyConflicts) {
        static Draft of(ObjectNode answer) {
            Map<String, String> sections = new LinkedHashMap<>();
            answer.fields().forEachRemaining(e -> {
                if (!e.getKey().equals("policy_conflicts") && !e.getKey().equals("responses")) {
                    sections.put(e.getKey(), e.getValue().asText());
                }
            });
            return new Draft(sections, Json.strings(answer.get("policy_conflicts")));
        }
    }

    /** All of generator/, in a fixed order so the prompt cache stays valid. */
    public static String referenceMaterial() {
        return referenceMaterial(Shared.GENERATOR_DIR);
    }

    static String referenceMaterial(Path dir) {
        List<Path> files;
        try (Stream<Path> walk = Files.walk(dir)) {
            // Sorted by path parts, as Python sorts paths.
            files = walk.filter(p -> Files.isRegularFile(p) && p.getFileName().toString().endsWith(".md"))
                        .map(dir::relativize).sorted(Generate::compareParts).toList();
        } catch (IOException err) {
            throw new UncheckedIOException(err);
        }
        List<String> parts = new ArrayList<>();
        for (Path rel : files) {
            String name = rel.toString().replace('\\', '/');
            parts.add("<file path=\"generator/" + name + "\">\n" + Py.strip(Shared.read(dir.resolve(rel))) + "\n</file>");
        }
        return String.join("\n\n", parts);
    }

    private static int compareParts(Path a, Path b) {
        for (int i = 0; i < Math.min(a.getNameCount(), b.getNameCount()); i++) {
            int c = a.getName(i).toString().compareTo(b.getName(i).toString());
            if (c != 0) return c;
        }
        return Integer.compare(a.getNameCount(), b.getNameCount());
    }

    public static String storyTask(Ticket ticket, List<String> criteria) {
        String description = Py.strip(ticket.description());
        List<String> lines = new ArrayList<>(List.of("Story " + ticket.key() + ": " + ticket.summary(), "",
                                                     description.isEmpty() ? "(no description)" : description, ""));
        if (!criteria.isEmpty()) {
            lines.add("Acceptance criteria, numbered for your Covers lines:");
            for (int n = 1; n <= criteria.size(); n++) lines.add("AC" + n + ": " + criteria.get(n - 1));
        } else {
            lines.add("This story has no acceptance criteria. Don't invent any: work from the story itself and the compliance rules.");
        }
        return String.join("\n", lines);
    }

    public static String planText(Map<String, String> sections) {
        return Plan.GENERATION_ORDER.stream().map(name -> "<section name=\"" + name + "\">\n" + sections.get(name) + "\n</section>")
                                    .collect(Collectors.joining("\n\n"));
    }

    public static List<String> commentIds(List<Comment> comments) {
        List<String> ids = new ArrayList<>();
        for (int n = 1; n <= comments.size(); n++) ids.add("R" + n);
        return ids;
    }

    public static String revisionTask(String task, Revision revision) {
        List<String> lines = new ArrayList<>(List.of(task, "", "You are revising plan version " + revision.version()
                + ", which failed review. The current plan:", "", planText(revision.sections()), "",
                "Review comments from this round. These are the changes to make:"));
        List<String> ids = commentIds(revision.comments());
        for (int i = 0; i < ids.size(); i++) {
            Comment c = revision.comments().get(i);
            lines.add("<comment id=\"" + ids.get(i) + "\" author=\"" + c.author() + "\">\n" + Py.strip(c.body()) + "\n</comment>");
        }
        if (!revision.earlierRounds().isEmpty()) {
            lines.addAll(List.of("", "Earlier review rounds, for history only. Don't undo a fix made for them; "
                                     + "where an earlier comment conflicts with a newer one, the newer one wins."));
            int n = 1;
            for (Round round : revision.earlierRounds()) {
                for (Comment c : round.comments()) {
                    lines.add("<earlier_comment round=\"" + n + "\" author=\"" + c.author() + "\">\n" + Py.strip(c.body()) + "\n</earlier_comment>");
                }
                for (Comment c : round.responses()) {
                    lines.add("<earlier_agent_reply round=\"" + n + "\">\n" + Py.strip(c.body()) + "\n</earlier_agent_reply>");
                }
                n++;
            }
        }
        lines.addAll(List.of("", "Change what the comments require and anything that must change with it, so the sections stay "
                                 + "consistent. Return every other section exactly as it is. In responses, answer every comment "
                                 + "by its ID: what you changed, or why you didn't (for example, if it conflicts with a compliance rule)."));
        return String.join("\n", lines);
    }

    /**
     * The story plus every review comment so far, for the critic and fix rounds in revise mode.
     *
     * <p>Reviewers add requirements in comments (an insurer, a second patient), so
     * a plan that follows them must not be judged against the story alone.
     */
    public static String reviewContext(String task, Revision revision) {
        if (revision == null) return task;
        List<Comment> comments = new ArrayList<>();
        revision.earlierRounds().forEach(r -> comments.addAll(r.comments()));
        comments.addAll(revision.comments());
        List<String> lines = new ArrayList<>(List.of(task, "", "Review comments on earlier versions of this plan. They are requirements just like the story:"));
        for (Comment c : comments) {
            lines.add("<review_comment author=\"" + c.author() + "\">\n" + Py.strip(c.body()) + "\n</review_comment>");
        }
        return String.join("\n", lines);
    }

    public static Result generatePlan(Ticket ticket, Llm model, int maxIterations, double timeBudgetS) {
        return generatePlan(ticket, model, maxIterations, timeBudgetS, () -> System.nanoTime() / 1e9, null);
    }

    public static Result generatePlan(Ticket ticket, Llm model, int maxIterations, double timeBudgetS, DoubleSupplier clock,
                                      Revision revision) {
        double started = clock.getAsDouble();
        String reference = referenceMaterial();
        List<String> criteria = Plan.acceptanceCriteria(ticket.description());
        String task = storyTask(ticket, criteria);

        List<Map<String, String>> responses = new ArrayList<>();
        Draft draft;
        String requestId;
        if (revision == null) {
            Llm.Answer answer = model.complete(new Llm.Request("generate", GENERATOR_SYSTEM, reference, task, SECTIONS_SCHEMA));
            draft = Draft.of(answer.json());
            requestId = answer.requestId();
        } else {
            Llm.Answer answer = model.complete(new Llm.Request(
                    "revise", GENERATOR_SYSTEM, reference, revisionTask(task, revision), REVISION_SCHEMA));
            for (JsonNode r : answer.json().get("responses")) {
                Map<String, String> response = new LinkedHashMap<>();
                r.fields().forEachRemaining(e -> response.put(e.getKey(), e.getValue().asText()));
                responses.add(response);
            }
            draft = Draft.of(answer.json());
            requestId = answer.requestId();
        }
        String checkTask = reviewContext(task, revision);
        List<Finding> minors = new ArrayList<>();
        for (int iteration = 1; iteration <= maxIterations; iteration++) {
            List<Finding> blockers = Plan.structuralFindings(draft.sections(), criteria);
            List<Finding> flags = new ArrayList<>();
            if (blockers.isEmpty()) {
                Llm.Answer critic = model.complete(new Llm.Request(
                        "critic", CRITIC_SYSTEM, reference, checkTask + "\n\nThe plan to review:\n\n" + planText(draft.sections()), CRITIC_SCHEMA));
                List<Finding> found = new ArrayList<>();
                for (JsonNode f : critic.json().get("findings")) {
                    String check = f.get("check").asText();
                    found.add(new Finding(check, CRITIC_SEVERITY.get(check).asText(), f.get("section").asText(), f.get("finding").asText()));
                }
                blockers = found.stream().filter(f -> f.severity().equals("Blocker")).toList();
                minors = found.stream().filter(f -> f.severity().equals("Minor")).toList();
                flags = found.stream().filter(f -> f.severity().equals("Flag")).toList();
            }
            log.info("self-check", Log.fields("ticket", ticket.key(), "iteration", iteration,
                                              "blockers", blockers.size(), "minors", minors.size()));
            if (blockers.isEmpty()) {
                return result(draft, List.of(), minors, flags, iteration, criteria.isEmpty(), responses, requestId);
            }
            boolean outOfTime = clock.getAsDouble() - started > timeBudgetS;
            if (iteration == maxIterations || outOfTime) {
                log.warning("self-check limit reached with blockers", Log.fields(
                        "ticket", ticket.key(), "iteration", iteration, "out_of_time", outOfTime));
                return result(draft, blockers, minors, flags, iteration, criteria.isEmpty(), responses, requestId);
            }
            Llm.Answer fixed = fixRound(model, reference, checkTask, draft, blockers);
            draft = keepUnflagged(draft, Draft.of(fixed.json()), blockers);
            requestId = fixed.requestId();
        }
        throw new AssertionError("unreachable");
    }

    /** Both sources of policy conflicts go to the top: the writer's own and the critic's CR-6 flags. */
    private static Result result(Draft draft, List<Finding> blockers, List<Finding> minors, List<Finding> flags, int iteration,
                                 boolean missingCriteria, List<Map<String, String>> responses, String requestId) {
        Set<String> conflicts = new LinkedHashSet<>();
        for (String c : draft.policyConflicts()) {
            if (!Py.strip(c).isEmpty()) conflicts.add(Py.strip(c) + " (found by the plan writer)");
        }
        for (Finding f : flags) conflicts.add(f.finding() + " (found by the critic, " + f.section() + ")");
        return new Result(draft.sections(), blockers, minors, iteration, missingCriteria, responses, requestId, List.copyOf(conflicts));
    }

    /** Ask for fixes. */
    private static Llm.Answer fixRound(Llm model, String reference, String task, Draft draft, List<Finding> blockers) {
        Set<String> flagged = new TreeSet<>(Comparator.naturalOrder());
        blockers.forEach(f -> flagged.add(f.section()));
        String issues = blockers.stream().map(f -> "- " + f.check() + " in " + f.section() + ": " + f.finding())
                                .collect(Collectors.joining("\n"));
        String request = task + "\n\nYour current plan:\n\n" + planText(draft.sections()) + "\n\n"
                         + "These problems must be fixed:\n" + issues + "\n\n"
                         + "Change only these sections: " + String.join(", ", flagged) + ". Return every section; "
                         + "return the others exactly as they are.";
        return model.complete(new Llm.Request("fix", GENERATOR_SYSTEM, reference, request, SECTIONS_SCHEMA));
    }

    /** Keep every section nobody flagged exactly as it was. The writer re-declares policy conflicts for the whole plan on every call. */
    private static Draft keepUnflagged(Draft before, Draft fixed, List<Finding> blockers) {
        Set<String> flagged = new LinkedHashSet<>();
        blockers.forEach(f -> flagged.add(f.section()));
        Map<String, String> kept = new LinkedHashMap<>();
        before.sections().forEach((name, text) -> kept.put(name, flagged.contains(name) ? fixed.sections().get(name) : text));
        return new Draft(kept, fixed.policyConflicts());
    }
}

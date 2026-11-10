package com.example.qademo.agent;

import com.example.qademo.Py;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Test plan structure, deterministic checks, and assembly.
 *
 * <p>The agent generates sections in dependency order (Scope, Scenarios,
 * Preconditions, Actors and data, Teardown) and outputs them in the
 * template's reading order. Structural checks are plain code, not a model
 * call: objective and cheap. See generator/criteria/critic-checklist.md.
 */
public final class Plan {
    public static final List<String> GENERATION_ORDER = List.of("scope", "scenarios", "preconditions", "actors", "teardown");
    public static final List<Map.Entry<String, String>> TEMPLATE_ORDER = List.of(
            Map.entry("scope", "1. Scope"),
            Map.entry("preconditions", "2. Preconditions"),
            Map.entry("actors", "3. Test actors and data"),
            Map.entry("scenarios", "4. Test scenarios"),
            Map.entry("teardown", "5. Teardown"));
    public static final String POLICY_HEADING = "## WARNING: possible company policy conflicts";

    // Python's re semantics: Unicode \s, \d and \b; "." stops only at \n.
    private static final int RE = Pattern.UNICODE_CHARACTER_CLASS | Pattern.UNIX_LINES;
    private static final Pattern CRITERIA_HEADING = Pattern.compile("\\s*\\**acceptance criteria\\**\\s*:?\\s*",
                                                                    RE | Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);
    private static final Pattern BULLET = Pattern.compile("\\s*(?:[*\\-•]|\\d+[.)])\\s+(.*)", RE);
    private static final Pattern COVERS = Pattern.compile("\\*\\*Covers:\\*\\*(.*)", RE);
    private static final Pattern ACTORS = Pattern.compile("\\*\\*Actors:\\*\\*(.*)", RE);
    private static final Pattern MENTION_SPLIT = Pattern.compile(",| and ");

    private Plan() {}

    /** check is e.g. ST-2 or CR-1; severity "Blocker", "Minor" or "Flag"; section one of GENERATION_ORDER. */
    public record Finding(String check, String severity, String section, String finding) {}

    /** Bullets under an "Acceptance criteria" heading, in order (AC1, AC2, ...). */
    public static List<String> acceptanceCriteria(String description) {
        List<String> lines = Py.splitlines(description);
        int start = -1;
        for (int i = 0; i < lines.size(); i++) {
            if (CRITERIA_HEADING.matcher(lines.get(i)).matches()) {
                start = i;
                break;
            }
        }
        List<String> criteria = new ArrayList<>();
        if (start < 0) return criteria;
        for (String line : lines.subList(start + 1, lines.size())) {
            Matcher bullet = BULLET.matcher(line);
            if (bullet.lookingAt()) {
                criteria.add(Py.strip(bullet.group(1)));
            } else if (!Py.strip(line).isEmpty() && !criteria.isEmpty()) {
                break;
            }
        }
        return criteria;
    }

    public static List<String> actorNames(String actorsSection) {
        List<String> names = new ArrayList<>();
        for (String line : Py.splitlines(actorsSection)) {
            List<String> cells = new ArrayList<>();
            for (String cell : Py.strip(Py.strip(line), "|").split("\\|", -1)) cells.add(Py.strip(cell));
            String first = cells.getFirst();
            if (cells.size() >= 2 && !first.isEmpty() && !first.toLowerCase(Locale.ROOT).equals("actor") && !onlyChars(first, "-: ")) {
                names.add(Py.strip(first, "* "));
            }
        }
        return names;
    }

    private static boolean onlyChars(String s, String allowed) {
        return s.chars().allMatch(c -> allowed.indexOf(c) >= 0);
    }

    static List<String> findAll(Pattern pattern, String text) {
        List<String> out = new ArrayList<>();
        Matcher m = pattern.matcher(text);
        while (m.find()) out.add(m.group(1));
        return out;
    }

    public static Set<String> scenarioActorMentions(String scenarios, List<String> names) {
        String actorLines = String.join(" ", findAll(ACTORS, scenarios));
        Set<String> out = new HashSet<>();
        for (String n : names) if (actorLines.contains(n)) out.add(n);
        return out;
    }

    public static List<Finding> structuralFindings(Map<String, String> sections, List<String> criteria) {
        List<Finding> findings = new ArrayList<>();
        for (String name : GENERATION_ORDER) {
            String text = sections.get(name);
            if (text == null || Py.strip(text).isEmpty()) {
                findings.add(new Finding("ST-1", "Blocker", name, "The " + name + " section is empty."));
            }
        }

        String scenarios = sections.getOrDefault("scenarios", "");
        String covers = String.join(" ", findAll(COVERS, scenarios));
        for (int n = 1; n <= criteria.size(); n++) {
            if (!Pattern.compile("\\bAC" + n + "\\b", RE).matcher(covers).find()) {
                findings.add(new Finding("ST-2", "Blocker", "scenarios",
                                         "AC" + n + " (" + criteria.get(n - 1) + ") isn't in any scenario's Covers line."));
            }
        }

        List<String> names = actorNames(sections.getOrDefault("actors", ""));
        Set<String> used = scenarioActorMentions(scenarios, names);
        for (String line : findAll(ACTORS, scenarios)) {
            for (String part : MENTION_SPLIT.split(line, -1)) {
                String mention = Py.strip(part, " .");
                if (mention.isEmpty()) continue;
                if (!mention.toLowerCase(Locale.ROOT).equals("none") && !mention.equals("-") && !names.contains(mention)) {
                    findings.add(new Finding("ST-3", "Blocker", "actors",
                                             "Scenario actor " + Py.repr(mention) + " isn't defined in Test actors and data."));
                }
            }
        }
        String teardown = sections.getOrDefault("teardown", "");
        for (String name : names) {
            if (!used.contains(name)) {
                findings.add(new Finding("ST-4", "Blocker", "actors", "Actor " + Py.repr(name) + " isn't used by any scenario."));
            }
            if (!teardown.contains(name)) {
                findings.add(new Finding("ST-5", "Blocker", "teardown", "Actor " + Py.repr(name) + " isn't removed in Teardown."));
            }
        }
        return dedupe(findings);
    }

    private static List<Finding> dedupe(List<Finding> findings) {
        Set<List<String>> seen = new LinkedHashSet<>();
        List<Finding> out = new ArrayList<>();
        for (Finding f : findings) {
            if (seen.add(List.of(f.check(), f.finding()))) out.add(f);
        }
        return out;
    }

    public static String assemble(String ticketKey, String summary, int version, String generatedAt, Map<String, String> sections,
                                  List<Finding> blockers, List<Finding> minors, List<String> policyConflicts) {
        List<String> out = new ArrayList<>(List.of("# Test plan: " + ticketKey + " " + summary, "",
                "**Story:** " + ticketKey + " · **Plan version:** " + version + " · **Generated:** " + generatedAt, ""));
        if (!policyConflicts.isEmpty()) {
            out.addAll(List.of(POLICY_HEADING, "",
                    "**This plan may be invalid.** The story, a review comment or the plan treats as allowed something "
                    + "DemoCare company policy forbids. Check each item before passing this plan.", ""));
            policyConflicts.forEach(c -> out.add("- " + c));
            out.add("");
        }
        if (!blockers.isEmpty()) {
            out.addAll(List.of("## Unresolved critic blockers", "",
                    "The self-check reached its limit with these blockers remaining. The reviewer decides whether they matter.", ""));
            blockers.forEach(f -> out.add(bullet(f)));
            out.add("");
        }
        for (Map.Entry<String, String> entry : TEMPLATE_ORDER) {
            out.addAll(List.of("## " + entry.getValue(), "", Py.strip(sections.get(entry.getKey())), ""));
        }
        List<String> notes = new ArrayList<>(minors.stream().map(Plan::bullet).toList());
        String extra = Py.strip(Objects.requireNonNullElse(sections.get("reviewer_notes"), ""));
        if (!extra.isEmpty() && !extra.toLowerCase(Locale.ROOT).equals("none")) notes.add(extra);
        out.addAll(List.of("## Reviewer notes", "", notes.isEmpty() ? "None." : String.join("\n", notes), ""));
        return String.join("\n", out);
    }

    private static String bullet(Finding f) {
        return "- **" + f.check() + "** (" + f.section() + "): " + f.finding();
    }

    /**
     * Split a posted plan back into its sections, the inverse of assemble().
     *
     * <p>A revise run starts from the plan version the reviewer read, as stored
     * in the ticket. The Unresolved critic blockers and Reviewer notes sections are
     * recomputed on every run, as are the policy conflicts, so they aren't returned.
     */
    public static Map<String, String> parsePlan(String markdown) {
        Map<String, String> headings = new LinkedHashMap<>();
        for (Map.Entry<String, String> entry : TEMPLATE_ORDER) headings.put("## " + entry.getValue(), entry.getKey());
        Map<String, String> sections = new LinkedHashMap<>();
        String current = null;
        List<String> lines = new ArrayList<>();
        List<String> all = new ArrayList<>(Py.splitlines(markdown));
        all.add("## end");
        for (String line : all) {
            if (line.startsWith("## ")) {
                if (current != null) sections.put(current, Py.strip(String.join("\n", lines)));
                current = headings.get(Py.strip(line));
                lines = new ArrayList<>();
            } else if (current != null) {
                lines.add(line);
            }
        }
        List<String> missing = GENERATION_ORDER.stream().filter(key -> !sections.containsKey(key)).toList();
        if (!missing.isEmpty()) throw new IllegalArgumentException("plan is missing sections: " + String.join(", ", missing));
        return sections;
    }
}

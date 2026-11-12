using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace QaDemo.Agent;

/// <summary>
/// Test plan structure, deterministic checks, and assembly.
///
/// The agent generates sections in dependency order (Scope, Scenarios, Preconditions,
/// Actors and data, Teardown) and outputs them in the template's reading order.
/// Structural checks are plain code, not a model call: objective and cheap. See
/// generator/criteria/critic-checklist.md.
/// </summary>
public static partial class Plan
{
    public static readonly IReadOnlyList<string> GenerationOrder = ["scope", "scenarios", "preconditions", "actors", "teardown"];

    public static readonly IReadOnlyList<(string Key, string Heading)> TemplateOrder =
    [
        ("scope", "1. Scope"),
        ("preconditions", "2. Preconditions"),
        ("actors", "3. Test actors and data"),
        ("scenarios", "4. Test scenarios"),
        ("teardown", "5. Teardown"),
    ];

    public const string PolicyHeading = "## WARNING: possible company policy conflicts";

    /// <param name="Check">e.g. ST-2 or CR-1</param>
    /// <param name="Severity">"Blocker", "Minor" or "Flag"</param>
    /// <param name="Section">one of GenerationOrder</param>
    public sealed record Finding(
        [property: JsonPropertyName("check")] string Check,
        [property: JsonPropertyName("severity")] string Severity,
        [property: JsonPropertyName("section")] string Section,
        [property: JsonPropertyName("finding")] string Text);

    [GeneratedRegex(@"^\s*\**acceptance criteria\**\s*:?\s*$", RegexOptions.IgnoreCase)]
    private static partial Regex CriteriaHeading();

    [GeneratedRegex(@"^\s*(?:[*\-•]|\d+[.)])\s+(.*)")]
    private static partial Regex Bullet();

    [GeneratedRegex(@"\*\*Actors:\*\*(.*)")]
    private static partial Regex ActorsLine();

    [GeneratedRegex(@"\*\*Covers:\*\*(.*)")]
    private static partial Regex CoversLine();

    [GeneratedRegex(",| and ")]
    private static partial Regex MentionSeparator();

    static List<string> FindAll(Regex regex, string text) => regex.Matches(text).Select(m => m.Groups[1].Value).ToList();

    /// <summary>Bullets under an "Acceptance criteria" heading, in order (AC1, AC2, ...).</summary>
    public static List<string> AcceptanceCriteria(string description)
    {
        var lines = Py.SplitLines(description);
        var start = lines.FindIndex(line => CriteriaHeading().IsMatch(line));
        if (start < 0) return [];
        var criteria = new List<string>();
        foreach (var line in lines.Skip(start + 1))
        {
            var bullet = Bullet().Match(line);
            if (bullet.Success) criteria.Add(Py.Strip(bullet.Groups[1].Value));
            else if (Py.Strip(line).Length > 0 && criteria.Count > 0) break;
        }
        return criteria;
    }

    public static List<string> ActorNames(string actorsSection)
    {
        var names = new List<string>();
        foreach (var line in Py.SplitLines(actorsSection))
        {
            var cells = Py.Strip(Py.Strip(line), "|").Split('|').Select(Py.Strip).ToList();
            if (cells.Count >= 2 && cells[0].Length > 0 && cells[0].ToLowerInvariant() != "actor" && !cells[0].All(c => "-: ".Contains(c)))
                names.Add(Py.Strip(cells[0], "* "));
        }
        return names;
    }

    static HashSet<string> ScenarioActorMentions(string scenarios, List<string> names)
    {
        var actorLines = string.Join(' ', FindAll(ActorsLine(), scenarios));
        return names.Where(n => actorLines.Contains(n, StringComparison.Ordinal)).ToHashSet();
    }

    static string Get(IReadOnlyDictionary<string, string> sections, string key) => sections.TryGetValue(key, out var value) ? value : "";

    public static List<Finding> StructuralFindings(IReadOnlyDictionary<string, string> sections, IReadOnlyList<string> criteria)
    {
        var findings = new List<Finding>();
        foreach (var name in GenerationOrder)
        {
            if (Py.Strip(Get(sections, name)).Length == 0)
                findings.Add(new Finding("ST-1", "Blocker", name, $"The {name} section is empty."));
        }

        var scenarios = Get(sections, "scenarios");
        var covers = string.Join(' ', FindAll(CoversLine(), scenarios));
        for (int n = 1; n <= criteria.Count; n++)
        {
            if (!Regex.IsMatch(covers, $@"\bAC{n}\b"))
                findings.Add(new Finding("ST-2", "Blocker", "scenarios", $"AC{n} ({criteria[n - 1]}) isn't in any scenario's Covers line."));
        }

        var names = ActorNames(Get(sections, "actors"));
        var used = ScenarioActorMentions(scenarios, names);
        foreach (var line in FindAll(ActorsLine(), scenarios))
        {
            var mentions = MentionSeparator().Split(line).Where(m => Py.Strip(m, " .").Length > 0).Select(m => Py.Strip(m, " ."));
            foreach (var mention in mentions)
            {
                if (mention.ToLowerInvariant() is not ("none" or "-") && !names.Contains(mention))
                    findings.Add(new Finding("ST-3", "Blocker", "actors", $"Scenario actor {Py.Repr(mention)} isn't defined in Test actors and data."));
            }
        }
        var teardown = Get(sections, "teardown");
        foreach (var name in names)
        {
            if (!used.Contains(name))
                findings.Add(new Finding("ST-4", "Blocker", "actors", $"Actor {Py.Repr(name)} isn't used by any scenario."));
            if (!teardown.Contains(name, StringComparison.Ordinal))
                findings.Add(new Finding("ST-5", "Blocker", "teardown", $"Actor {Py.Repr(name)} isn't removed in Teardown."));
        }
        return Dedupe(findings);
    }

    static List<Finding> Dedupe(List<Finding> findings)
    {
        var seen = new HashSet<(string, string)>();
        return findings.Where(f => seen.Add((f.Check, f.Text))).ToList();
    }

    public static string Assemble(string ticketKey, string summary, int version, string generatedAt, IReadOnlyDictionary<string, string> sections,
                                  IReadOnlyList<Finding> blockers, IReadOnlyList<Finding> minors, IReadOnlyList<string>? policyConflicts = null)
    {
        var output = new List<string> { $"# Test plan: {ticketKey} {summary}", "",
                                        $"**Story:** {ticketKey} · **Plan version:** {version} · **Generated:** {generatedAt}", "" };
        if (policyConflicts is { Count: > 0 })
        {
            output.AddRange([PolicyHeading, "",
                "**This plan may be invalid.** The story, a review comment or the plan treats as allowed something "
                + "DemoCare company policy forbids. Check each item before passing this plan.", ""]);
            output.AddRange(policyConflicts.Select(c => $"- {c}"));
            output.Add("");
        }
        if (blockers.Count > 0)
        {
            output.AddRange(["## Unresolved critic blockers", "",
                "The self-check reached its limit with these blockers remaining. The reviewer decides whether they matter.", ""]);
            output.AddRange(blockers.Select(f => $"- **{f.Check}** ({f.Section}): {f.Text}"));
            output.Add("");
        }
        foreach (var (key, heading) in TemplateOrder)
            output.AddRange([$"## {heading}", "", Py.Strip(sections[key]), ""]);
        var notes = minors.Select(f => $"- **{f.Check}** ({f.Section}): {f.Text}").ToList();
        var extra = Py.Strip(Get(sections, "reviewer_notes"));
        if (extra.Length > 0 && extra.ToLowerInvariant() != "none") notes.Add(extra);
        output.AddRange(["## Reviewer notes", "", notes.Count > 0 ? string.Join('\n', notes) : "None.", ""]);
        return string.Join('\n', output);
    }

    /// <summary>
    /// Split a posted plan back into its sections, the inverse of Assemble().
    ///
    /// A revise run starts from the plan version the reviewer read, as stored in Jira.
    /// The Unresolved critic blockers and Reviewer notes sections are recomputed on every
    /// run, as are the policy conflicts, so they aren't returned.
    /// </summary>
    public static Dictionary<string, string> ParsePlan(string markdown)
    {
        var headings = TemplateOrder.ToDictionary(t => $"## {t.Heading}", t => t.Key);
        var sections = new Dictionary<string, string>();
        string? current = null;
        var lines = new List<string>();
        foreach (var line in Py.SplitLines(markdown).Append("## end"))
        {
            if (line.StartsWith("## ", StringComparison.Ordinal))
            {
                if (current is not null) sections[current] = Py.Strip(string.Join('\n', lines));
                current = headings.GetValueOrDefault(Py.Strip(line));
                lines = [];
            }
            else if (current is not null)
            {
                lines.Add(line);
            }
        }
        var missing = GenerationOrder.Where(key => !sections.ContainsKey(key)).ToList();
        if (missing.Count > 0) throw new ArgumentException($"plan is missing sections: {string.Join(", ", missing)}");
        return sections;
    }
}

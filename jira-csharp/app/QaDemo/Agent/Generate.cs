using System.Diagnostics;
using System.Text.Json.Nodes;
using System.Text.Json.Serialization;
using QaDemo.Jira;

namespace QaDemo.Agent;

/// <summary>
/// Turn a story into a checked test plan.
///
/// Stages (see "Agent design" in the plan):
///   1. Gather context: the story, its acceptance criteria, and the generator material
///      in generator/ (templates, compliance rules, criteria, examples, memory).
///   2. Generate the sections in dependency order, or in revise mode, revise the current
///      plan version from the review comments.
///   3. Self-validate: deterministic structural checks, then a separate critic call.
///      Blockers trigger a fix round that changes only flagged sections, bounded by an
///      iteration cap and a time budget.
/// </summary>
public static class Generate
{
    static readonly Log log = Log.Get("agent.generate");

    /// <summary>
    /// A Flag never triggers a fix round (the story itself may ask for the conflict); it
    /// is shown at the very top of the plan for the reviewer.
    /// </summary>
    public static readonly JsonObject CriticSeverity = Shared.Agent["critic_severity"]!.AsObject();

    // The prompts and output schemas are in shared/agent/, read by every runtime.
    // Property order in the sections schema is the dependency order: each section feeds the next.
    public static readonly JsonObject SectionsSchema = Shared.Schema("sections");
    public static readonly JsonObject RevisionSchema = Shared.Schema("revision");
    public static readonly JsonObject CriticSchema = Shared.Schema("critic");
    public static readonly string GeneratorSystem = Shared.Prompt("generator-system");
    public static readonly string CriticSystem = Shared.Prompt("critic-system");

    /// <summary>A revise-mode answer to one review comment.</summary>
    public sealed record Response([property: JsonPropertyName("comment")] string Comment,
                                  [property: JsonPropertyName("response")] string Text);

    /// <summary>Revise-mode input: the plan the reviewer read and what they said about it.</summary>
    /// <param name="Comments">This round's review comments: the changes to make.</param>
    /// <param name="EarlierRounds">History only.</param>
    public sealed record Revision(IReadOnlyDictionary<string, string> Sections, int Version, IReadOnlyList<Comment> Comments,
                                  IReadOnlyList<Feedback.Round> EarlierRounds)
    {
        public Revision(IReadOnlyDictionary<string, string> sections, int version, IReadOnlyList<Comment> comments)
            : this(sections, version, comments, []) { }
    }

    /// <param name="Blockers">Unresolved at the cap or time budget.</param>
    /// <param name="Responses">Revise mode: one per review comment, by ID.</param>
    /// <param name="RequestId">The Claude call that last changed the sections; Coolhand feedback attaches here.</param>
    /// <param name="PolicyConflicts">Shown first in the plan and the Jira comment.</param>
    public sealed record Result(IReadOnlyDictionary<string, string> Sections, IReadOnlyList<Plan.Finding> Blockers,
                                IReadOnlyList<Plan.Finding> Minors, int Iterations, bool MissingCriteria,
                                IReadOnlyList<Response> Responses, string? RequestId, IReadOnlyList<string> PolicyConflicts)
    {
        public Result(IReadOnlyDictionary<string, string> sections, IReadOnlyList<string>? policyConflicts = null)
            : this(sections, [], [], 0, false, [], null, policyConflicts ?? []) { }
    }

    /// <summary>The writer's sections plus the policy conflicts it declared for the whole plan.</summary>
    sealed record Draft(OrderedDictionary<string, string> Sections, List<string> PolicyConflicts)
    {
        public static Draft From(JsonObject answer)
        {
            var sections = new OrderedDictionary<string, string>();
            var conflicts = new List<string>();
            foreach (var (key, value) in answer)
            {
                if (key == "policy_conflicts")
                    conflicts = value is JsonArray array ? array.Select(c => c!.GetValue<string>()).ToList() : [];
                else if (key != "responses")
                    sections[key] = value is JsonValue v && v.TryGetValue<string>(out var s) ? s : value?.ToJsonString() ?? "";
            }
            return new Draft(sections, conflicts);
        }
    }

    /// <summary>All of generator/, in a fixed order so the prompt cache stays valid.</summary>
    public static string ReferenceMaterial(string? generatorDir = null)
    {
        generatorDir ??= Shared.GeneratorDir;
        // Sorted by path parts, as Python sorts paths.
        var files = Directory.EnumerateFiles(generatorDir, "*.md", SearchOption.AllDirectories)
            .Select(path => Path.GetRelativePath(generatorDir, path).Replace('\\', '/'))
            .OrderBy(rel => rel.Split('/'), PartsComparer.Instance)
            .ToList();
        return string.Join("\n\n", files.Select(rel =>
            $"<file path=\"generator/{rel}\">\n{Py.Strip(Shared.Read(Path.Combine(generatorDir, rel)))}\n</file>"));
    }

    sealed class PartsComparer : IComparer<string[]>
    {
        public static readonly PartsComparer Instance = new();

        public int Compare(string[]? a, string[]? b)
        {
            for (int i = 0; i < Math.Min(a!.Length, b!.Length); i++)
            {
                int c = string.CompareOrdinal(a[i], b[i]);
                if (c != 0) return c;
            }
            return a.Length.CompareTo(b.Length);
        }
    }

    public static string StoryTask(Ticket ticket, IReadOnlyList<string> criteria)
    {
        var description = Py.Strip(ticket.Description);
        var lines = new List<string> { $"Story {ticket.Key}: {ticket.Summary}", "", description.Length > 0 ? description : "(no description)", "" };
        if (criteria.Count > 0)
        {
            lines.Add("Acceptance criteria, numbered for your Covers lines:");
            lines.AddRange(criteria.Select((c, i) => $"AC{i + 1}: {c}"));
        }
        else
        {
            lines.Add("This story has no acceptance criteria. Don't invent any: work from the story itself and the compliance rules.");
        }
        return string.Join('\n', lines);
    }

    public static string PlanText(IReadOnlyDictionary<string, string> sections) =>
        string.Join("\n\n", Plan.GenerationOrder.Select(name => $"<section name=\"{name}\">\n{sections[name]}\n</section>"));

    public static List<string> CommentIds(IReadOnlyList<Comment> comments) =>
        Enumerable.Range(1, comments.Count).Select(n => $"R{n}").ToList();

    public static string RevisionTask(string task, Revision revision)
    {
        var lines = new List<string> { task, "", $"You are revising plan version {revision.Version}, which failed review. The current plan:", "",
                                       PlanText(revision.Sections), "",
                                       "Review comments from this round. These are the changes to make:" };
        foreach (var (id, c) in CommentIds(revision.Comments).Zip(revision.Comments))
            lines.Add($"<comment id=\"{id}\" author=\"{c.Author}\">\n{Py.Strip(c.Body)}\n</comment>");
        if (revision.EarlierRounds.Count > 0)
        {
            lines.AddRange(["", "Earlier review rounds, for history only. Don't undo a fix made for them; "
                                + "where an earlier comment conflicts with a newer one, the newer one wins."]);
            for (int n = 1; n <= revision.EarlierRounds.Count; n++)
            {
                var round = revision.EarlierRounds[n - 1];
                foreach (var c in round.Comments)
                    lines.Add($"<earlier_comment round=\"{n}\" author=\"{c.Author}\">\n{Py.Strip(c.Body)}\n</earlier_comment>");
                foreach (var c in round.Responses)
                    lines.Add($"<earlier_agent_reply round=\"{n}\">\n{Py.Strip(c.Body)}\n</earlier_agent_reply>");
            }
        }
        lines.AddRange(["", "Change what the comments require and anything that must change with it, so the sections stay "
                            + "consistent. Return every other section exactly as it is. In responses, answer every comment "
                            + "by its ID: what you changed, or why you didn't (for example, if it conflicts with a compliance rule)."]);
        return string.Join('\n', lines);
    }

    /// <summary>
    /// The story plus every review comment so far, for the critic and fix rounds in revise mode.
    ///
    /// Reviewers add requirements in comments (an insurer, a second patient), so a plan that
    /// follows them must not be judged against the story alone.
    /// </summary>
    public static string ReviewContext(string task, Revision? revision)
    {
        if (revision is null) return task;
        var comments = revision.EarlierRounds.SelectMany(r => r.Comments).Concat(revision.Comments);
        var lines = new List<string> { task, "", "Review comments on earlier versions of this plan. They are requirements just like the story:" };
        lines.AddRange(comments.Select(c => $"<review_comment author=\"{c.Author}\">\n{Py.Strip(c.Body)}\n</review_comment>"));
        return string.Join('\n', lines);
    }

    static readonly Stopwatch Monotonic = Stopwatch.StartNew();

    public static async Task<Result> GeneratePlanAsync(Ticket ticket, ILlm model, int maxIterations = 3, double timeBudgetSeconds = 600,
                                                       Func<double>? clock = null, Revision? revision = null)
    {
        clock ??= () => Monotonic.Elapsed.TotalSeconds;
        var started = clock();
        var reference = ReferenceMaterial();
        var criteria = Plan.AcceptanceCriteria(ticket.Description);
        var task = StoryTask(ticket, criteria);

        var responses = new List<Response>();
        Answer answer;
        if (revision is null)
        {
            answer = await model.CompleteAsync(new Request("generate", GeneratorSystem, reference, task, SectionsSchema));
        }
        else
        {
            answer = await model.CompleteAsync(new Request("revise", GeneratorSystem, reference, RevisionTask(task, revision), RevisionSchema));
            responses = answer.Json["responses"]!.AsArray()
                .Select(r => new Response(r!["comment"]!.GetValue<string>(), r["response"]!.GetValue<string>())).ToList();
        }
        var draft = Draft.From(answer.Json);
        var requestId = answer.RequestId;
        var checkTask = ReviewContext(task, revision);
        var minors = new List<Plan.Finding>();
        for (int iteration = 1; iteration <= maxIterations; iteration++)
        {
            var blockers = Plan.StructuralFindings(draft.Sections, criteria);
            var flags = new List<Plan.Finding>();
            if (blockers.Count == 0)
            {
                var critic = await model.CompleteAsync(new Request("critic", CriticSystem, reference,
                                                                   $"{checkTask}\n\nThe plan to review:\n\n{PlanText(draft.Sections)}", CriticSchema));
                var found = critic.Json["findings"]!.AsArray().Select(f =>
                {
                    var check = f!["check"]!.GetValue<string>();
                    return new Plan.Finding(check, CriticSeverity[check]!.GetValue<string>(), f["section"]!.GetValue<string>(),
                                            f["finding"]!.GetValue<string>());
                }).ToList();
                blockers = found.Where(f => f.Severity == "Blocker").ToList();
                minors = found.Where(f => f.Severity == "Minor").ToList();
                flags = found.Where(f => f.Severity == "Flag").ToList();
            }
            log.Info("self-check", new { ticket = ticket.Key, iteration, blockers = blockers.Count, minors = minors.Count });
            if (blockers.Count == 0)
                return MakeResult(draft, [], minors, flags, iteration, criteria.Count == 0, responses, requestId);
            var outOfTime = clock() - started > timeBudgetSeconds;
            if (iteration == maxIterations || outOfTime)
            {
                log.Warning("self-check limit reached with blockers", new { ticket = ticket.Key, iteration, out_of_time = outOfTime });
                return MakeResult(draft, blockers, minors, flags, iteration, criteria.Count == 0, responses, requestId);
            }
            (draft, requestId) = await FixRoundAsync(model, reference, checkTask, draft, blockers);
        }
        throw new UnreachableException();
    }

    /// <summary>Both sources of policy conflicts go to the top: the writer's own and the critic's CR-6 flags.</summary>
    static Result MakeResult(Draft draft, List<Plan.Finding> blockers, List<Plan.Finding> minors, List<Plan.Finding> flags, int iteration,
                             bool missingCriteria, List<Response> responses, string? requestId)
    {
        var conflicts = draft.PolicyConflicts.Where(c => Py.Strip(c).Length > 0).Select(c => $"{Py.Strip(c)} (found by the plan writer)")
            .Concat(flags.Select(f => $"{f.Text} (found by the critic, {f.Section})"))
            .Distinct(StringComparer.Ordinal).ToList();
        return new Result(new OrderedDictionary<string, string>(draft.Sections), blockers, minors, iteration, missingCriteria, responses,
                          requestId, conflicts);
    }

    /// <summary>Ask for fixes, then keep every section nobody flagged exactly as it was.</summary>
    static async Task<(Draft, string?)> FixRoundAsync(ILlm model, string reference, string task, Draft draft, List<Plan.Finding> blockers)
    {
        var flagged = blockers.Select(f => f.Section).ToHashSet();
        var issues = string.Join('\n', blockers.Select(f => $"- {f.Check} in {f.Section}: {f.Text}"));
        var request = $"{task}\n\nYour current plan:\n\n{PlanText(draft.Sections)}\n\n"
                      + $"These problems must be fixed:\n{issues}\n\n"
                      + $"Change only these sections: {string.Join(", ", flagged.Order(StringComparer.Ordinal))}. Return every section; "
                      + "return the others exactly as they are.";
        var answer = await model.CompleteAsync(new Request("fix", GeneratorSystem, reference, request, SectionsSchema));
        var fixedDraft = Draft.From(answer.Json);
        var kept = new OrderedDictionary<string, string>();
        foreach (var (name, text) in draft.Sections)
            kept[name] = flagged.Contains(name) ? fixedDraft.Sections[name] : text;
        // The writer re-declares policy conflicts for the whole plan on every call.
        return (new Draft(kept, fixedDraft.PolicyConflicts), answer.RequestId);
    }
}

using QaDemo.Agent;
using static QaDemo.Tests.Fixtures;

namespace QaDemo.Tests;

public class PlanTests
{
    [Fact]
    public void AcceptanceCriteriaParsedInOrder() =>
        Assert.Equal(["A patient can cancel any visit that hasn't started.", "The slot is offered again."], Plan.AcceptanceCriteria(Story));

    [Fact]
    public void NoAcceptanceCriteria() => Assert.Empty(Plan.AcceptanceCriteria("As a patient, I want things."));

    [Fact]
    public void ActorNamesFromTable() =>
        Assert.Equal(["Test Patient Alpha", "Dr. Test Provider One"], Plan.ActorNames(Good()["actors"]));

    [Fact]
    public void GoodPlanHasNoStructuralFindings() => Assert.Empty(Plan.StructuralFindings(Good(), Plan.AcceptanceCriteria(Story)));

    [Fact]
    public void UncoveredCriterionIsABlocker()
    {
        var plan = Good().With(("scenarios", Good()["scenarios"].Replace("AC2", "the slot")));
        Assert.Contains(("ST-2", "Blocker"), Plan.StructuralFindings(plan, Plan.AcceptanceCriteria(Story)).Select(f => (f.Check, f.Severity)));
    }

    [Fact]
    public void UndefinedUnusedAndNotTornDownActors()
    {
        var plan = Good().With(("scenarios", Good()["scenarios"] + "\n- **Actors:** Ops Test User Bravo"),
                               ("teardown", "1. Delete Test Patient Alpha."));
        var checks = Plan.StructuralFindings(plan, []).Select(f => f.Check).ToHashSet();
        Assert.Contains("ST-3", checks);
        Assert.Contains("ST-5", checks);
    }

    [Fact]
    public void DataValuesAreNeverFindings()
    {
        // Keeping PHI/PII out is the people's job; values they give reach the plan unchanged.
        var plan = Good().With(("actors", Good()["actors"].Replace("TEST-MBR-0001", "Aetna, MBR-123456")));
        Assert.Empty(Plan.StructuralFindings(plan, []));
    }

    [Fact]
    public void EmptySectionIsABlocker()
    {
        var plan = Good().With(("preconditions", "  "));
        Assert.Contains(("ST-1", "preconditions"), Plan.StructuralFindings(plan, []).Select(f => (f.Check, f.Section)));
    }

    [Fact]
    public void AssembleUsesTemplateOrderAndListsBlockers()
    {
        var blocker = new Plan.Finding("CR-3", "Blocker", "actors", "There is no pharmacist role.");
        var minor = new Plan.Finding("CR-5", "Minor", "scenarios", "S2 could be more specific.");
        var text = Plan.Assemble("QA-1", "Cancel", 2, "now", Good().With(("reviewer_notes", "None")), [blocker], [minor]);
        var order = new[] { "## Unresolved critic blockers", "## 1. Scope", "## 2. Preconditions", "## 3. Test actors",
                            "## 4. Test scenarios", "## 5. Teardown", "## Reviewer notes" }.Select(h => text.IndexOf(h, StringComparison.Ordinal)).ToList();
        Assert.Equal(order.Order(), order);
        Assert.DoesNotContain(-1, order);
        Assert.Contains("pharmacist", text);
        Assert.Contains("S2 could be more specific", text);
        Assert.Contains("**Plan version:** 2", text);
    }

    [Fact]
    public void ParsePlanInvertsAssemble()
    {
        var markdown = Plan.Assemble("QA-9", "Cancel a visit", 2, "2026-10-21 12:00 UTC", Good().With(("reviewer_notes", "None")),
                                     [new Plan.Finding("CR-3", "Blocker", "actors", "Not a DemoCare role.")],
                                     [new Plan.Finding("CR-5", "Minor", "scenarios", "S2 is vague.")],
                                     ["S1 expects a narcotic prescription to succeed (RX-4)."]);
        Assert.Equal(Good(), Plan.ParsePlan(markdown));
    }

    [Fact]
    public void ParsePlanNamesMissingSections()
    {
        var err = Assert.Throws<ArgumentException>(() => Plan.ParsePlan("# Test plan\n\n## 1. Scope\n\nx\n"));
        Assert.Equal("plan is missing sections: scenarios, preconditions, actors, teardown", err.Message);
    }

    [Fact]
    public void PolicyConflictsComeFirst()
    {
        var text = Plan.Assemble("QA-2", "Formulary", 1, "now", Good().With(("reviewer_notes", "None")),
                                 [new Plan.Finding("CR-3", "Blocker", "actors", "Not a DemoCare role.")], [],
                                 ["S1 expects a narcotic prescription to succeed (RX-4)."]);
        var warning = text.IndexOf("## WARNING: possible company policy conflicts", StringComparison.Ordinal);
        var unresolved = text.IndexOf("## Unresolved", StringComparison.Ordinal);
        Assert.True(warning >= 0 && warning < unresolved && unresolved < text.IndexOf("## 1. Scope", StringComparison.Ordinal));
        Assert.Contains("narcotic", text[warning..unresolved]);
        Assert.Contains("may be invalid", text);
    }

    [Fact]
    public void NoWarningWithoutConflicts() =>
        Assert.DoesNotContain("WARNING", Plan.Assemble("QA-1", "Book", 1, "now", Good().With(("reviewer_notes", "None")), [], []));
}

using System.Text.RegularExpressions;

namespace QaDemo.Tests;

/// <summary>
/// Guards for the demo content in generator/, stories/ and stories/seed/, the same as
/// jira-python's test_demo_content.py, so this demo checks them on its own:
///   - generator memory stays within its size budget (so it never crowds out the story), and
///   - no content looks like real personal data (the fake-data conventions in
///     generator/templates/test-actors.md).
/// </summary>
public class ContentTests
{
    const int MemoryWordBudget = 3000;
    static readonly string StoriesDir = Path.Combine(Shared.Root, "stories");

    // Identifiers such as MBR-123456, TEST-MBR-0001 or TEST-LIC-TX-0001. At least three
    // digits, so compliance rule references like LIC-1 or RX-2 don't match.
    static readonly Regex Identifier = new(@"\b(?:[A-Z]+-)*(?:MBR|LIC|NPI|DEA|RX)(?:-[A-Z]+)*-\d{3,}\b");

    public static TheoryData<string> Content() =>
        new(new[] { Shared.GeneratorDir, StoriesDir }.SelectMany(d => Directory.EnumerateFiles(d, "*.md", SearchOption.AllDirectories))
                .Select(p => Path.GetRelativePath(Shared.Root, p)).Order(StringComparer.Ordinal));

    public static TheoryData<string> Stories() =>
        new(Directory.EnumerateFiles(StoriesDir, "*.md").Concat(Directory.EnumerateFiles(Path.Combine(StoriesDir, "seed"), "*.md"))
                .Select(p => Path.GetRelativePath(Shared.Root, p)).Order(StringComparer.Ordinal));

    [Fact]
    public void ContentFound()
    {
        Assert.True(Content().Count >= 15);
        Assert.True(Stories().Count >= 13);
    }

    [Fact]
    public void MemoryWithinBudget()
    {
        var words = Directory.EnumerateFiles(Path.Combine(Shared.GeneratorDir, "memory"), "*.md").Sum(p => Py.Split(File.ReadAllText(p)).Count);
        Assert.True(words <= MemoryWordBudget, $"generator memory is {words} words; consolidate notes (budget {MemoryWordBudget})");
    }

    [Theory]
    [MemberData(nameof(Content))]
    public void FakeDataConventions(string path)
    {
        var text = File.ReadAllText(Path.Combine(Shared.Root, path));
        foreach (Match email in Regex.Matches(text, @"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"))
            Assert.True(email.Value.EndsWith("@example.com", StringComparison.Ordinal), $"email not on example.com: {email.Value}");
        foreach (Match phone in Regex.Matches(text, @"\b\d{3}-\d{4}\b"))
            Assert.True(Regex.IsMatch(phone.Value, @"^555-01\d\d$"), $"phone outside 555-0100..0199: {phone.Value}");
        Assert.False(Regex.IsMatch(text, @"\b\d{3}-\d{2}-\d{4}\b"), "looks like a social security number");
        foreach (Match id in Identifier.Matches(text))
            Assert.True(id.Value.StartsWith("TEST-", StringComparison.Ordinal), $"identifier without TEST- prefix: {id.Value}");
    }

    /// <summary>jira/bootstrap/stories.py's read_story: the first line is the summary, the rest the description.</summary>
    static (string Summary, string Description) ReadStory(string path)
    {
        var text = Regex.Replace(Shared.Read(path), "<!--.*?-->", "", RegexOptions.Singleline);
        var lines = Py.SplitLines(Py.Strip(text)).Select(line => line.TrimEnd()).ToList();
        var summary = Py.Strip(lines[0]);
        var description = Py.Strip(Regex.Replace(string.Join('\n', lines.Skip(1)), "\n{3,}", "\n\n"));
        return (summary, description);
    }

    [Theory]
    [MemberData(nameof(Stories))]
    public void StoryFilesParse(string path)
    {
        var (summary, description) = ReadStory(Path.Combine(Shared.Root, path));
        Assert.True(summary.Length is > 0 and < 255);
        Assert.DoesNotContain("<!--", summary + description);
        Assert.NotEmpty(description);
    }
}

using System.Globalization;
using System.Text.Json.Nodes;

namespace QaDemo.Jira;

// The single Jira boundary: every Jira read and write goes through IJira.
//
// Nothing else in the system knows which Jira it is talking to. The demo uses the
// Data Center implementation; a Jira Cloud implementation can be added later behind
// the same interface (see "Jira Cloud" in the plan).

public sealed record Ticket(string Id, string Key, string Summary, string Description, string Status,
                            IReadOnlyList<string> Labels, string? Assignee = null)
{
    public Ticket(string id, string key, string summary, string description, string status)
        : this(id, key, summary, description, status, [], null) { }
}

/// <param name="Author">Jira username.</param>
public sealed record Comment(string Author, DateTimeOffset Created, string Body);

/// <param name="ToStatus">The first entry is the ticket's creation, in its first status.</param>
public sealed record StatusChange(DateTimeOffset At, string? FromStatus, string? ToStatus);

/// <summary>One issue from a JQL search: what the poller needs.</summary>
public sealed record SearchHit(string Id, string Key, string Status);

public sealed class JiraError(string message, Exception? inner = null) : Exception(message, inner);

public interface IJira
{
    Task<string> UsernameAsync();
    Task<Ticket> GetTicketAsync(string keyOrId);
    /// <summary>Every status change, oldest first, starting with the ticket's creation.</summary>
    Task<IReadOnlyList<StatusChange>> StatusHistoryAsync(string keyOrId);
    /// <summary>When the ticket entered its current status (the start of its status window).</summary>
    Task<DateTimeOffset> StatusEnteredAtAsync(string keyOrId);
    Task<string> AttachmentAsync(string attachmentId);
    Task<IReadOnlyList<Comment>> CommentsAsync(string keyOrId);
    Task<IReadOnlyList<SearchHit>> SearchAsync(string jql, int limit = 100);

    Task AddCommentAsync(string keyOrId, string body);
    /// <summary>Returns the new attachment's ID.</summary>
    Task<string> AttachAsync(string keyOrId, string filename, byte[] content);
    /// <summary>Set custom fields by name, e.g. {"test_plan_version": 2}. Times go as Jira times.</summary>
    Task SetFieldsAsync(string keyOrId, IReadOnlyDictionary<string, object?> values);
    /// <summary>Assign the ticket to a user, or unassign it with null.</summary>
    Task AssignAsync(string keyOrId, string? username);
    Task TransitionAsync(string keyOrId, string name);
}

/// <summary>Jira Data Center's time format, e.g. 2026-10-21T14:31:09.552+0000.</summary>
public static class JiraTime
{
    public static DateTimeOffset Parse(string value)
    {
        // Jira writes the offset without a colon (+0000), which .NET's zzz doesn't accept.
        if (value.Length >= 5 && (value[^5] == '+' || value[^5] == '-') && char.IsDigit(value[^1]))
            value = value[..^2] + ":" + value[^2..];
        return DateTimeOffset.ParseExact(value, "yyyy-MM-dd'T'HH:mm:ss.FFFFFFzzz", CultureInfo.InvariantCulture, DateTimeStyles.None);
    }

    public static string Format(DateTimeOffset value)
    {
        var offset = value.Offset;
        var sign = offset < TimeSpan.Zero ? '-' : '+';
        offset = offset.Duration();
        return value.ToString("yyyy-MM-dd'T'HH:mm:ss.fff", CultureInfo.InvariantCulture)
               + sign + offset.Hours.ToString("00", CultureInfo.InvariantCulture) + offset.Minutes.ToString("00", CultureInfo.InvariantCulture);
    }

    internal static DateTimeOffset FromJson(JsonNode? node) => Parse(node!.GetValue<string>());
}

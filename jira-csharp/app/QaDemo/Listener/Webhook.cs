using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;

namespace QaDemo.Listener;

/// <summary>
/// Verify and parse Jira webhook deliveries.
///
/// Jira signs each delivery with the shared secret bootstrap set on the webhook:
/// <c>X-Hub-Signature: sha256=&lt;hex HMAC of the raw body&gt;</c>. Anything unsigned or
/// wrongly signed is rejected before it is parsed.
///
/// The parsed event is only a hint that a ticket changed. Before acting, the listener
/// re-reads the ticket from Jira, so a stale or replayed delivery can't trigger the
/// wrong work.
/// </summary>
public static class Webhook
{
    public static bool SignatureValid(byte[] secret, byte[] body, string? header)
    {
        if (string.IsNullOrEmpty(header)) return false;
        var expected = "sha256=" + Convert.ToHexStringLower(HMACSHA256.HashData(secret, body));
        return CryptographicOperations.FixedTimeEquals(Encoding.UTF8.GetBytes(header), Encoding.UTF8.GetBytes(expected));
    }

    /// <param name="Event">e.g. jira:issue_updated</param>
    /// <param name="Status">The ticket's status as of the delivery.</param>
    /// <param name="StatusChange">(from, to) when the status changed.</param>
    /// <param name="AssigneeChanged">A person may have handed a Revising ticket back to the agent.</param>
    /// <param name="Actor">Username of whoever made the change.</param>
    public sealed record Event(string? EventName, string? TicketId, string? TicketKey, string? Status,
                               (string? From, string? To)? StatusChange, bool AssigneeChanged = false, string? Actor = null);

    static JsonObject? Object(JsonNode? node) => node as JsonObject;   // Python's `x or {}` for dicts

    static string? Text(JsonNode? node) => node is JsonValue value && value.TryGetValue<string>(out var s) ? s : null;

    public static Event Parse(byte[] body)
    {
        var data = JsonNode.Parse(body)!.AsObject();
        var issue = Object(data["issue"]);
        var fields = Object(issue?["fields"]);
        var items = (Object(data["changelog"])?["items"] as JsonArray ?? []).Select(Object).ToList();
        (string?, string?)? change = items.Where(i => Text(i?["field"]) == "status")
                                          .Select(i => ((string?, string?)?)(Text(i!["fromString"]), Text(i["toString"])))
                                          .FirstOrDefault();
        return new Event(
            data.ContainsKey("webhookEvent") ? Text(data["webhookEvent"]) : "",
            Text(issue?["id"]),
            Text(issue?["key"]),
            Text(Object(fields?["status"])?["name"]),
            change,
            items.Any(i => Text(i?["field"]) == "assignee"),
            Text(Object(data["user"])?["name"]));
    }
}

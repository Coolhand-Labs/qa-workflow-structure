using System.Net.Http.Headers;
using System.Text;
using System.Text.Json.Nodes;

namespace QaDemo.Jira;

/// <summary>
/// Jira Data Center implementation of the Jira boundary (REST API v2).
///
/// Authenticates as the agent's service account with its personal access token.
/// Jira traffic is never sent through Coolhand: only the Anthropic client is monitored.
/// </summary>
public sealed class DataCenterJira : IJira
{
    readonly string _baseUrl;
    readonly string _token;
    readonly HttpClient _http;
    Dictionary<string, string>? _fieldIds;
    string? _username;

    public DataCenterJira(string baseUrl, string token, TimeSpan? timeout = null, HttpMessageHandler? handler = null)
    {
        _baseUrl = baseUrl.TrimEnd('/');
        _token = token;
        _http = new HttpClient(handler ?? new HttpClientHandler()) { Timeout = timeout ?? TimeSpan.FromSeconds(60) };
    }

    // -- HTTP ------------------------------------------------------------------

    async Task<JsonNode?> RequestAsync(HttpMethod method, string path, JsonNode? body = null, HttpContent? content = null)
    {
        using var request = new HttpRequestMessage(method, _baseUrl + path);
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", _token);
        request.Headers.Add("X-Atlassian-Token", "no-check");
        request.Headers.Accept.Add(new MediaTypeWithQualityHeaderValue("application/json"));
        if (body is not null) request.Content = new StringContent(body.ToJsonString(), Encoding.UTF8, "application/json");
        else if (content is not null) request.Content = content;

        string text;
        int status;
        try
        {
            using var response = await _http.SendAsync(request);
            text = await response.Content.ReadAsStringAsync();
            status = (int)response.StatusCode;
        }
        catch (Exception err) when (err is HttpRequestException or TaskCanceledException)
        {
            throw new JiraError($"{method} {path}: {err.Message}", err);
        }
        if (status is not (200 or 201 or 204))
            throw new JiraError($"{method} {path} returned {status}: {(text.Length > 300 ? text[..300] : text)}");
        return string.IsNullOrWhiteSpace(text) ? null : JsonNode.Parse(text);
    }

    static string? Text(JsonNode? node) => node is JsonValue value && value.TryGetValue<string>(out var s) ? s : null;

    // -- Reads -------------------------------------------------------------------

    public async Task<string> UsernameAsync() =>
        _username ??= Text((await RequestAsync(HttpMethod.Get, "/rest/api/2/myself"))!["name"])!;

    public async Task<Ticket> GetTicketAsync(string keyOrId)
    {
        var issue = (await RequestAsync(HttpMethod.Get, $"/rest/api/2/issue/{keyOrId}?fields=summary,description,status,labels,assignee"))!;
        var fields = issue["fields"]!;
        var labels = fields["labels"] is JsonArray array ? array.Select(l => Text(l) ?? "").ToList() : [];
        return new Ticket(Text(issue["id"])!, Text(issue["key"])!, Text(fields["summary"]) ?? "", Text(fields["description"]) ?? "",
                          Text(fields["status"]!["name"])!, labels, Text(fields["assignee"]?["name"]));
    }

    /// <summary>
    /// Every status change, oldest first, starting with the ticket's creation. Read from
    /// Jira rather than tracked by the agent, so it stays correct when someone moves a
    /// ticket by hand.
    /// </summary>
    public async Task<IReadOnlyList<StatusChange>> StatusHistoryAsync(string keyOrId)
    {
        var issue = (await RequestAsync(HttpMethod.Get, $"/rest/api/2/issue/{keyOrId}?fields=status,created&expand=changelog"))!;
        var changes = new List<StatusChange> { new(JiraTime.FromJson(issue["fields"]!["created"]), null, null) };
        foreach (var history in issue["changelog"]!["histories"]!.AsArray())   // oldest first
        {
            foreach (var item in history!["items"]!.AsArray())
            {
                if (Text(item!["field"]) == "status")
                    changes.Add(new StatusChange(JiraTime.FromJson(history["created"]), Text(item["fromString"]), Text(item["toString"])));
            }
        }
        // The first entry stands for "created in this status".
        var firstStatus = changes.Count > 1 ? changes[1].FromStatus : Text(issue["fields"]!["status"]!["name"]);
        changes[0] = changes[0] with { ToStatus = firstStatus };
        return changes;
    }

    public async Task<DateTimeOffset> StatusEnteredAtAsync(string keyOrId) => (await StatusHistoryAsync(keyOrId))[^1].At;

    public async Task<string> AttachmentAsync(string attachmentId)
    {
        var meta = (await RequestAsync(HttpMethod.Get, $"/rest/api/2/attachment/{attachmentId}"))!;
        var path = new Uri(Text(meta["content"])!).AbsolutePath;
        using var request = new HttpRequestMessage(HttpMethod.Get, _baseUrl + path);
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", _token);
        try
        {
            using var response = await _http.SendAsync(request);
            response.EnsureSuccessStatusCode();
            return await response.Content.ReadAsStringAsync();
        }
        catch (Exception err) when (err is HttpRequestException or TaskCanceledException)
        {
            throw new JiraError($"GET attachment {attachmentId}: {err.Message}", err);
        }
    }

    public async Task<IReadOnlyList<Comment>> CommentsAsync(string keyOrId)
    {
        var data = (await RequestAsync(HttpMethod.Get, $"/rest/api/2/issue/{keyOrId}/comment?maxResults=1000"))!;
        return data["comments"]!.AsArray()
            .Select(c => new Comment(Text(c!["author"]!["name"])!, JiraTime.FromJson(c["created"]), Text(c["body"]) ?? ""))
            .ToList();
    }

    public async Task<IReadOnlyList<SearchHit>> SearchAsync(string jql, int limit = 100)
    {
        var body = new JsonObject { ["jql"] = jql, ["fields"] = new JsonArray("status"), ["maxResults"] = limit };
        var data = (await RequestAsync(HttpMethod.Post, "/rest/api/2/search", body))!;
        return data["issues"]!.AsArray()
            .Select(i => new SearchHit(Text(i!["id"])!, Text(i["key"])!, Text(i["fields"]!["status"]!["name"])!))
            .ToList();
    }

    // -- Writes ------------------------------------------------------------------

    public Task AddCommentAsync(string keyOrId, string body) =>
        RequestAsync(HttpMethod.Post, $"/rest/api/2/issue/{keyOrId}/comment", new JsonObject { ["body"] = body });

    public async Task<string> AttachAsync(string keyOrId, string filename, byte[] content)
    {
        var form = new MultipartFormDataContent(Guid.NewGuid().ToString("N"));
        var file = new ByteArrayContent(content);
        file.Headers.ContentType = new MediaTypeHeaderValue("text/markdown");
        form.Add(file, "file", filename);
        var result = await RequestAsync(HttpMethod.Post, $"/rest/api/2/issue/{keyOrId}/attachments", content: form);
        var id = result![0]!["id"]!;
        return id.GetValueKind() == System.Text.Json.JsonValueKind.Number ? id.ToJsonString() : Text(id)!;
    }

    public async Task SetFieldsAsync(string keyOrId, IReadOnlyDictionary<string, object?> values)
    {
        var ids = await CustomFieldIdsAsync();
        var fields = new JsonObject();
        foreach (var (name, value) in values)
        {
            fields[ids[name]] = value switch
            {
                DateTimeOffset at => JiraTime.Format(at),
                null => null,
                string s => s,
                int n => n,
                _ => JsonValue.Create(value),
            };
        }
        await RequestAsync(HttpMethod.Put, $"/rest/api/2/issue/{keyOrId}", new JsonObject { ["fields"] = fields });
    }

    public Task AssignAsync(string keyOrId, string? username) =>
        RequestAsync(HttpMethod.Put, $"/rest/api/2/issue/{keyOrId}/assignee", new JsonObject { ["name"] = username });

    public async Task TransitionAsync(string keyOrId, string name)
    {
        var available = (await RequestAsync(HttpMethod.Get, $"/rest/api/2/issue/{keyOrId}/transitions"))!["transitions"]!.AsArray();
        var match = available.FirstOrDefault(t => Text(t!["name"]) == name)
            ?? throw new JiraError($"{keyOrId}: transition {Py.Repr(name)} isn't available " +
                                   $"(available: {Py.Repr(available.Select(t => Text(t!["name"]) ?? ""))})");
        await RequestAsync(HttpMethod.Post, $"/rest/api/2/issue/{keyOrId}/transitions",
                           new JsonObject { ["transition"] = new JsonObject { ["id"] = match["id"]!.DeepClone() } });
    }

    async Task<Dictionary<string, string>> CustomFieldIdsAsync()
    {
        if (_fieldIds is null)
        {
            var all = (await RequestAsync(HttpMethod.Get, "/rest/api/2/field"))!.AsArray();
            _fieldIds = all.Where(f => f!["custom"]?.GetValue<bool>() == true)
                           .GroupBy(f => Text(f!["name"])!)
                           .ToDictionary(g => g.Key, g => Text(g.Last()!["id"])!);
        }
        return _fieldIds;
    }
}

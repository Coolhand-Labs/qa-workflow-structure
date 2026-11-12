using System.Text.Json.Nodes;
using Npgsql;
using QaDemo;
using QaDemo.Agent;
using QaDemo.Jira;
using QaDemo.Listener;

// The listener: receives Jira webhooks, starts agent runs, and runs the poller.
//
// Several copies run behind the load balancer. Anything they must agree on goes through
// the coordination database, never local memory.
//
// Endpoints:
//   POST /jira/webhook  signed Jira deliveries
//   GET  /health        database, schema and secret status for this copy

// `QaDemo healthcheck`: Docker's health check (the runtime image has no curl).
if (args is ["healthcheck"])
{
    try
    {
        using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(3) };
        return (await http.GetAsync("http://localhost:8000/health")).IsSuccessStatusCode ? 0 : 1;
    }
    catch (Exception)
    {
        return 1;
    }
}

var log = Log.Get("listener");

// Everything from shared/agent/ is loaded now, so a listener that starts keeps what it
// loaded (see Shared). A missing or broken file stops the listener with a clear error.
try
{
    _ = (Llm.MetadataBlock, Generate.SectionsSchema, Generate.RevisionSchema, Generate.CriticSchema, Generate.GeneratorSystem,
         Generate.CriticSystem, Generate.CriticSeverity, Improvement.Workload);
}
catch (Exception err)
{
    log.Error("can't load shared/agent/", new { root = Shared.Root, error = (err.InnerException ?? err).Message });
    return 1;
}

var settings = Settings.Load();
// Coolhand Labs traces every Claude API call through coolhand-csharp's Anthropic
// integration (see ClaudeLlm). Without a COOLHAND_API_KEY the improvement layer is off.
var context = new Context(settings, Llm.FromEnv(), new Background());

var builder = WebApplication.CreateSlimBuilder(args);
builder.Logging.ClearProviders();
builder.WebHost.UseUrls("http://0.0.0.0:8000");
var app = builder.Build();

var applied = await Migrate.RunAsync(settings.CoordDbUrl);
log.Info("listener started", new { instance = settings.InstanceId, migrations = applied, coolhand = Improvement.Client() is not null });
var stopping = app.Lifetime.ApplicationStopping;
_ = Task.Run(() => Poller.LoopAsync(context, stopping));

app.MapPost("/jira/webhook", async (HttpRequest request) =>
{
    using var buffer = new MemoryStream();
    await request.Body.CopyToAsync(buffer);
    var body = buffer.ToArray();
    byte[] secret;
    try
    {
        secret = settings.WebhookSecret;
    }
    catch (Exception err) when (err is FileNotFoundException or DirectoryNotFoundException)
    {
        // Bootstrap writes the secret before it registers the webhook, so this only
        // happens if someone calls the endpoint before setup finished.
        return Results.StatusCode(503);
    }
    if (!Webhook.SignatureValid(secret, body, request.Headers["X-Hub-Signature"].FirstOrDefault()))
    {
        log.Warning("rejected webhook with a missing or invalid signature", new { instance = settings.InstanceId });
        return Results.StatusCode(401);
    }

    var e = Webhook.Parse(body);
    var fields = new JsonObject
    {
        ["instance"] = settings.InstanceId, ["event"] = e.EventName, ["ticket"] = e.TicketKey, ["status"] = e.Status,
        ["status_change"] = e.StatusChange is { } change ? new JsonArray(change.From, change.To) : null,
    };
    // Only status changes, new tickets and a person changing the assignee (to hand a
    // Revising ticket back by unassigning it) can mean work. Other field edits can't, and
    // neither can the agent's own assign and unassign.
    if (e.TicketId is not null && (e.StatusChange is not null || e.EventName == "jira:issue_created"
                                   || (e.AssigneeChanged && await MadeByAPersonAsync(e))))
    {
        try
        {
            fields["action"] = await Dispatch.HandleChangeAsync(context, e.TicketId, e.StatusChange);
        }
        catch (Exception err) when (err is JiraError or NpgsqlException or System.Net.Sockets.SocketException or TimeoutException)
        {
            // The poller picks the ticket up later; don't make Jira retry.
            fields["action"] = $"error: {err.Message}";
            log.Error("webhook handling failed", fields);
            return Results.NoContent();
        }
    }
    log.Info("webhook", fields);
    return Results.NoContent();
});

app.MapGet("/health", async () =>
{
    var checks = new JsonObject { ["instance"] = settings.InstanceId };
    try
    {
        await using var conn = await Coord.ConnectAsync(settings.CoordDbUrl);
        await using var command = new NpgsqlCommand("SELECT name FROM schema_migrations ORDER BY name", conn);
        await using var reader = await command.ExecuteReaderAsync();
        var migrations = new JsonArray();
        while (await reader.ReadAsync()) migrations.Add(reader.GetString(0));
        checks["migrations"] = migrations;
        checks["database"] = "ok";
    }
    catch (Exception err) when (err is NpgsqlException or System.Net.Sockets.SocketException or TimeoutException or InvalidOperationException)
    {
        checks["database"] = $"error: {err.GetType().Name}";
    }
    checks["webhook_secret"] = File.Exists(settings.WebhookSecretPath) ? "present" : "missing (run bootstrap)";
    checks["runtime"] = "csharp";
    var healthy = checks["database"]!.GetValue<string>() == "ok";
    return Results.Json(checks, statusCode: healthy ? 200 : 503);
});

await app.RunAsync();
return 0;

async Task<bool> MadeByAPersonAsync(Webhook.Event e)
{
    try
    {
        return e.Actor != await context.Jira.UsernameAsync();
    }
    catch (Exception err) when (err is JiraError or IOException or UnauthorizedAccessException)
    {
        return false;   // can't tell yet (bootstrap still running); the poller is the safety net
    }
}

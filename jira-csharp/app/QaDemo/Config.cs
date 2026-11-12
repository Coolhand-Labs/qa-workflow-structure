using System.Globalization;

namespace QaDemo;

/// <summary>
/// Settings for the listener and agent, read from the environment.
///
/// Every timing value is configurable so the failure drills can shrink them (for
/// example a 15-second claim expiry) and finish in minutes.
/// </summary>
public sealed record Settings
{
    public required string CoordDbUrl { get; init; }
    public string JiraUrl { get; init; } = "http://jira:8080";
    public string StateDir { get; init; } = "/state";
    public string InstanceId { get; init; } = Environment.MachineName;
    public TimeSpan ClaimExpiry { get; init; } = TimeSpan.FromMinutes(5);
    /// <summary>Self-check time budget in seconds; always less than the claim expiry.</summary>
    public double TimeBudgetSeconds { get; init; } = 240;
    /// <summary>Self-check iteration cap.</summary>
    public int MaxIterations { get; init; } = 3;
    /// <summary>No more runs after this many failures in a status window.</summary>
    public int FailedAttemptLimit { get; init; } = 3;
    /// <summary>How often the poller runs (one copy at a time).</summary>
    public double PollIntervalSeconds { get; init; } = 60;
    /// <summary>How long a ticket sits unclaimed in a working status before the poller takes it.</summary>
    public TimeSpan StateAge { get; init; } = TimeSpan.FromMinutes(5);
    public string SmtpHost { get; init; } = "mail";
    public int SmtpPort { get; init; } = 1025;
    /// <summary>Late finishes.</summary>
    public string OpsEmail { get; init; } = "ops@example.com";
    /// <summary>The poller's stuck-ticket alerts.</summary>
    public string TechopsEmail { get; init; } = "techops@example.com";

    public string WebhookSecretPath => Path.Combine(StateDir, "webhook_secret");

    /// <summary>Bootstrap writes the secret before it registers the webhook.</summary>
    public byte[] WebhookSecret => System.Text.Encoding.UTF8.GetBytes(Py.Strip(File.ReadAllText(WebhookSecretPath)));

    public string AgentToken => Py.Strip(File.ReadAllText(Path.Combine(StateDir, "agent.token")));

    public static Settings Load() => Load(name => Environment.GetEnvironmentVariable(name));

    public static Settings Load(Func<string, string?> env)
    {
        string Get(string name, string fallback) => env(name) is { Length: > 0 } value ? value : fallback;
        double Number(string name, double fallback) => double.Parse(Get(name, fallback.ToString(CultureInfo.InvariantCulture)), CultureInfo.InvariantCulture);
        int Integer(string name, int fallback) => int.Parse(Get(name, fallback.ToString(CultureInfo.InvariantCulture)), CultureInfo.InvariantCulture);

        var expiry = TimeSpan.FromSeconds(Number("CLAIM_EXPIRY_SECONDS", 5 * 60));
        var budget = Number("TIME_BUDGET_SECONDS", 4 * 60);
        if (budget >= expiry.TotalSeconds)
            throw new ArgumentException("TIME_BUDGET_SECONDS must be less than CLAIM_EXPIRY_SECONDS");
        return new Settings
        {
            CoordDbUrl = env("COORD_DB_URL") is { Length: > 0 } url ? url : throw new ArgumentException("COORD_DB_URL is required"),
            JiraUrl = Get("JIRA_URL", "http://jira:8080"),
            StateDir = Get("STATE_DIR", "/state"),
            InstanceId = Get("INSTANCE_ID", Environment.MachineName),
            ClaimExpiry = expiry,
            TimeBudgetSeconds = budget,
            MaxIterations = Integer("MAX_ITERATIONS", 3),
            FailedAttemptLimit = Integer("FAILED_ATTEMPT_LIMIT", 3),
            PollIntervalSeconds = Number("POLL_INTERVAL_SECONDS", 60),
            StateAge = TimeSpan.FromSeconds(Number("STATE_AGE_SECONDS", 5 * 60)),
            SmtpHost = Get("SMTP_HOST", "mail"),
            SmtpPort = Integer("SMTP_PORT", 1025),
            OpsEmail = Get("OPS_EMAIL", "ops@example.com"),
            TechopsEmail = Get("TECHOPS_EMAIL", "techops@example.com"),
        };
    }
}

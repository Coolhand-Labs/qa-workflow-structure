using System.Net.Mail;
using Npgsql;
using QaDemo.Agent;
using QaDemo.Jira;

namespace QaDemo;

/// <summary>What the listener, poller and runs share in one listener copy. Anything copies must agree on goes through Postgres.</summary>
public class Context(Settings settings, ILlm llm, IBackground background)
{
    static readonly Log log = Log.Get("agent.run");
    IJira? _jira;

    public Settings Settings { get; } = settings;
    public ILlm Llm { get; } = llm;
    public IBackground Background { get; } = background;

    /// <summary>
    /// Created on first use: on a first start the listener comes up before bootstrap has
    /// created the agent's token.
    /// </summary>
    public IJira Jira
    {
        get => _jira ??= new DataCenterJira(Settings.JiraUrl, Settings.AgentToken);
        set => _jira = value;
    }

    public virtual Task<NpgsqlConnection> ConnectAsync() => Coord.ConnectAsync(Settings.CoordDbUrl);

    /// <summary>Sends mail through the mail catcher; tests replace it.</summary>
    public Func<string, string, string, Task> SendEmail { get; set; } = (to, subject, body) => SmtpSend(settings, to, subject, body);

    public static async Task SmtpSend(Settings settings, string to, string subject, string body)
    {
        try
        {
            using var smtp = new SmtpClient(settings.SmtpHost, settings.SmtpPort) { Timeout = 10_000 };
            using var message = new MailMessage("qa-agent@example.com", to, subject, body);
            await smtp.SendMailAsync(message);
        }
        catch (Exception err) when (err is SmtpException or IOException or System.Net.Sockets.SocketException or InvalidOperationException)
        {
            log.Error("couldn't send email", new { subject, error = err.Message });
        }
    }
}

/// <summary>Work that runs off the webhook's path: agent runs, and reporting reviews to Coolhand.</summary>
public interface IBackground
{
    /// <param name="kind">"run" or "report", for logging and tests.</param>
    /// <param name="details">What tests check, e.g. the version and outcome reported.</param>
    void Submit(string kind, Ticket ticket, Func<Task> work, params object[] details);
}

/// <summary>Up to four pieces of work at once per listener copy, as the Python runtime's thread pool.</summary>
public sealed class Background(int workers = 4) : IBackground
{
    static readonly Log log = Log.Get("listener.background");
    readonly SemaphoreSlim _slots = new(workers);

    public void Submit(string kind, Ticket ticket, Func<Task> work, params object[] details)
    {
        _ = Task.Run(async () =>
        {
            await _slots.WaitAsync();
            try
            {
                await work();
            }
            catch (Exception err)   // runs log their own crashes; this catches anything that escapes them
            {
                log.Error("background work failed", new { kind, ticket = ticket.Key, error = err.ToString() });
            }
            finally
            {
                _slots.Release();
            }
        });
    }
}

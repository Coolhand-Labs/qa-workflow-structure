using System.Text.Json.Nodes;

namespace QaDemo;

/// <summary>
/// What every runtime reads from the repository, so the demos' agents can't drift apart.
///
/// shared/agent/ holds the system prompts, the output schemas, the request_metadata
/// label, the Coolhand workload and the critic severities; shared/db/migrations/ the
/// coordination database schema; generator/ the generator source material. In the
/// container they sit under /srv, as for the Python and Java runtimes. See "Demos" in
/// the plan.
///
/// Everything in shared/agent/ is read once, at startup (Program touches
/// <see cref="Agent"/> before it serves anything), so a listener that started keeps
/// what it loaded even if the host folder is replaced under a running container.
/// generator/ is read on every run, so a merged Coolhand PR takes effect without a restart.
/// </summary>
public static class Shared
{
    public static readonly string Root = Environment.GetEnvironmentVariable("QADEMO_ROOT") is { Length: > 0 } root ? root : "/srv";
    public static readonly string SharedDir = Path.Combine(Root, "shared");
    public static readonly string GeneratorDir = Path.Combine(Root, "generator");
    public static readonly string MigrationsDir = Path.Combine(SharedDir, "db", "migrations");

    public static readonly JsonObject Agent = (JsonObject)JsonNode.Parse(Read(Path.Combine(SharedDir, "agent", "agent.json")))!;

    public static string Prompt(string name) => Py.Strip(Read(Path.Combine(SharedDir, "agent", name + ".md")));

    public static JsonObject Schema(string name) =>
        (JsonObject)JsonNode.Parse(Read(Path.Combine(SharedDir, "agent", "schemas", name + ".json")))!;

    /// <summary>A text file as Python's read_text() returns it (UTF-8, universal newlines).</summary>
    public static string Read(string path) => Py.UniversalNewlines(File.ReadAllText(path));
}

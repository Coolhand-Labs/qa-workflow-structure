using System.Text.Json;
using System.Text.Json.Nodes;

namespace QaDemo;

/// <summary>
/// One JSON object per line on stdout, the same shape as the Python listener's logs:
/// {"level": ..., "logger": ..., "msg": ..., plus fields}. The smoke tests and drills
/// read these lines (for example "webhook" entries and their "instance").
/// </summary>
public sealed class Log(string name)
{
    static readonly object Gate = new();
    static readonly JsonSerializerOptions Options = new() { Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

    /// <summary>Where lines go; tests swap it to capture them.</summary>
    public static Action<string> Sink { get; set; } = line =>
    {
        lock (Gate) Console.Out.WriteLine(line);
    };

    public static Log Get(string name) => new(name);

    public void Info(string msg, object? fields = null) => Write("info", msg, fields);
    public void Warning(string msg, object? fields = null) => Write("warning", msg, fields);
    public void Error(string msg, object? fields = null) => Write("error", msg, fields);

    void Write(string level, string msg, object? fields)
    {
        var entry = new JsonObject { ["level"] = level, ["logger"] = name, ["msg"] = msg };
        if (fields is not null)
        {
            var extra = fields as JsonObject ?? JsonSerializer.SerializeToNode(fields, Options) as JsonObject;
            if (extra is not null)
            {
                foreach (var (key, value) in extra.ToList())
                    entry[key] = value?.DeepClone();
            }
        }
        Sink(entry.ToJsonString(Options));
    }
}

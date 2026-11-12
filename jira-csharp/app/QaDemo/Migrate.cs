namespace QaDemo;

/// <summary>
/// Apply the coordination database's SQL migrations (shared/db/migrations/, shared with
/// the other demos) in order.
///
/// Every listener copy runs this on startup. A Postgres advisory lock makes the copies
/// take turns, so each migration is applied exactly once.
/// </summary>
public static class Migrate
{
    const long MigrationLock = 7_100_001;   // arbitrary, fixed advisory lock key

    static readonly Log log = Log.Get("db.migrate");

    public static async Task<List<string>> RunAsync(string url, string? migrationsDir = null)
    {
        migrationsDir ??= Shared.MigrationsDir;
        await using var conn = await Coord.ConnectAsync(url);
        await Execute(conn, $"SELECT pg_advisory_lock({MigrationLock})");
        try
        {
            await Execute(conn, """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    name text PRIMARY KEY,
                    applied_at timestamptz NOT NULL DEFAULT now())
                """);
            var applied = new SortedSet<string>(StringComparer.Ordinal);
            await using (var command = new Npgsql.NpgsqlCommand("SELECT name FROM schema_migrations", conn))
            await using (var reader = await command.ExecuteReaderAsync())
            {
                while (await reader.ReadAsync()) applied.Add(reader.GetString(0));
            }
            var files = Directory.GetFiles(migrationsDir, "*.sql").OrderBy(Path.GetFileName, StringComparer.Ordinal).ToList();
            foreach (var path in files)
            {
                var name = Path.GetFileName(path);
                if (applied.Contains(name)) continue;
                await using var transaction = await conn.BeginTransactionAsync();
                await using (var command = new Npgsql.NpgsqlCommand(await File.ReadAllTextAsync(path), conn, transaction))
                    await command.ExecuteNonQueryAsync();
                await using (var record = new Npgsql.NpgsqlCommand("INSERT INTO schema_migrations (name) VALUES (@n)", conn, transaction))
                {
                    record.Parameters.AddWithValue("n", name);
                    await record.ExecuteNonQueryAsync();
                }
                await transaction.CommitAsync();
                log.Info($"applied migration {name}");
                applied.Add(name);
            }
            return [.. applied];
        }
        finally
        {
            await Execute(conn, $"SELECT pg_advisory_unlock({MigrationLock})");
        }
    }

    static async Task Execute(Npgsql.NpgsqlConnection conn, string sql)
    {
        await using var command = new Npgsql.NpgsqlCommand(sql, conn);
        await command.ExecuteNonQueryAsync();
    }
}

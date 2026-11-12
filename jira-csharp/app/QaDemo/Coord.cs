using Npgsql;

namespace QaDemo;

/// <summary>
/// Coordination database operations: claims, runs, failed attempts, plan versions.
///
/// The claim is the lock that keeps two runs from working the same ticket, on any
/// number of listener copies. It is one conditional statement, so Postgres guarantees
/// exactly one winner. See "Atomic claim" in the plan. The SQL is the Python runtime's,
/// statement for statement.
/// </summary>
public static class Coord
{
    public sealed record ClaimResult(bool Won, Guid? TookOverExpiredRun = null);

    public static async Task<NpgsqlConnection> ConnectAsync(string url)
    {
        var connection = new NpgsqlConnection(ConnectionString(url));
        await connection.OpenAsync();
        return connection;
    }

    /// <summary>postgresql://user:password@host:port/db, as the other runtimes take it, to an Npgsql connection string.</summary>
    public static string ConnectionString(string url)
    {
        if (!url.StartsWith("postgres", StringComparison.Ordinal)) return url;
        var uri = new Uri(url);
        var userInfo = uri.UserInfo.Split(':', 2);
        var builder = new NpgsqlConnectionStringBuilder
        {
            Host = uri.Host,
            Port = uri.Port > 0 ? uri.Port : 5432,
            Database = Uri.UnescapeDataString(uri.AbsolutePath.TrimStart('/')),
            Username = Uri.UnescapeDataString(userInfo[0]),
            Password = userInfo.Length > 1 ? Uri.UnescapeDataString(userInfo[1]) : null,
            Timeout = 5,
            // No Kerberos here; without this Npgsql probes for libgssapi and logs non-JSON errors.
            GssEncryptionMode = GssEncryptionMode.Disable,
        };
        return builder.ConnectionString;
    }

    const string ClaimSql = """
        WITH previous AS (
            SELECT run_id, released_at FROM claims WHERE ticket_id = @ticket_id
        ),
        claimed AS (
            INSERT INTO claims (ticket_id, ticket_key, run_id, claimed_by, claimed_at, expires_at)
            VALUES (@ticket_id, @ticket_key, @run_id, @instance, now(), now() + @expiry)
            ON CONFLICT (ticket_id) DO UPDATE
                SET ticket_key = EXCLUDED.ticket_key, run_id = EXCLUDED.run_id, claimed_by = EXCLUDED.claimed_by,
                    claimed_at = EXCLUDED.claimed_at, expires_at = EXCLUDED.expires_at, released_at = NULL
                WHERE claims.released_at IS NOT NULL OR claims.expires_at < now()
            RETURNING run_id
        )
        SELECT (SELECT run_id FROM claimed), (SELECT run_id FROM previous), (SELECT released_at FROM previous)
        """;

    static NpgsqlCommand Command(NpgsqlConnection conn, string sql, params (string Name, object? Value)[] parameters)
    {
        var command = new NpgsqlCommand(sql, conn);
        foreach (var (name, value) in parameters)
            command.Parameters.AddWithValue(name, value ?? DBNull.Value);
        return command;
    }

    static DateTime Utc(DateTimeOffset at) => at.UtcDateTime;

    /// <summary>
    /// Claim a ticket if nobody holds a live claim on it.
    ///
    /// Takes over a claim that was released or has expired. Taking over an expired,
    /// unreleased claim records an expired-claim failure for the run that held it.
    /// </summary>
    public static async Task<ClaimResult> ClaimAsync(NpgsqlConnection conn, string ticketId, string ticketKey, Guid runId,
                                                     string instance, TimeSpan expiry)
    {
        await using var command = Command(conn, ClaimSql, ("ticket_id", ticketId), ("ticket_key", ticketKey), ("run_id", runId),
                                          ("instance", instance), ("expiry", expiry));
        Guid? won, previousRun;
        bool previousReleased;
        await using (var reader = await command.ExecuteReaderAsync())
        {
            await reader.ReadAsync();
            won = reader.IsDBNull(0) ? null : reader.GetGuid(0);
            previousRun = reader.IsDBNull(1) ? null : reader.GetGuid(1);
            previousReleased = !reader.IsDBNull(2);
        }
        if (won is null) return new ClaimResult(false);
        if (previousRun is { } previous && !previousReleased)
        {
            await RecordFailureAsync(conn, ticketId, ticketKey, previous, "expired_claim");
            await using var expired = Command(conn, "UPDATE runs SET outcome = 'expired' WHERE run_id = @run AND finished_at IS NULL", ("run", previous));
            await expired.ExecuteNonQueryAsync();
            return new ClaimResult(true, previous);
        }
        return new ClaimResult(true);
    }

    /// <summary>True while this run still owns the ticket. Checked before every write to Jira.</summary>
    public static async Task<bool> HoldsClaimAsync(NpgsqlConnection conn, string ticketId, Guid runId)
    {
        await using var command = Command(conn, "SELECT 1 FROM claims WHERE ticket_id = @t AND run_id = @r AND released_at IS NULL",
                                          ("t", ticketId), ("r", runId));
        return await command.ExecuteScalarAsync() is not null;
    }

    /// <summary>"live", "expired" (never released, past expiry: the run crashed or hung), or "none" (released or never claimed).</summary>
    public static async Task<string> ClaimStateAsync(NpgsqlConnection conn, string ticketId)
    {
        await using var command = Command(conn, """
            SELECT CASE WHEN released_at IS NOT NULL THEN 'none'
                        WHEN expires_at < now() THEN 'expired' ELSE 'live' END
            FROM claims WHERE ticket_id = @t
            """, ("t", ticketId));
        return await command.ExecuteScalarAsync() as string ?? "none";
    }

    /// <summary>True the first time a ticket is reported as cut off in this status window.</summary>
    public static async Task<bool> RecordCutoffAlertAsync(NpgsqlConnection conn, string ticketId, string ticketKey, DateTimeOffset windowStart)
    {
        await using var command = Command(conn, """
            INSERT INTO cutoff_alerts (ticket_id, ticket_key, window_start) VALUES (@t, @k, @w)
            ON CONFLICT DO NOTHING RETURNING 1
            """, ("t", ticketId), ("k", ticketKey), ("w", Utc(windowStart)));
        return await command.ExecuteScalarAsync() is not null;
    }

    public static async Task ReleaseAsync(NpgsqlConnection conn, string ticketId, Guid runId)
    {
        await using var command = Command(conn, "UPDATE claims SET released_at = now() WHERE ticket_id = @t AND run_id = @r AND released_at IS NULL",
                                          ("t", ticketId), ("r", runId));
        await command.ExecuteNonQueryAsync();
    }

    public static async Task StartRunAsync(NpgsqlConnection conn, Guid runId, string ticketId, string ticketKey, string mode, string trigger,
                                           DateTimeOffset statusEnteredAt, string instance)
    {
        await using var command = Command(conn, """
            INSERT INTO runs (run_id, ticket_id, ticket_key, mode, trigger, status_entered_at, claimed_by, claimed_at)
            VALUES (@r, @t, @k, @m, @g, @e, @i, now())
            """, ("r", runId), ("t", ticketId), ("k", ticketKey), ("m", mode), ("g", trigger), ("e", Utc(statusEnteredAt)), ("i", instance));
        await command.ExecuteNonQueryAsync();
    }

    public static async Task FinishRunAsync(NpgsqlConnection conn, Guid runId, string outcome)
    {
        await using var command = Command(conn, "UPDATE runs SET finished_at = now(), outcome = @o WHERE run_id = @r", ("o", outcome), ("r", runId));
        await command.ExecuteNonQueryAsync();
    }

    /// <summary>One failed attempt per run: a late finish replaces the expired claim recorded for the same run.</summary>
    public static async Task RecordFailureAsync(NpgsqlConnection conn, string ticketId, string ticketKey, Guid runId, string kind)
    {
        await using var command = Command(conn, """
            INSERT INTO failed_attempts (ticket_id, ticket_key, run_id, kind) VALUES (@t, @k, @r, @kind)
            ON CONFLICT (run_id) DO UPDATE SET kind = EXCLUDED.kind WHERE EXCLUDED.kind = 'late_finish'
            """, ("t", ticketId), ("k", ticketKey), ("r", runId), ("kind", kind));
        await command.ExecuteNonQueryAsync();
    }

    /// <summary>Failed attempts in the current status window (since the ticket entered its status).</summary>
    public static async Task<int> FailuresSinceAsync(NpgsqlConnection conn, string ticketId, DateTimeOffset since)
    {
        await using var command = Command(conn, "SELECT count(*) FROM failed_attempts WHERE ticket_id = @t AND occurred_at >= @s",
                                          ("t", ticketId), ("s", Utc(since)));
        return Convert.ToInt32(await command.ExecuteScalarAsync(), System.Globalization.CultureInfo.InvariantCulture);
    }

    public static async Task<int> NextPlanVersionAsync(NpgsqlConnection conn, string ticketId)
    {
        await using var command = Command(conn, "SELECT coalesce(max(version), 0) + 1 FROM plan_versions WHERE ticket_id = @t", ("t", ticketId));
        return Convert.ToInt32(await command.ExecuteScalarAsync(), System.Globalization.CultureInfo.InvariantCulture);
    }

    /// <param name="requestId">The Anthropic request ID of the call that wrote the plan, which Coolhand matches feedback on.</param>
    public static async Task RecordPlanVersionAsync(NpgsqlConnection conn, string ticketId, string ticketKey, int version, Guid runId,
                                                    string attachmentId, string? requestId = null)
    {
        await using var command = Command(conn, """
            INSERT INTO plan_versions (ticket_id, ticket_key, version, run_id, attachment_id, coolhand_trace_id)
            VALUES (@t, @k, @v, @r, @a, @q)
            """, ("t", ticketId), ("k", ticketKey), ("v", version), ("r", runId), ("a", attachmentId), ("q", requestId));
        await command.ExecuteNonQueryAsync();
    }

    public static async Task<string?> PlanVersionTraceAsync(NpgsqlConnection conn, string ticketId, int version)
    {
        await using var command = Command(conn, "SELECT coolhand_trace_id FROM plan_versions WHERE ticket_id = @t AND version = @v",
                                          ("t", ticketId), ("v", version));
        return await command.ExecuteScalarAsync() as string;
    }

    /// <summary>(version, attachment_id) of the newest plan posted for a ticket, or null.</summary>
    public static async Task<(int Version, string AttachmentId)?> LatestPlanVersionAsync(NpgsqlConnection conn, string ticketId)
    {
        await using var command = Command(conn, "SELECT version, attachment_id FROM plan_versions WHERE ticket_id = @t ORDER BY version DESC LIMIT 1",
                                          ("t", ticketId));
        await using var reader = await command.ExecuteReaderAsync();
        return await reader.ReadAsync() ? (reader.GetInt32(0), reader.GetString(1)) : null;
    }

    /// <summary>
    /// Record pass or fail on the latest plan version; returns its version, or null if there was nothing to record.
    ///
    /// windowStart is when the ticket entered Ready for Development or Revising (from its
    /// status history). Each review is recorded once, on the version that was in review:
    /// seeing the same window again (a duplicate webhook, another event for the ticket,
    /// the poller, even after the revise run has posted the next version) records nothing.
    /// A version can be reviewed more than once: Fail Review with no comments leaves the
    /// same version in review, and the next Pass Review or Fail Review, a new window,
    /// replaces the outcome.
    /// </summary>
    public static async Task<int?> RecordReviewAsync(NpgsqlConnection conn, string ticketId, string outcome, DateTimeOffset windowStart)
    {
        await using var command = Command(conn, """
            UPDATE plan_versions SET review_outcome = @o, reviewed_at = now(), review_window_at = @w
            WHERE ticket_id = @t AND version = (
                SELECT max(version) FROM plan_versions WHERE ticket_id = @t)
              AND NOT EXISTS (SELECT 1 FROM plan_versions
                              WHERE ticket_id = @t AND review_window_at = @w)
            RETURNING version
            """, ("o", outcome), ("w", Utc(windowStart)), ("t", ticketId));
        return await command.ExecuteScalarAsync() is int version ? version : null;
    }

    public static DateTimeOffset Now() => DateTimeOffset.UtcNow;
}

package com.example.qademo;

import java.io.IOException;
import java.net.InetAddress;
import java.net.UnknownHostException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.Map;

/**
 * Settings for the listener and agent, read from the environment.
 *
 * <p>Every timing value is configurable so the failure drills can shrink them
 * (for example a 20-second claim expiry) and finish in minutes.
 */
public record Config(
        String coordDbUrl,
        String adoOrgUrl,           // e.g. https://dev.azure.com/your-org
        String adoProject,
        String adoPat,              // the agent acts as this token's owner
        Path stateDir,
        String instanceId,
        Duration claimExpiry,
        double timeBudgetS,         // self-check time budget; always less than the claim expiry
        int maxIterations,          // self-check iteration cap
        int failedAttemptLimit,     // no more runs after this many failures in a status window
        double pollIntervalS,       // how often the poller runs (one copy at a time)
        Duration stateAge,          // how long a ticket sits unclaimed in a working status before the poller takes it
        String smtpHost,
        int smtpPort,
        String opsEmail,            // late finishes
        String techopsEmail) {      // the poller's stuck-ticket alerts

    public byte[] webhookSecret() throws IOException {
        return Py.strip(Files.readString(stateDir.resolve("webhook_secret"))).getBytes(StandardCharsets.UTF_8);
    }

    public static Config load() {
        return load(System.getenv());
    }

    public static Config load(Map<String, String> env) {
        Duration expiry = seconds(env.getOrDefault("CLAIM_EXPIRY_SECONDS", "300"));
        double budget = Double.parseDouble(env.getOrDefault("TIME_BUDGET_SECONDS", "240"));
        if (budget * 1000 >= expiry.toMillis()) {
            throw new IllegalArgumentException("TIME_BUDGET_SECONDS must be less than CLAIM_EXPIRY_SECONDS");
        }
        String coordDbUrl = env.get("COORD_DB_URL");
        if (coordDbUrl == null) throw new IllegalArgumentException("COORD_DB_URL is required");
        String instance = env.getOrDefault("INSTANCE_ID", "");
        return new Config(
                coordDbUrl,
                env.getOrDefault("ADO_ORG_URL", "").replaceAll("/+$", ""),
                env.getOrDefault("ADO_PROJECT", "QA-Test-Planning-Demo"),
                env.getOrDefault("ADO_PAT", ""),
                Path.of(env.getOrDefault("STATE_DIR", "/state")),
                instance.isEmpty() ? hostname() : instance,
                expiry,
                budget,
                Integer.parseInt(env.getOrDefault("MAX_ITERATIONS", "3")),
                Integer.parseInt(env.getOrDefault("FAILED_ATTEMPT_LIMIT", "3")),
                Double.parseDouble(env.getOrDefault("POLL_INTERVAL_SECONDS", "60")),
                seconds(env.getOrDefault("STATE_AGE_SECONDS", "300")),
                env.getOrDefault("SMTP_HOST", "mail"),
                Integer.parseInt(env.getOrDefault("SMTP_PORT", "1025")),
                env.getOrDefault("OPS_EMAIL", "ops@example.com"),
                env.getOrDefault("TECHOPS_EMAIL", "techops@example.com"));
    }

    private static Duration seconds(String value) {
        return Duration.ofMillis(Math.round(Double.parseDouble(value) * 1000));
    }

    private static String hostname() {
        try {
            return InetAddress.getLocalHost().getHostName();
        } catch (UnknownHostException err) {
            return "unknown";
        }
    }
}

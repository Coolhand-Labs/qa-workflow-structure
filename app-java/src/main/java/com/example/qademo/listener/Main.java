package com.example.qademo.listener;

import com.example.qademo.Config;
import com.example.qademo.Coord;
import com.example.qademo.Json;
import com.example.qademo.Log;
import com.example.qademo.agent.Llm;
import com.example.qademo.db.Migrate;
import com.example.qademo.jira.JiraError;
import com.example.qademo.listener.Webhook.Event;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.NoSuchFileException;
import java.sql.Connection;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;

/**
 * The listener: receives Jira webhooks, starts agent runs, and runs the poller.
 *
 * <p>Several copies run behind the load balancer. Anything they must agree on
 * goes through the coordination database, never local memory.
 *
 * <p>Endpoints:
 * <ul>
 *   <li>POST /jira/webhook  signed Jira deliveries
 *   <li>GET  /health        database, schema and secret status for this copy
 * </ul>
 */
public final class Main {
    private static final Log log = Log.get("listener");

    private final Config settings;
    private final Dispatch.Context context;

    private Main(Config settings, Dispatch.Context context) {
        this.settings = settings;
        this.context = context;
    }

    public static void main(String[] args) throws Exception {
        Config settings = Config.load();
        Dispatch.Context context = new Dispatch.Context(settings, Llm.fromEnv(), Executors.newFixedThreadPool(4));
        Main main = new Main(settings, context);

        List<String> applied = Migrate.migrate(settings.coordDbUrl());
        log.info("listener started", Log.fields("instance", settings.instanceId(), "migrations", applied, "runtime", "java"));
        CountDownLatch stop = new CountDownLatch(1);
        Poller.start(context, stop);

        HttpServer server = HttpServer.create(new InetSocketAddress(8000), 0);
        // Jira and database calls block; every request gets its own virtual thread.
        server.setExecutor(Executors.newVirtualThreadPerTaskExecutor());
        server.createContext("/", main::route);
        server.start();
        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            stop.countDown();
            server.stop(1);
        }));
    }

    private void route(HttpExchange exchange) throws IOException {
        try (exchange) {
            String path = exchange.getRequestURI().getPath();
            String method = exchange.getRequestMethod();
            if (path.equals("/jira/webhook") && method.equals("POST")) {
                jiraWebhook(exchange);
            } else if (path.equals("/health") && method.equals("GET")) {
                health(exchange);
            } else {
                send(exchange, path.equals("/jira/webhook") || path.equals("/health") ? 405 : 404, null);
            }
        } catch (RuntimeException err) {
            log.error("request failed", Log.fields("error", err.getClass().getSimpleName() + ": " + err.getMessage()));
        }
    }

    private void jiraWebhook(HttpExchange exchange) throws IOException {
        byte[] body = exchange.getRequestBody().readAllBytes();
        byte[] secret;
        try {
            secret = settings.webhookSecret();
        } catch (NoSuchFileException err) {
            // Bootstrap writes the secret before it registers the webhook, so this
            // only happens if someone calls the endpoint before setup finished.
            send(exchange, 503, null);
            return;
        }
        if (!Webhook.signatureValid(secret, body, exchange.getRequestHeaders().getFirst("X-Hub-Signature"))) {
            log.warning("rejected webhook with a missing or invalid signature", Log.fields("instance", settings.instanceId()));
            send(exchange, 401, null);
            return;
        }

        Event event = Webhook.parseEvent(body);
        Map<String, Object> fields = Log.fields("instance", settings.instanceId(), "event", event.event(), "ticket", event.ticketKey(),
                                                "status", event.status(), "status_change", event.statusChange() == null ? null
                                                        : List.of(event.statusChange().from(), event.statusChange().to()));
        // Only status changes, new tickets and a person changing the assignee (to
        // hand a Revising ticket back by unassigning it) can mean work. Other field
        // edits can't, and neither can the agent's own assign and unassign.
        if (event.ticketId() != null && (event.statusChange() != null || event.event().equals("jira:issue_created")
                                         || (event.assigneeChanged() && madeByAPerson(event)))) {
            try {
                fields.put("action", Dispatch.handleChange(context, event.ticketId(), event.statusChange(), "webhook"));
            } catch (JiraError | SQLException err) {
                // The poller picks the ticket up later; don't make Jira retry.
                fields.put("action", "error: " + err.getMessage());
                log.error("webhook handling failed", fields);
                send(exchange, 204, null);
                return;
            }
        }
        log.info("webhook", fields);
        send(exchange, 204, null);
    }

    private boolean madeByAPerson(Event event) {
        try {
            return !context.jira().username().equals(event.actor());
        } catch (JiraError err) {
            return false;   // can't tell yet (bootstrap still running); the poller is the safety net
        }
    }

    private void health(HttpExchange exchange) throws IOException {
        Map<String, Object> checks = new LinkedHashMap<>();
        checks.put("instance", settings.instanceId());
        try (Connection conn = Coord.connect(settings.coordDbUrl(), 3); Statement st = conn.createStatement();
             ResultSet rs = st.executeQuery("SELECT name FROM schema_migrations ORDER BY name")) {
            List<String> names = new ArrayList<>();
            while (rs.next()) names.add(rs.getString(1));
            checks.put("migrations", names);
            checks.put("database", "ok");
        } catch (SQLException err) {
            checks.put("database", "error: " + err.getClass().getSimpleName());
        }
        checks.put("webhook_secret", Files.exists(settings.stateDir().resolve("webhook_secret")) ? "present" : "missing (run bootstrap)");
        checks.put("runtime", "java");
        send(exchange, "ok".equals(checks.get("database")) ? 200 : 503, Json.write(checks));
    }

    private static void send(HttpExchange exchange, int status, String json) throws IOException {
        if (json == null) {
            exchange.sendResponseHeaders(status, -1);
            return;
        }
        byte[] bytes = json.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set("Content-Type", "application/json");
        exchange.sendResponseHeaders(status, bytes.length);
        try (OutputStream out = exchange.getResponseBody()) {
            out.write(bytes);
        }
    }
}

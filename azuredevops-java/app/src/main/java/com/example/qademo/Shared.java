package com.example.qademo;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;

/**
 * What both runtimes read from the repository, so the Python and Java agents can't drift apart.
 *
 * <p>shared/agent/ holds the system prompts, the output schemas, the
 * request_metadata label, the Coolhand workload and the critic severities;
 * shared/db/migrations/ the coordination database schema; generator/ the
 * generator source material. In the container they sit under /srv, as for
 * the Python runtime. See "Runtimes" in the plan.
 */
public final class Shared {
    public static final Path ROOT = Path.of(System.getProperty("qademo.root",
            System.getenv().getOrDefault("QADEMO_ROOT", "/srv")));
    public static final Path SHARED_DIR = ROOT.resolve("shared");
    public static final Path GENERATOR_DIR = ROOT.resolve("generator");
    public static final JsonNode AGENT = Json.parse(read(SHARED_DIR.resolve("agent/agent.json")));

    private Shared() {}

    public static String prompt(String name) {
        return Py.strip(read(SHARED_DIR.resolve("agent/" + name + ".md")));
    }

    public static ObjectNode schema(String name) {
        return (ObjectNode) Json.parse(read(SHARED_DIR.resolve("agent/schemas/" + name + ".json")));
    }

    /** A text file as Python's read_text() returns it (UTF-8, universal newlines). */
    public static String read(Path path) {
        try {
            return Py.universalNewlines(Files.readString(path));
        } catch (IOException err) {
            throw new UncheckedIOException(err);
        }
    }
}

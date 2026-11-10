package com.example.qademo;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * JSON log lines on stdout, in the Python runtime's shape:
 * {"level": "info", "logger": "agent.run", "msg": "run finished", ...fields}.
 * The smoke tests and drills read these lines, so both runtimes write the same keys.
 */
public final class Log {
    private final String name;

    private Log(String name) {
        this.name = name;
    }

    public static Log get(String name) {
        return new Log(name);
    }

    /** Fields in the order given: fields("ticket", key, "run_id", runId). */
    public static Map<String, Object> fields(Object... keysAndValues) {
        Map<String, Object> out = new LinkedHashMap<>();
        for (int i = 0; i < keysAndValues.length; i += 2) out.put((String) keysAndValues[i], keysAndValues[i + 1]);
        return out;
    }

    public void info(String msg, Map<String, Object> fields) {
        write("info", msg, fields);
    }

    public void info(String msg) {
        write("info", msg, Map.of());
    }

    public void warning(String msg, Map<String, Object> fields) {
        write("warning", msg, fields);
    }

    public void error(String msg, Map<String, Object> fields) {
        write("error", msg, fields);
    }

    private void write(String level, String msg, Map<String, Object> fields) {
        Map<String, Object> entry = new LinkedHashMap<>();
        entry.put("level", level);
        entry.put("logger", name);
        entry.put("msg", msg);
        entry.putAll(fields);
        String line = Json.write(entry);
        synchronized (System.out) {
            System.out.println(line);
        }
    }
}

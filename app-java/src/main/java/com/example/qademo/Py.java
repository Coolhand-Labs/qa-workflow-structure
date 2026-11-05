package com.example.qademo;

import java.util.ArrayList;
import java.util.List;

/**
 * Python's string rules, where the agent's output depends on them.
 *
 * <p>The two runtimes must produce the same prompts, plans and comments
 * byte for byte (tests/parity/cases.json), so whitespace, line splitting and
 * repr() follow Python, not Java's slightly different definitions.
 */
public final class Py {
    private Py() {}

    /** Python's str.isspace() for one character. */
    public static boolean isSpace(int c) {
        return switch (c) {
            case ' ', '\t', '\n', 0x0b, '\f', '\r', 0x1c, 0x1d, 0x1e, 0x1f, 0x85, 0xa0, 0x1680, 0x2028, 0x2029, 0x202f,
                 0x205f, 0x3000 -> true;
            default -> c >= 0x2000 && c <= 0x200a;
        };
    }

    /** str.strip() */
    public static String strip(String s) {
        int start = 0, end = s.length();
        while (start < end && isSpace(s.charAt(start))) start++;
        while (end > start && isSpace(s.charAt(end - 1))) end--;
        return s.substring(start, end);
    }

    /** str.strip(chars) */
    public static String strip(String s, String chars) {
        int start = 0, end = s.length();
        while (start < end && chars.indexOf(s.charAt(start)) >= 0) start++;
        while (end > start && chars.indexOf(s.charAt(end - 1)) >= 0) end--;
        return s.substring(start, end);
    }

    /** " ".join(s.split()): collapse every run of whitespace to one space. */
    public static String collapse(String s) {
        return String.join(" ", split(s));
    }

    /** str.split() with no separator. */
    public static List<String> split(String s) {
        List<String> out = new ArrayList<>();
        int i = 0, n = s.length();
        while (i < n) {
            while (i < n && isSpace(s.charAt(i))) i++;
            int start = i;
            while (i < n && !isSpace(s.charAt(i))) i++;
            if (i > start) out.add(s.substring(start, i));
        }
        return out;
    }

    /** str.splitlines() */
    public static List<String> splitlines(String s) {
        List<String> out = new ArrayList<>();
        int start = 0, i = 0, n = s.length();
        while (i < n) {
            char c = s.charAt(i);
            boolean breaks = c == '\n' || c == '\r' || c == 0x0b || c == '\f' || c == 0x1c || c == 0x1d || c == 0x1e
                             || c == 0x85 || c == 0x2028 || c == 0x2029;
            if (breaks) {
                out.add(s.substring(start, i));
                i += (c == '\r' && i + 1 < n && s.charAt(i + 1) == '\n') ? 2 : 1;
                start = i;
            } else {
                i++;
            }
        }
        if (start < n) out.add(s.substring(start));
        return out;
    }

    /** What Python's text-mode read_text() returns: universal newlines. */
    public static String universalNewlines(String s) {
        return s.replace("\r\n", "\n").replace('\r', '\n');
    }

    /** repr() of a str, as it appears in messages such as "Actor 'X' isn't used". */
    public static String repr(String s) {
        char quote = s.indexOf('\'') >= 0 && s.indexOf('"') < 0 ? '"' : '\'';
        StringBuilder out = new StringBuilder().append(quote);
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == quote || c == '\\') out.append('\\').append(c);
            else if (c == '\n') out.append("\\n");
            else if (c == '\r') out.append("\\r");
            else if (c == '\t') out.append("\\t");
            else if (c < 0x20 || c == 0x7f) out.append(String.format("\\x%02x", (int) c));
            else out.append(c);
        }
        return out.append(quote).toString();
    }

    /** repr() of a list of str, e.g. ['Begin Generation', 'Submit for Review']. */
    public static String repr(List<String> items) {
        return "[" + String.join(", ", items.stream().map(Py::repr).toList()) + "]";
    }
}

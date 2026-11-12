using System.Globalization;
using System.Text;

namespace QaDemo;

/// <summary>
/// Python's string rules, where the agent's output depends on them.
///
/// The runtimes must produce the same prompts, plans and comments byte for byte
/// (shared/parity/cases.json), so whitespace, line splitting, slicing and repr()
/// follow Python, not .NET's slightly different definitions.
/// </summary>
public static class Py
{
    /// <summary>Python's str.isspace() for one character.</summary>
    public static bool IsSpace(char c) => (int)c switch
    {
        0x20 or 0x09 or 0x0a or 0x0b or 0x0c or 0x0d or 0x1c or 0x1d or 0x1e or 0x1f or 0x85 or 0xa0
            or 0x1680 or 0x2028 or 0x2029 or 0x202f or 0x205f or 0x3000 => true,
        var code => code >= 0x2000 && code <= 0x200a,
    };

    /// <summary>str.strip()</summary>
    public static string Strip(string s)
    {
        int start = 0, end = s.Length;
        while (start < end && IsSpace(s[start])) start++;
        while (end > start && IsSpace(s[end - 1])) end--;
        return s[start..end];
    }

    /// <summary>str.strip(chars)</summary>
    public static string Strip(string s, string chars)
    {
        int start = 0, end = s.Length;
        while (start < end && chars.Contains(s[start])) start++;
        while (end > start && chars.Contains(s[end - 1])) end--;
        return s[start..end];
    }

    /// <summary>str.split() with no separator.</summary>
    public static List<string> Split(string s)
    {
        var output = new List<string>();
        int i = 0, n = s.Length;
        while (i < n)
        {
            while (i < n && IsSpace(s[i])) i++;
            int start = i;
            while (i < n && !IsSpace(s[i])) i++;
            if (i > start) output.Add(s[start..i]);
        }
        return output;
    }

    /// <summary>" ".join(s.split()): collapse every run of whitespace to one space.</summary>
    public static string Collapse(string s) => string.Join(' ', Split(s));

    /// <summary>str.splitlines()</summary>
    public static List<string> SplitLines(string s)
    {
        var output = new List<string>();
        int start = 0, i = 0, n = s.Length;
        while (i < n)
        {
            char c = s[i];
            bool breaks = (int)c is 0x0a or 0x0d or 0x0b or 0x0c or 0x1c or 0x1d or 0x1e or 0x85 or 0x2028 or 0x2029;
            if (breaks)
            {
                output.Add(s[start..i]);
                i += c == '\r' && i + 1 < n && s[i + 1] == '\n' ? 2 : 1;
                start = i;
            }
            else
            {
                i++;
            }
        }
        if (start < n) output.Add(s[start..]);
        return output;
    }

    /// <summary>What Python's text-mode read_text() returns: universal newlines.</summary>
    public static string UniversalNewlines(string s) => s.Replace("\r\n", "\n").Replace('\r', '\n');

    /// <summary>len(s): Python counts code points, not UTF-16 units.</summary>
    public static int Len(string s) => s.EnumerateRunes().Count();

    /// <summary>s[:count], counted in code points.</summary>
    public static string Head(string s, int count)
    {
        var builder = new StringBuilder();
        foreach (var rune in s.EnumerateRunes())
        {
            if (count-- <= 0) break;
            builder.Append(rune.ToString());
        }
        return builder.ToString();
    }

    /// <summary>repr() of a str, as it appears in messages such as "Actor 'X' isn't used".</summary>
    public static string Repr(string s)
    {
        char quote = s.Contains('\'') && !s.Contains('"') ? '"' : '\'';
        var output = new StringBuilder().Append(quote);
        foreach (char c in s)
        {
            if (c == quote || c == '\\') output.Append('\\').Append(c);
            else if (c == '\n') output.Append("\\n");
            else if (c == '\r') output.Append("\\r");
            else if (c == '\t') output.Append("\\t");
            else if (c < 0x20 || c == 0x7f) output.Append("\\x").Append(((int)c).ToString("x2", CultureInfo.InvariantCulture));
            else output.Append(c);
        }
        return output.Append(quote).ToString();
    }

    /// <summary>repr() of a list of str, e.g. ['Begin Generation', 'Submit for Review'].</summary>
    public static string Repr(IEnumerable<string> items) => "[" + string.Join(", ", items.Select(Repr)) + "]";
}

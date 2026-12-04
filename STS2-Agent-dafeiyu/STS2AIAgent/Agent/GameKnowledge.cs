using System.Text;
using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>
/// The game's own mechanics for the ids on the current frame, looked up from the committed knowledge
/// index and injected into the prompt.
/// </summary>
/// <remarks>
/// This is the gap the 2026-12-03 reports kept pointing at: "the model does not know the rules, so it
/// guesses". It was literal. The repository ships <c>docs/game-knowledge/</c> -- 259 powers with their
/// stack type and hook effect, 123 monsters with every move's damage and powers, 579 cards -- and the
/// mod embedded none of it. The model saw a compact frame saying
/// <c>"powers":["SLOW_POWER 1 [debuff]","STRENGTH_POWER 10"]</c> and had to infer from the names alone
/// what Slow does, how much 10 Strength is worth, and whether the Bygone Effigy's 23 damage was going
/// to be bigger next turn.
///
/// The whole index is far too large for a prompt (~30 MB of Markdown), so this reads only the rows for
/// the ids actually present, and only on the screens where a mechanic changes a decision. A typical
/// combat frame resolves to a few hundred characters.
///
/// <para>
/// Nothing here invents a fact. A row that is missing, or whose effect the index itself marks as
/// undetected, is left out rather than guessed at, and the whole block is empty when nothing matches --
/// an absent lookup must never read as "this power does nothing".
/// </para>
/// </remarks>
internal static class GameKnowledge
{
    /// <summary>The knowledge index files, embedded by the mod project.</summary>
    private const string PowersResource = "STS2AIAgent.GameKnowledge.powers.md";
    private const string MonstersResource = "STS2AIAgent.GameKnowledge.monster-behaviors.md";

    /// <summary>How much of one lookup block may be injected, so a boss room cannot flood the prompt.</summary>
    internal const int MaxInjectedCharacters = 1200;

    /// <summary>Rows whose effect the index could not read; injecting them would be a guess.</summary>
    /// <remarks>
    /// Matched against the WHOLE cell, not searched inside it. A monster row is a semicolon-separated
    /// list of moves, and several of them legitimately read "(no command in move body)" -- the Bygone
    /// Effigy's sleep moves do -- while the row's attacking moves state their damage. Treating a
    /// substring as "the whole row is unreadable" dropped the one monster the 2026-12-03 run lost to.
    /// </remarks>
    private static readonly string[] UnreadableEffects =
    [
        "no hook effect detected in source",
        "(no command in move body)"
    ];

    private static readonly Lazy<Dictionary<string, string>> Powers =
        new(() => Load(PowersResource, effectColumn: 4));
    private static readonly Lazy<Dictionary<string, string>> Monsters =
        new(() => Load(MonstersResource, effectColumn: 1));

    /// <summary>
    /// The mechanics for everything on this frame, or an empty string when nothing is known.
    /// </summary>
    /// <remarks>
    /// Reads <c>combat.enemies[].enemy_id</c> and <c>combat.enemies[].powers[]</c>, plus the player's
    /// own <c>powers[]</c>. Enemy ids in the frame are SCREAMING_SNAKE ("BYGONE_EFFIGY") while the index
    /// keys are PascalCase ("BygoneEffigy"), and power entries are "SLOW_POWER 1 [debuff]" -- a display
    /// string, not a key -- so both are normalized before lookup.
    /// </remarks>
    internal static string Describe(string? snapshotJson)
    {
        if (string.IsNullOrWhiteSpace(snapshotJson))
        {
            return string.Empty;
        }

        try
        {
            using var document = JsonDocument.Parse(snapshotJson);
            var root = document.RootElement;
            var state = root.TryGetProperty("state", out var nested) && nested.ValueKind == JsonValueKind.Object
                ? nested
                : root;
            if (state.ValueKind != JsonValueKind.Object
                || !state.TryGetProperty("combat", out var combat)
                || combat.ValueKind != JsonValueKind.Object)
            {
                return string.Empty;
            }

            var builder = new StringBuilder();

            if (combat.TryGetProperty("enemies", out var enemies) && enemies.ValueKind == JsonValueKind.Array)
            {
                foreach (var enemy in enemies.EnumerateArray())
                {
                    if (enemy.ValueKind != JsonValueKind.Object || IsDead(enemy))
                    {
                        continue;
                    }

                    AppendMonster(builder, ReadString(enemy, "enemy_id"));
                    AppendPowers(builder, ReadStrings(enemy, "powers"));
                }
            }

            if (combat.TryGetProperty("player", out var player) && player.ValueKind == JsonValueKind.Object)
            {
                AppendPowers(builder, ReadStrings(player, "powers"));
            }

            return builder.Length == 0 ? string.Empty : builder.ToString().TrimEnd();
        }
        catch (JsonException)
        {
            return string.Empty;
        }
    }

    private static void AppendMonster(StringBuilder builder, string? enemyId)
    {
        if (string.IsNullOrWhiteSpace(enemyId))
        {
            return;
        }

        if (!Monsters.Value.TryGetValue(Normalize(enemyId), out var row))
        {
            return;
        }

        builder.Append("- ").Append(enemyId).Append(": ").AppendLine(Clamp(row) ?? row);
    }

    private static void AppendPowers(StringBuilder builder, IEnumerable<string> powers)
    {
        foreach (var power in powers)
        {
            // "SLOW_POWER 1 [debuff]" -> "SLOW_POWER"; the stack count is already in the frame.
            var id = PowerId(power);
            if (id.Length == 0 || !Powers.Value.TryGetValue(Normalize(id), out var row))
            {
                continue;
            }

            builder.Append("- ").Append(id).Append(": ").AppendLine(Clamp(row) ?? row);
        }
    }

    /// <summary>The power's id from a display entry, dropping the stack count and the bracket tag.</summary>
    private static string PowerId(string entry)
    {
        var text = entry.Trim();
        var bracket = text.IndexOf('[');
        if (bracket > 0)
        {
            text = text[..bracket].TrimEnd();
        }

        var space = text.LastIndexOf(' ');
        return space > 0 && int.TryParse(text[(space + 1)..], out _) ? text[..space] : text;
    }

    /// <summary>
    /// "BYGONE_EFFIGY" and "BygoneEffigy" and "bygone-effigy" all become "bygoneeffigy", because the
    /// frame, the index and the C# type name spell the same enemy three different ways.
    /// </summary>
    private static string Normalize(string id)
    {
        var builder = new StringBuilder(id.Length);
        foreach (var c in id)
        {
            if (char.IsLetterOrDigit(c))
            {
                builder.Append(char.ToLowerInvariant(c));
            }
        }

        return builder.ToString();
    }

    /// <summary>One row's effect text, or null when the index itself could not read it.</summary>
    private static string? Clamp(string row)
    {
        var text = row.Trim();
        if (text.Length == 0 || UnreadableEffects.Contains(text, StringComparer.OrdinalIgnoreCase))
        {
            return null;
        }

        return text.Length <= MaxInjectedCharacters
            ? text
            : text[..MaxInjectedCharacters].TrimEnd() + " ...";
    }

    /// <summary>
    /// Reads a Markdown table into <c>normalized name -> effect cell</c>.
    /// </summary>
    /// <remarks>
    /// The columns differ per file: <c>powers.md</c> is Name/Type/StackType/Hook/Effect (effect last),
    /// and <c>monster-behaviors.md</c> is Name/Moves/Passive (moves second). The caller names the column
    /// that carries the mechanic. A row with fewer cells than expected is skipped rather than shifted.
    /// </remarks>
    private static Dictionary<string, string> Load(string resourceName, int effectColumn)
    {
        var table = new Dictionary<string, string>(StringComparer.Ordinal);
        var text = ReadEmbedded(resourceName);
        if (text == null)
        {
            // The resource is missing: an empty table means the feature is inert, not that the game
            // has no mechanics. The build embeds the file, so this is a packaging bug, and it is
            // recorded once rather than thrown from the prompt path.
            return table;
        }

        foreach (var line in text.Split('\n'))
        {
            if (line.Length == 0 || line[0] != '|')
            {
                continue;
            }

            var cells = SplitRow(line);
            if (cells.Count <= effectColumn || cells[0].Length == 0)
            {
                continue;
            }

            var name = cells[0];
            if (name is "Name" or "---" || name.All(c => c == '-'))
            {
                continue;
            }

            var effect = cells[effectColumn].Trim();
            if (effect.Length == 0 || UnreadableEffects.Contains(effect, StringComparer.OrdinalIgnoreCase))
            {
                continue;
            }

            table[Normalize(name)] = effect;
        }

        return table;
    }

    /// <summary>The cells of one Markdown table row, with the pipes removed and each trimmed.</summary>
    /// <remarks>
    /// The line starts with a pipe, so the first cell runs from index 1 to the next unescaped pipe. A
    /// trailing pipe is common in these tables and simply yields no extra cell.
    /// </remarks>
    private static List<string> SplitRow(string line)
    {
        var cells = new List<string>();
        var start = 1;
        for (var i = 1; i < line.Length; i++)
        {
            if (line[i] != '|')
            {
                continue;
            }

            // An escaped pipe inside a cell is not a separator.
            if (line[i - 1] == '\\')
            {
                continue;
            }

            cells.Add(line[start..i].Trim());
            start = i + 1;
        }

        // Text after the last pipe (a row written without a closing pipe) is a cell too.
        if (start < line.Length)
        {
            var tail = line[start..].Trim();
            if (tail.Length > 0)
            {
                cells.Add(tail);
            }
        }

        return cells;
    }

    private static string? ReadEmbedded(string name)
    {
        var assembly = typeof(GameKnowledge).Assembly;
        using var stream = assembly.GetManifestResourceStream(name);
        if (stream == null)
        {
            return null;
        }

        using var reader = new StreamReader(stream, Encoding.UTF8, detectEncodingFromByteOrderMarks: true);
        return reader.ReadToEnd();
    }

    private static bool IsDead(JsonElement enemy) =>
        enemy.TryGetProperty("is_alive", out var alive) && alive.ValueKind == JsonValueKind.False
        || enemy.TryGetProperty("alive", out var living) && living.ValueKind == JsonValueKind.False;

    private static string? ReadString(JsonElement owner, string name) =>
        owner.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;

    private static IEnumerable<string> ReadStrings(JsonElement owner, string name)
    {
        if (!owner.TryGetProperty(name, out var value) || value.ValueKind != JsonValueKind.Array)
        {
            yield break;
        }

        foreach (var item in value.EnumerateArray())
        {
            if (item.ValueKind == JsonValueKind.String && item.GetString() is { Length: > 0 } text)
            {
                yield return text;
            }
        }
    }
}

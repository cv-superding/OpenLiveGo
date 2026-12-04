using System.Text.Json;
using System.Text.RegularExpressions;

namespace STS2AIAgent.Agent;

/// <summary>
/// Spends a potion when the turn is lethal and the potion is what saves it.
/// </summary>
/// <remarks>
/// A potion is the one resource whose whole purpose is the turn you would otherwise lose, and this
/// build never spent one on that turn: <c>CombatPlanner</c> only ever considered <c>play_card</c>, so a
/// frame with lethal incoming and a healing or blocking potion in the belt ended the turn and died.
/// The 2026-12-03 run carried an Explosive Ampoule through six floors without ever using it, then lost
/// a fight at 0/80 with the enemy on 8/127.
///
/// The rule is deliberately narrow, because a potion spent on a turn that survives anyway is a
/// potion wasted on a fight that was never in doubt:
/// <list type="bullet">
/// <item>Only when the shown attacks would kill: incoming damage past the player's block is at least
/// their current HP. Anything less and the cards get their chance first.</item>
/// <item>Only a potion whose own stated numbers fix that: a heal or enough block that closes the gap,
/// or enough damage to kill the attacker whose damage is the gap.</item>
/// <item>Never on a frame where the numbers are not stated. An unreadable potion is not evidence.</item>
/// </list>
/// </remarks>
internal static class PotionRescue
{
    /// <summary>The potion to spend, or null when this turn is not a rescue.</summary>
    internal readonly record struct Pick(JevOption? Chosen, string Reason);

    /// <summary>
    /// Damage phrased as "对所有敌人造成N点伤害" -- the Explosive Ampoule's own wording.
    /// </summary>
    /// <remarks>
    /// The board-wide wording is what makes it a rescue rather than a single-target chip: it lands on
    /// the attacker whose hit makes the turn lethal without this rule having to guess which enemy a
    /// single-target potion would be pointed at.
    /// </remarks>
    private static readonly Regex AllEnemiesDamagePattern = new(
        @"(?:对所有敌人|to all enemies).{0,12}(?:造成|deal)\s*(?<n>[0-9]+)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex BlockPattern = new(
        @"(?:获得|gain)\s*(?<n>[0-9]+)\s*(?:点格挡|block)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex HealPattern = new(
        @"(?:恢复|回复|heal|restore)\s*(?<n>[0-9]+)\s*(?:点生命|点生命值|hp|health)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    internal static Pick Choose(string snapshotJson, List<JevOption> options)
    {
        if (!TryReadDanger(snapshotJson, out var hp, out var block, out var incoming, out var attackers))
        {
            return new Pick(null, "not a lethal combat frame");
        }

        var unblocked = Math.Max(0, incoming - block);
        if (unblocked < hp)
        {
            return new Pick(null, "the shown attacks do not kill this turn");
        }

        var gap = unblocked - hp;

        // A heal or a block covers the gap directly. A damage potion covers it indirectly by killing
        // the attacker: the damage it was about to deal never lands, which is worth its whole attack
        // and not just the gap. Both are read from the potion's own resolved text, so a potion whose
        // numbers this build cannot read is never chosen.
        var best = (Option: (JevOption?)null, Covered: 0, Reason: string.Empty);
        foreach (var option in options)
        {
            if (!string.Equals(option.Action, "use_potion", StringComparison.Ordinal))
            {
                continue;
            }

            var text = option.Description ?? string.Empty;

            var heal = Match(HealPattern, text);
            if (heal > 0 && heal > best.Covered)
            {
                best = (option, heal, $"drink {Describe(option)}: heals {heal}, and the turn is lethal");
            }

            var gained = Match(BlockPattern, text);
            if (gained > 0 && gained > best.Covered)
            {
                best = (option, gained, $"drink {Describe(option)}: gains {gained} block, and the turn is lethal");
            }

            // Only a board-wide damage potion is read this way. A single-target one might not hit the
            // attacker whose damage makes the turn lethal, and guessing which enemy it lands on is the
            // planner's job, not this rule's. What it removes is the attack of every enemy whose HP it
            // covers -- a 10-damage Ampoule against a 9 HP attacker removes that attacker's whole hit,
            // which is the 2026-12-03 frame exactly.
            var splash = Match(AllEnemiesDamagePattern, text);
            if (splash > 0)
            {
                var removed = attackers.Where(enemy => splash >= enemy.Hp).Sum(enemy => enemy.Attack);
                if (removed > 0 && removed > best.Covered)
                {
                    best = (option, removed,
                        $"drink {Describe(option)}: {splash} damage to every enemy kills the attacker, removing its {removed} damage this turn");
                }
            }
        }

        // A potion only rescues if its own number closes the whole gap. A partial heal still dies, so
        // spending it would trade the potion for nothing.
        return best.Option != null && best.Covered >= gap
            ? new Pick(best.Option, best.Reason)
            : new Pick(null, $"no potion closes the {gap} hp gap this turn");
    }

    private static string Describe(JevOption option) =>
        string.IsNullOrWhiteSpace(option.Description) ? option.Id : option.Description!;

    /// <summary>
    /// Reads the player's HP and block, the total shown incoming damage, and each living attacker's
    /// own HP and attack.
    /// </summary>
    /// <remarks>
    /// The incoming total comes from the enemies' stated attacks only. An intent this build cannot
    /// size -- Hidden, Unknown, DeathBlow -- makes the total an undercount, and an undercount here
    /// would spend a potion on a turn that did not need it, so those frames abstain.
    /// </remarks>
    private static bool TryReadDanger(
        string snapshotJson,
        out int hp,
        out int block,
        out int incoming,
        out IReadOnlyList<(int Hp, int Attack)> attackers)
    {
        hp = 0;
        block = 0;
        incoming = 0;
        attackers = Array.Empty<(int, int)>();
        if (string.IsNullOrWhiteSpace(snapshotJson))
        {
            return false;
        }

        try
        {
            using var document = JsonDocument.Parse(snapshotJson);
            var root = document.RootElement;
            if (root.ValueKind != JsonValueKind.Object)
            {
                return false;
            }

            var state = root.TryGetProperty("state", out var nested) && nested.ValueKind == JsonValueKind.Object
                ? nested
                : root;
            if (state.ValueKind != JsonValueKind.Object
                || !string.Equals(ReadString(state, "screen"), "COMBAT", StringComparison.OrdinalIgnoreCase)
                || !state.TryGetProperty("combat", out var combat) || combat.ValueKind != JsonValueKind.Object
                || !combat.TryGetProperty("player", out var player) || player.ValueKind != JsonValueKind.Object
                || !TryReadHp(player, out hp, out _)
                || !TryReadInt(player, "block", out block))
            {
                return false;
            }

            if (!combat.TryGetProperty("enemies", out var enemies) || enemies.ValueKind != JsonValueKind.Array)
            {
                return false;
            }

            var found = new List<(int Hp, int Attack)>();
            foreach (var enemy in enemies.EnumerateArray())
            {
                if (enemy.ValueKind != JsonValueKind.Object)
                {
                    return false;
                }

                var dead = enemy.TryGetProperty("is_alive", out var alive) && alive.ValueKind == JsonValueKind.False
                    || enemy.TryGetProperty("alive", out var living) && living.ValueKind == JsonValueKind.False;
                if (dead)
                {
                    continue;
                }

                if (!enemy.TryGetProperty("intents", out var intents) || intents.ValueKind != JsonValueKind.Array
                    || !TryReadHp(enemy, out var enemyHp, out _))
                {
                    return false;
                }

                var enemyTotal = 0;
                foreach (var intent in intents.EnumerateArray())
                {
                    if (intent.ValueKind != JsonValueKind.Object)
                    {
                        return false;
                    }

                    var kind = ReadString(intent, "intent_type") ?? ReadString(intent, "type");
                    if (string.Equals(kind, "Attack", StringComparison.OrdinalIgnoreCase))
                    {
                        if (!TryReadInt(intent, "total_damage", out var total))
                        {
                            if (!TryReadInt(intent, "damage", out var single)
                                || !TryReadInt(intent, "hits", out var hits) || hits <= 0)
                            {
                                return false;
                            }

                            total = single * hits;
                        }

                        enemyTotal += total;
                        continue;
                    }

                    // Any intent that could hide an attack makes the total an undercount.
                    if (kind is "Hidden" or "Unknown" or "DeathBlow" || string.IsNullOrEmpty(kind))
                    {
                        return false;
                    }
                }

                incoming += enemyTotal;
                if (enemyTotal > 0)
                {
                    found.Add((enemyHp, enemyTotal));
                }
            }

            attackers = found;
            return true;
        }
        catch (JsonException)
        {
            return false;
        }
    }

    private static bool TryReadHp(JsonElement owner, out int hp, out int maxHp)
    {
        hp = 0;
        maxHp = 0;
        if (TryReadInt(owner, "current_hp", out var current) && TryReadInt(owner, "max_hp", out maxHp))
        {
            hp = current;
            return true;
        }

        if (!owner.TryGetProperty("hp", out var element) || element.ValueKind != JsonValueKind.String)
        {
            return false;
        }

        var parts = (element.GetString() ?? string.Empty).Split('/');
        return parts.Length == 2 && int.TryParse(parts[0], out hp) && int.TryParse(parts[1], out maxHp);
    }

    private static int Match(Regex pattern, string text)
    {
        var match = pattern.Match(text);
        return match.Success && int.TryParse(match.Groups["n"].Value, out var value) ? value : 0;
    }

    private static string? ReadString(JsonElement owner, string name) =>
        owner.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;

    private static bool TryReadInt(JsonElement owner, string name, out int value)
    {
        value = 0;
        return owner.TryGetProperty(name, out var element)
            && element.ValueKind == JsonValueKind.Number
            && element.TryGetInt32(out value);
    }
}

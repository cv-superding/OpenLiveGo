using System.Globalization;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace STS2AIAgent.Agent;

/// <summary>Appends supported arithmetic estimates to combat option descriptions.</summary>
/// <remarks>
/// Estimates assume the turn ends immediately after the option, not that playing a card ends it.
/// They cover shown enemy attacks only, not unmodeled powers, triggers or later card plays.
/// Unknown intent damage and unsupported effect lines leave descriptions unchanged.
/// </remarks>
internal static class CombatOutcomes
{
    // Match the entire effect, not a damage number embedded in a conditional or multi-hit sentence.
    private static readonly Regex DamagePattern = new(
        @"\A(?:(?:Deal\s+)?(?<value>\d+)\s*(?:dmg|damage)|造成\s*(?<value>\d+)\s*点伤害)[.。]?\z",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex BlockPattern = new(
        @"\A(?:(?:Gain\s+)?(?<value>\d+)\s*block|(?:获得\s*)?(?<value>\d+)\s*(?:点格挡|格挡))[.。]?\z",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex HpPattern = new(
        @"^\s*(?<value>\d+)",
        RegexOptions.CultureInvariant);

    /// <summary>The cost prefix ("[1费]" / "[2 Energy]") is not part of what the card does.</summary>
    private static readonly Regex CostBracket = new(
        @"\[[^\]]*\]",
        RegexOptions.CultureInvariant);

    /// <summary>No annotation is added when the frame cannot support the arithmetic.</summary>
    private const int MaxDescriptionGrowth = 220;

    /// <summary>One living enemy's HP, block and known shown attack damage.</summary>
    private readonly record struct Enemy(int Hp, int Block, int Damage);

    internal static List<JevOption> Annotate(JsonElement state, List<JevOption> options)
    {
        return Verdicts(state, options).Options;
    }

    /// <summary>
    /// Annotates the options and reports each one's own stated survival verdict.
    /// </summary>
    /// <remarks>
    /// The verdict is computed from the same arithmetic that writes the annotation, so the gate
    /// and the description a reader sees can never disagree. Options whose outcome is unsupported
    /// keep an <see cref="SurvivalVerdict.Unknown"/> verdict and an unchanged description.
    /// </remarks>
    internal static (List<JevOption> Options, Dictionary<string, SurvivalOutcome> Verdicts) Verdicts(
        JsonElement state,
        List<JevOption> options)
    {
        var verdicts = new Dictionary<string, SurvivalOutcome>(StringComparer.Ordinal);
        if (options.Count == 0
            || state.ValueKind != JsonValueKind.Object
            || !TryGetProperty(state, "combat", out var combat)
            || combat.ValueKind != JsonValueKind.Object
            || !TryGetProperty(combat, "player", out var player))
        {
            return (options, verdicts);
        }

        // The live frame names this `current_hp` and sends it as a number; the string `hp` field is
        // the older shape. Reading only `hp` made every annotation here a no-op against a real frame,
        // which is why the arithmetic the gate depends on never ran on the live build.
        var hp = ReadInt(player, "current_hp") ?? ReadInt(player, "hp")
            ?? ReadLeadingInt(TryGetProperty(player, "hp", out var hpElement) ? ReadString(hpElement) : null);
        if (hp is null)
        {
            return (options, verdicts);
        }

        var block = ReadInt(player, "block");
        if (block is null or < 0 || !TryReadIncomingDamage(combat, out var incoming, out var enemyDamages))
        {
            return (options, verdicts);
        }

        // The frame states outright whether ending the turn is fatal. That is a fact the enemy
        // intents do not always carry -- a Sandpit countdown, a poison stack or an end-of-turn
        // self-damage kills without any enemy swinging -- so a verdict built only from `incoming`
        // calls a lethal turn survivable. Measured as `combat-sandpit-counter-one`: the frame said
        // end_turn_will_kill_player, the planner ended the turn, and the run died.
        var endTurnFatal = ReadBoolFlag(combat, "end_turn_will_kill_player");

        var enemies = ReadEnemyHp(combat, enemyDamages);
        var annotated = new List<JevOption>(options.Count);
        foreach (var option in options)
        {
            var outcome = OutcomeFor(option, hp.Value, block.Value, incoming, enemies, endTurnFatal);
            if (outcome is { } stated)
            {
                verdicts[option.Id] = stated.Outcome;
                if (stated.Text is { } text && text.Length <= MaxDescriptionGrowth)
                {
                    annotated.Add(option with { Description = $"{option.Description} -> {text}" });
                    continue;
                }
            }

            annotated.Add(option);
        }

        return (annotated, verdicts);
    }

    private static (string Text, SurvivalOutcome Outcome)? OutcomeFor(
        JevOption option,
        int hp,
        int block,
        int incoming,
        Dictionary<int, Enemy> enemies,
        bool endTurnFatal)
    {
        if (string.Equals(option.Action, "play_card", StringComparison.OrdinalIgnoreCase))
        {
            var damage = MatchInt(DamagePattern, option.Description);
            var gained = MatchInt(BlockPattern, option.Description);
            if (damage is > 0 && option.TargetIndex is not null)
            {
                return AttackOutcome(damage.Value, option.TargetIndex.Value, hp, block, incoming, enemies);
            }

            if (gained is > 0)
            {
                return BlockOutcome(gained.Value, hp, block, incoming);
            }

            return null;
        }

        if (string.Equals(option.Action, "use_potion", StringComparison.OrdinalIgnoreCase))
        {
            var damage = MatchInt(DamagePattern, option.Description);
            var gained = MatchInt(BlockPattern, option.Description);
            if (damage is > 0 && option.TargetIndex is not null)
            {
                return AttackOutcome(damage.Value, option.TargetIndex.Value, hp, block, incoming, enemies);
            }

            if (gained is > 0)
            {
                return BlockOutcome(gained.Value, hp, block, incoming);
            }

            return null;
        }

        if (string.Equals(option.Id, "end_turn", StringComparison.Ordinal))
        {
            return EndTurnOutcome(hp, block, incoming, endTurnFatal);
        }

        return null;
    }

    private static (string Text, SurvivalOutcome Outcome)? AttackOutcome(
        int damage,
        int target,
        int hp,
        int block,
        int incoming,
        Dictionary<int, Enemy> enemies)
    {
        if (!enemies.TryGetValue(target, out var enemy))
        {
            return null;
        }

        var throughBlock = Math.Max(0, damage - enemy.Block);
        var after = Math.Max(0, enemy.Hp - throughBlock);
        var result = after == 0
            ? $"enemy {target} at {enemy.Hp} hp dies"
            : $"enemy {target} {enemy.Hp} -> {after} hp";
        var stopped = after == 0 ? enemy.Damage : 0;
        if (stopped > 0)
        {
            result += ", its attack does not land";
        }

        var taken = Math.Max(0, incoming - stopped - block);
        // A kill stops that enemy's own attack, which is progress the player keeps.
        var progress = BoardProgress.Damage | (after == 0 ? BoardProgress.Kill : BoardProgress.None);
        return (result + "; " + DescribeIncoming(hp, taken), SurvivalOutcome.Of(hp, taken, progress));
    }

    private static (string Text, SurvivalOutcome Outcome)? BlockOutcome(int gained, int hp, int block, int incoming)
    {
        var total = (long)block + gained;
        var taken = Math.Max(0, incoming - total);
        return (DescribeIncoming(hp, taken) + $" (block {block} + {gained} = {total} vs {incoming} incoming)",
            SurvivalOutcome.Of(hp, taken, BoardProgress.Block));
    }

    /// <summary>
    /// What ending the turn costs, and whether it kills.
    /// </summary>
    /// <remarks>
    /// When the frame states the turn is fatal, the verdict is Dies whatever the shown attacks add up
    /// to. The number in the description stays the shown-attack total, because that is what the frame
    /// states as damage; the extra cause is named so a reader can see why the verdict is Dies.
    /// </remarks>
    private static (string Text, SurvivalOutcome Outcome)? EndTurnOutcome(
        int hp,
        int block,
        int incoming,
        bool fatal)
    {
        var taken = Math.Max(0, incoming - block);
        if (fatal)
        {
            return (
                $"if end now: fatal -- the frame says ending the turn kills ({taken} from shown attacks, hp {hp})",
                new SurvivalOutcome(SurvivalVerdict.Dies, 0, (int)Math.Min(int.MaxValue, taken)));
        }

        return (DescribeIncoming(hp, taken), SurvivalOutcome.Of(hp, taken));
    }

    /// <summary>Reads a boolean flag that may be absent, in which case it is false.</summary>
    private static bool ReadBoolFlag(JsonElement owner, string name) =>
        TryGetProperty(owner, name, out var value) && value.ValueKind == JsonValueKind.True;

    private static string DescribeIncoming(int hp, long taken)
    {
        return $"if end now: {taken} damage from shown attacks, hp {hp} -> {hp - taken}";
    }

    private static bool TryReadIncomingDamage(
        JsonElement combat,
        out int incoming,
        out Dictionary<int, int> enemyDamages)
    {
        incoming = 0;
        enemyDamages = new Dictionary<int, int>();
        if (!TryGetProperty(combat, "enemies", out var enemies) || enemies.ValueKind != JsonValueKind.Array)
        {
            return false;
        }

        var fallbackIndex = 0;
        foreach (var enemy in enemies.EnumerateArray())
        {
            if (enemy.ValueKind != JsonValueKind.Object)
            {
                return false;
            }

            var index = ReadInt(enemy, "i") ?? ReadInt(enemy, "index") ?? fallbackIndex;
            fallbackIndex = index + 1;
            if (IsDead(enemy))
            {
                continue;
            }

            var damage = ReadEnemyDamage(enemy);
            if (damage is null || (long)incoming + damage.Value > int.MaxValue
                || !enemyDamages.TryAdd(index, damage.Value))
            {
                return false;
            }

            incoming += damage.Value;
        }

        return true;
    }

    private static Dictionary<int, Enemy> ReadEnemyHp(JsonElement combat, Dictionary<int, int> enemyDamages)
    {
        var map = new Dictionary<int, Enemy>();
        if (!TryGetProperty(combat, "enemies", out var enemies) || enemies.ValueKind != JsonValueKind.Array)
        {
            return map;
        }

        var fallbackIndex = 0;
        foreach (var enemy in enemies.EnumerateArray())
        {
            if (enemy.ValueKind != JsonValueKind.Object)
            {
                continue;
            }

            var index = ReadInt(enemy, "i") ?? ReadInt(enemy, "index") ?? fallbackIndex;
            fallbackIndex = index + 1;
            var hp = ReadInt(enemy, "current_hp") ?? ReadInt(enemy, "hp")
                ?? ReadLeadingInt(TryGetProperty(enemy, "hp", out var hpElement) ? ReadString(hpElement) : null);
            var block = ReadInt(enemy, "block");
            if (hp is > 0 && block is >= 0 && enemyDamages.TryGetValue(index, out var damage))
            {
                map[index] = new Enemy(hp.Value, block.Value, damage);
            }
        }

        return map;
    }

    /// <summary>
    /// Whether the frame says this enemy is dead, in either field spelling.
    /// </summary>
    /// <remarks>
    /// The live frame uses <c>is_alive</c>; <c>alive</c> is the older shape. An absent flag is not
    /// read as dead: only an explicit false excludes an enemy from the incoming total.
    /// </remarks>
    private static bool IsDead(JsonElement enemy)
    {
        if (TryGetProperty(enemy, "is_alive", out var isAlive) && isAlive.ValueKind == JsonValueKind.False)
        {
            return true;
        }

        return TryGetProperty(enemy, "alive", out var alive) && alive.ValueKind == JsonValueKind.False;
    }

    /// <summary>Null means unknown, never an inferred zero or a single hit.</summary>
    private static int? ReadEnemyDamage(JsonElement enemy)
    {
        if (!TryGetProperty(enemy, "intents", out var intents) || intents.ValueKind != JsonValueKind.Array
            || intents.GetArrayLength() == 0)
        {
            return null;
        }

        long total = 0;
        foreach (var intent in intents.EnumerateArray())
        {
            if (intent.ValueKind != JsonValueKind.Object
                || !TryGetProperty(intent, "intent_type", out var typeElement)
                || ReadString(typeElement) is not { } type)
            {
                return null;
            }

            if (!string.Equals(type, "Attack", StringComparison.OrdinalIgnoreCase))
            {
                // Explicitly shown non-attack intents can have null damage. Unrecognized/hidden
                // intents cannot establish zero incoming damage.
                if (type.ToUpperInvariant() is not ("BUFF" or "DEBUFF" or "DEBUFFSTRONG" or "DEFEND"
                    or "ESCAPE" or "HEAL" or "SLEEP" or "STUN" or "STATUS" or "SUMMON")
                    || ReadInt(intent, "damage") is > 0 || ReadInt(intent, "total_damage") is > 0)
                {
                    return null;
                }

                continue;
            }

            var damage = ReadInt(intent, "total_damage");
            if (damage is null)
            {
                var single = ReadInt(intent, "damage");
                var hits = ReadInt(intent, "hits");
                if (single is null or < 0 || hits is null or <= 0 || (long)single.Value * hits.Value > int.MaxValue)
                {
                    return null;
                }

                damage = single.Value * hits.Value;
            }

            if (damage < 0 || total + damage.Value > int.MaxValue)
            {
                return null;
            }

            total += damage.Value;
        }

        return (int)total;
    }

    private static int? ReadLeadingInt(string? text)
    {
        if (string.IsNullOrWhiteSpace(text))
        {
            return null;
        }

        var match = HpPattern.Match(text);
        return match.Success && int.TryParse(match.Groups["value"].Value, NumberStyles.Integer,
            CultureInfo.InvariantCulture, out var value)
            ? value
            : null;
    }

    private static int? MatchInt(Regex pattern, string? text)
    {
        if (string.IsNullOrWhiteSpace(text))
        {
            return null;
        }

        // The display line ends before the enumerator's target label. Only the complete rules
        // following its cost prefix are supported; extra prose/numbers are not simulated.
        var targetAt = text.IndexOf(" → ", StringComparison.Ordinal);
        var line = targetAt >= 0 ? text[..targetAt] : text;
        var cost = CostBracket.Match(line);
        if (!cost.Success)
        {
            return null;
        }

        var effect = line[(cost.Index + cost.Length)..].Trim().TrimStart(':', '：').Trim();
        var match = pattern.Match(effect);
        return match.Success && int.TryParse(match.Groups["value"].Value, NumberStyles.Integer,
            CultureInfo.InvariantCulture, out var value)
            ? value
            : null;
    }

    private static int? ReadInt(JsonElement parent, string name)
    {
        if (!TryGetProperty(parent, name, out var value))
        {
            return null;
        }

        return value.ValueKind switch
        {
            JsonValueKind.Number when value.TryGetInt32(out var number) => number,
            JsonValueKind.String when int.TryParse(value.GetString(), NumberStyles.Integer,
                CultureInfo.InvariantCulture, out var parsed) => parsed,
            _ => null
        };
    }

    private static string? ReadString(JsonElement value)
    {
        return value.ValueKind == JsonValueKind.String ? value.GetString() : null;
    }

    private static bool TryGetProperty(JsonElement parent, string name, out JsonElement value)
    {
        if (parent.ValueKind == JsonValueKind.Object && parent.TryGetProperty(name, out value))
        {
            return true;
        }

        value = default;
        return false;
    }
}

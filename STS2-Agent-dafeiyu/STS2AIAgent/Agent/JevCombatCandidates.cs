using System.Globalization;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace STS2AIAgent.Agent;

/// <summary>
/// A useful-basic-card witness, not a simulator or a survival policy. Only end_turn can be
/// suppressed; every real play remains available. Any unproven mechanic leaves the list alone.
/// </summary>
internal static class JevCombatCandidates
{
    private static readonly Regex Line = new(@"\A[^\[\]\r\n]+\[(?<cost>[0-9]+)(?:费)?\][ \t]*[:：]?[ \t]*(?<effect>[^\r\n]+)\z", RegexOptions.CultureInvariant);
    private static readonly Regex Damage = new(@"\A(?:Deal (?<n>[0-9]+) damage|(?<n>[0-9]+) dmg|造成[ \t]*(?<n>[0-9]+)[ \t]*点伤害)[.。]?\z", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    private static readonly Regex Block = new(@"\A(?:Gain (?<n>[0-9]+) Block|(?<n>[0-9]+) block|获得[ \t]*(?<n>[0-9]+)[ \t]*点格挡)[.。]?\z", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    private static readonly Regex Hp = new(@"\A(?<hp>[0-9]+)/(?<max>[0-9]+)\z", RegexOptions.CultureInvariant);

    internal static List<JevOption> Filter(JsonElement state, List<JevOption> options)
    {
        if (!options.Any(option => option.Action == "end_turn") || Text(state, "screen") != "COMBAT"
            || !Get(state, "combat", out var combat) || !Get(combat, "player", out var player)
            || !Health(player, out var hp) || hp <= 0 || !Number(player, "block", out var block)
            || !Number(player, "energy", out var energy) || !Empty(player, "powers")
            || !AbsentOrEmpty(player, "orbs") || !AbsentOrEmpty(player, "pets")
            || !RelicsKnown(state) || !Array(combat, "hand", out var hand)
            || !Array(combat, "enemies", out var enemies))
            return options;

        // Multiplayer targeting and allies' reactive effects are outside this small proof.
        if (Get(combat, "players", out var players)
            && (players.ValueKind != JsonValueKind.Array || players.GetArrayLength() > 1))
            return options;

        var cards = new Dictionary<int, JsonElement>();
        foreach (var card in hand.EnumerateArray())
        {
            var id = Text(card, "card_id");
            if (id is not ("STRIKE_IRONCLAD" or "DEFEND_IRONCLAD" or "BASH")
                || !Number(card, "i", out var index) || !cards.TryAdd(index, card)
                || !Empty(card, "mods") || !KeywordsKnown(card, id)
                || !Array(card, "targets", out var targets)
                || targets.EnumerateArray().Any(target => !Nonnegative(target, out _)))
                return options; // Includes Pain, Normality and unidentified passive hand effects.
        }

        var living = new Dictionary<int, JsonElement>();
        var indices = new HashSet<int>();
        long incoming = 0;
        foreach (var enemy in enemies.EnumerateArray())
        {
            if (!Number(enemy, "i", out var index) || !indices.Add(index)
                || !Health(enemy, out var enemyHp) || !Number(enemy, "block", out _)
                || !Empty(enemy, "powers") || !Get(enemy, "alive", out var alive)
                || alive.ValueKind is not (JsonValueKind.True or JsonValueKind.False))
                return options;
            if (alive.ValueKind == JsonValueKind.False) continue;
            if (enemyHp <= 0 || !Incoming(enemy, out var damage) || incoming + damage > int.MaxValue)
                return options;
            incoming += damage;
            living.Add(index, enemy);
        }
        if (living.Count == 0) return options;

        foreach (var option in options)
        {
            if (option.Action != "play_card" || option.CardIndex is not { } index
                || !cards.TryGetValue(index, out var card) || !Get(card, "playable", out var playable)
                || playable.ValueKind != JsonValueKind.True || !Number(card, "energy_cost", out var cost)
                || cost > energy || !Number(card, "star_cost", out var stars) || stars != 0)
                continue;
            var id = Text(card, "card_id");
            if (id == "STRIKE_IRONCLAD" && Effect(card, Damage, cost, out var damage)
                && option.TargetIndex is { } target && living.TryGetValue(target, out var enemy)
                && (!Get(enemy, "hittable", out var hittable) || hittable.ValueKind == JsonValueKind.True)
                // TryGetInt32, not GetInt32: a targets array that carries a null (the game does emit
                // one for a card with no live target) throws "requires an element of type 'Number'",
                // and that exception escaped the whole turn -- three of them stopped auto-play on the
                // 2026-12-04 run with stop_kind=failed while the board was perfectly playable.
                && card.GetProperty("targets").EnumerateArray().Any(item =>
                    item.ValueKind == JsonValueKind.Number && item.TryGetInt32(out var index) && index == target)
                && Number(enemy, "block", out var enemyBlock) && damage > enemyBlock)
                return options.Where(item => item.Action != "end_turn").ToList();
            if (id == "DEFEND_IRONCLAD" && Effect(card, Block, cost, out _)
                && option.TargetIndex == null && card.GetProperty("targets").GetArrayLength() == 0
                && incoming > block)
                return options.Where(item => item.Action != "end_turn").ToList();
        }
        return options;
    }

    private static bool RelicsKnown(JsonElement state)
    {
        if (!Get(state, "run", out var run) || !Array(run, "relic_ids", out var ids)) return false;
        if (Get(run, "relics", out var names)
            && (names.ValueKind != JsonValueKind.Array || names.GetArrayLength() != ids.GetArrayLength()))
            return false;
        // Burning Blood only heals after combat. Display names alone establish no identity.
        return ids.EnumerateArray().All(id => id.ValueKind == JsonValueKind.String && id.GetString() == "BURNING_BLOOD");
    }

    private static bool KeywordsKnown(JsonElement card, string id)
    {
        if (!Array(card, "keywords", out var keywords)) return false;
        return keywords.EnumerateArray().All(keyword => keyword.ValueKind == JsonValueKind.String
            && (id == "DEFEND_IRONCLAD" && keyword.GetString() is "Block" or "格挡"
                || id == "BASH" && keyword.GetString() is "Vulnerable" or "易伤"));
    }

    private static bool Effect(JsonElement card, Regex pattern, int cost, out int amount)
    {
        amount = 0;
        var line = Line.Match(Text(card, "line") ?? "");
        if (!line.Success || !Integer(line.Groups["cost"].Value, out var shownCost) || shownCost != cost)
            return false;
        var effect = pattern.Match(line.Groups["effect"].Value);
        return effect.Success && Integer(effect.Groups["n"].Value, out amount) && amount > 0;
    }

    private static bool Incoming(JsonElement enemy, out int damage)
    {
        damage = 0;
        if (!Array(enemy, "intents", out var intents) || intents.GetArrayLength() == 0) return false;
        long sum = 0;
        foreach (var intent in intents.EnumerateArray())
        {
            var type = Text(intent, "intent_type");
            if (type != "Attack")
            {
                // Sleep/hidden/unknown intents may react to a hit; no inferred zero for them.
                if (type is not ("Buff" or "Debuff" or "DebuffStrong" or "Defend" or "Escape" or "Heal" or "Status" or "Summon")
                    || !ZeroOrAbsent(intent, "damage") || !ZeroOrAbsent(intent, "total_damage"))
                    return false;
                continue;
            }
            var hasSingle = Number(intent, "damage", out var single);
            var hasHits = Number(intent, "hits", out var hits);
            var hasTotal = Number(intent, "total_damage", out var total);
            if ((!hasSingle && !NullOrAbsent(intent, "damage"))
                || (!hasHits && !NullOrAbsent(intent, "hits"))
                || (!hasTotal && !NullOrAbsent(intent, "total_damage")) || hasHits && hits == 0)
                return false;
            if (hasSingle && hasHits)
            {
                var product = (long)single * hits;
                if (product > int.MaxValue || hasTotal && product != total) return false;
                total = (int)product;
            }
            else if (!hasTotal) return false;
            sum += total;
            if (sum > int.MaxValue) return false;
        }
        damage = (int)sum;
        return true;
    }

    private static bool Health(JsonElement owner, out int hp)
    {
        hp = 0;
        var match = Hp.Match(Text(owner, "hp") ?? "");
        return match.Success && Integer(match.Groups["hp"].Value, out hp)
            && Integer(match.Groups["max"].Value, out var max) && max > 0 && hp <= max;
    }

    private static bool Integer(string text, out int number) => int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out number);

    private static bool Nonnegative(JsonElement value, out int number)
    {
        number = 0;
        return value.ValueKind == JsonValueKind.Number && value.TryGetInt32(out number) && number >= 0;
    }

    private static bool Number(JsonElement owner, string name, out int number)
    {
        number = 0;
        return Get(owner, name, out var value) && Nonnegative(value, out number);
    }

    private static bool Get(JsonElement owner, string name, out JsonElement value)
    {
        value = default;
        return owner.ValueKind == JsonValueKind.Object && owner.TryGetProperty(name, out value);
    }

    private static string? Text(JsonElement owner, string name) => Get(owner, name, out var value)
        && value.ValueKind == JsonValueKind.String ? value.GetString() : null;

    private static bool Array(JsonElement owner, string name, out JsonElement value) => Get(owner, name, out value)
        && value.ValueKind == JsonValueKind.Array;

    private static bool Empty(JsonElement owner, string name) => Array(owner, name, out var value) && value.GetArrayLength() == 0;
    private static bool AbsentOrEmpty(JsonElement owner, string name) => !Get(owner, name, out _) || Empty(owner, name);
    private static bool NullOrAbsent(JsonElement owner, string name) => !Get(owner, name, out var value) || value.ValueKind == JsonValueKind.Null;
    private static bool ZeroOrAbsent(JsonElement owner, string name) => NullOrAbsent(owner, name) || Number(owner, name, out var value) && value == 0;
}

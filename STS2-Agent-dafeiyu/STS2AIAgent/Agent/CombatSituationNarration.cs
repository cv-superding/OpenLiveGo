using System.Globalization;
using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>
/// A short line about the board itself, for fights an external solver is playing.
/// </summary>
/// <remarks>
/// Every other narration in this build is attached to an action this loop executes: the card, its
/// target, and the reason that chose it. A delegated combat has none of those -- the solver plays,
/// and this loop only polls -- so the whole narration path went silent for exactly the fights worth
/// talking about.
///
/// CombatSolver exposes no "here is the route I am about to take" API, so a play-by-play of its
/// choices is not available. What is available is the board, read from the same frame this loop
/// already holds: the incoming damage, the player's health, what is in hand. That is enough for the
/// one thing a viewer actually wants at the top of a turn -- "this is the situation, this is the
/// plan" -- and it is honest: it never claims a specific card the solver may not play.
///
/// One line per turn, keyed by run+floor+turn, so a turn that takes several solver steps does not
/// repeat itself. Pure: compact state in, text out, so the offline suite pins the wording.
/// </remarks>
internal static class CombatSituationNarration
{
    /// <summary>
    /// The line to say at the top of this turn, or null when the frame does not support one.
    /// </summary>
    /// <param name="state">The compact combat frame.</param>
    /// <returns>A first-person sentence, or null.</returns>
    public static string? For(JsonElement state)
    {
        if (state.ValueKind != JsonValueKind.Object) return null;
        if (!string.Equals(Text(state, "screen"), "COMBAT", StringComparison.OrdinalIgnoreCase)) return null;
        if (state.TryGetProperty("combat", out var combat) is false || combat.ValueKind != JsonValueKind.Object)
        {
            return null;
        }

        var turn = Int(state, "turn");
        if (turn is null or <= 0) return null;

        var hp = PlayerHp(state, combat, out var maxHp);
        var incoming = Incoming(combat);
        var enemies = Enemies(combat);
        if (hp is null || maxHp is null || maxHp <= 0) return null;
        if (enemies.Count == 0) return null;

        var fraction = (double)hp.Value / maxHp.Value;
        var who = enemies.Count == 1
            ? enemies[0]
            : $"{enemies.Count} 个敌人（{string.Join("、", enemies.Take(2))}）";

        // The order of these branches is the order of urgency: about to die, then badly hurt, then
        // trading, then comfortable. Each states what the player is looking at, not what the solver
        // will do, because the solver's route is not readable from here.
        if (incoming > 0 && incoming >= hp.Value)
        {
            return $"第 {turn} 回合，{who}这回合能打 {incoming} 点，我只有 {hp.Value} 血。"
                + "这一下必须挡住，挡不住就得换别的办法。";
        }

        if (fraction < 0.35)
        {
            return incoming > 0
                ? $"第 {turn} 回合，血只剩 {hp.Value}/{maxHp}，对面还要打 {incoming}。先保住命，再找机会。"
                : $"第 {turn} 回合，血只剩 {hp.Value}/{maxHp}，对面这回合不动。抓紧这个空档。";
        }

        if (fraction < 0.6 && incoming > 0)
        {
            return $"第 {turn} 回合，{hp.Value}/{maxHp}，对面打 {incoming}。能挡就挡，挡完再还手。";
        }

        if (incoming == 0)
        {
            return $"第 {turn} 回合，对面这回合不攻击。趁这个机会把输出打出去。";
        }

        return $"第 {turn} 回合，{hp.Value}/{maxHp}，对面 {incoming} 点伤害过来。{who}还活着，先把这波接下来。";
    }

    /// <summary>A stable key for "this turn's line", so one turn says it once.</summary>
    public static string? Key(JsonElement state)
    {
        if (state.ValueKind != JsonValueKind.Object) return null;
        var run = Text(state, "run_id");
        var floor = Text(state, "floor") ?? Int(state, "floor")?.ToString(CultureInfo.InvariantCulture);
        var turn = Int(state, "turn");
        if (turn is null) return null;
        return string.Join('|', "situation", run ?? "?", floor ?? "?", turn.Value);
    }

    private static int? PlayerHp(JsonElement state, JsonElement combat, out int? maxHp)
    {
        maxHp = Int(combat, "player_max_hp") ?? Int(state, "player_max_hp");
        if (state.TryGetProperty("run", out var run) && run.ValueKind == JsonValueKind.Object)
        {
            maxHp ??= Int(run, "max_hp");
            if (Int(run, "current_hp") is { } runHp) return runHp;
        }

        return Int(combat, "player_hp") ?? Int(combat, "current_hp");
    }

    /// <summary>Total damage the enemies intend this turn, unblocked and blocked alike.</summary>
    private static int Incoming(JsonElement combat)
    {
        var total = 0;
        if (!combat.TryGetProperty("enemies", out var enemies) || enemies.ValueKind != JsonValueKind.Array)
        {
            return 0;
        }

        foreach (var enemy in enemies.EnumerateArray())
        {
            if (enemy.ValueKind != JsonValueKind.Object) continue;
            if (Bool(enemy, "is_alive") == false || Bool(enemy, "alive") == false) continue;
            if (enemy.TryGetProperty("intents", out var intents) && intents.ValueKind == JsonValueKind.Array)
            {
                foreach (var intent in intents.EnumerateArray())
                {
                    if (intent.ValueKind != JsonValueKind.Object) continue;
                    var damage = Int(intent, "damage") ?? Int(intent, "total_damage") ?? 0;
                    var hits = Int(intent, "hits") ?? Int(intent, "hit_count") ?? 1;
                    total += damage * Math.Max(1, hits);
                }
            }
            else if (Int(enemy, "intent_damage") is { } flat)
            {
                total += flat;
            }
        }

        return total;
    }

    private static List<string> Enemies(JsonElement combat)
    {
        var names = new List<string>();
        if (!combat.TryGetProperty("enemies", out var enemies) || enemies.ValueKind != JsonValueKind.Array)
        {
            return names;
        }

        foreach (var enemy in enemies.EnumerateArray())
        {
            if (enemy.ValueKind != JsonValueKind.Object) continue;
            if (Bool(enemy, "is_alive") == false || Bool(enemy, "alive") == false) continue;
            var name = Text(enemy, "name");
            if (!string.IsNullOrWhiteSpace(name)) names.Add(name);
        }

        return names;
    }

    private static string? Text(JsonElement owner, string name) =>
        owner.ValueKind == JsonValueKind.Object && owner.TryGetProperty(name, out var value)
            && value.ValueKind == JsonValueKind.String ? value.GetString() : null;

    private static int? Int(JsonElement owner, string name)
    {
        if (owner.ValueKind != JsonValueKind.Object || !owner.TryGetProperty(name, out var value)) return null;
        return value.ValueKind switch
        {
            JsonValueKind.Number when value.TryGetInt32(out var number) => number,
            JsonValueKind.String when int.TryParse(value.GetString(), out var parsed) => parsed,
            _ => null
        };
    }

    private static bool? Bool(JsonElement owner, string name) =>
        owner.ValueKind == JsonValueKind.Object && owner.TryGetProperty(name, out var value)
            ? value.ValueKind switch
            {
                JsonValueKind.True => true,
                JsonValueKind.False => false,
                _ => null
            }
            : null;
}

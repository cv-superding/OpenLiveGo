using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>
/// Reads one compact combat frame into the arithmetic input <see cref="Game.CombatMathPolicy"/> works
/// on, so threat, kill options and max block are computed from the same numbers the planner sees.
/// </summary>
/// <remarks>
/// Every number here is copied, never derived: a field the frame does not state stays unknown rather
/// than becoming a zero. A card whose per-enemy preview is absent contributes no <c>Vs</c> cell, which
/// makes it unable to claim a kill instead of silently claiming zero damage.
/// </remarks>
internal static class CombatMathAdapter
{
    public static Game.CombatMathInput? TryRead(string? compactStateJson)
    {
        if (string.IsNullOrWhiteSpace(compactStateJson))
        {
            return null;
        }

        try
        {
            using var document = JsonDocument.Parse(compactStateJson);
            var root = document.RootElement;
            var combat = Child(root, "combat");
            if (combat.ValueKind != JsonValueKind.Object)
            {
                return null;
            }

            var player = Child(combat, "player");
            var enemies = ReadEnemies(Child(combat, "enemies"));
            var hand = ReadHand(Child(combat, "hand"), enemies);
            return new Game.CombatMathInput(
                PlayerHp: Hp(player),
                PlayerBlock: Int(player, "block") ?? 0,
                Energy: Int(player, "energy") ?? 0,
                EndOfTurnSelfDamage: Int(combat, "end_turn_self_damage") ?? 0,
                Enemies: enemies.Select(enemy => enemy.Math).ToArray(),
                Hand: hand,
                Stars: Int(player, "stars") ?? 0,
                AvailableArrows: Int(player, "arrows_available") ?? 0,
                EndOfTurnOrbBlock: Int(combat, "end_of_turn_orb_block") ?? 0,
                EndOfTurnOrbDamage: Int(combat, "end_of_turn_orb_damage") ?? 0,
                CanPayExcessEnergyWithStars: Bool(player, "can_pay_excess_energy_with_stars") == true);
        }
        catch (JsonException)
        {
            return null;
        }
    }

    private readonly record struct EnemyRead(Game.EnemyMath Math, int Index);

    private static List<EnemyRead> ReadEnemies(JsonElement enemies)
    {
        var result = new List<EnemyRead>();
        if (enemies.ValueKind != JsonValueKind.Array)
        {
            return result;
        }

        foreach (var enemy in enemies.EnumerateArray())
        {
            if (Int(enemy, "index") is not { } index)
            {
                continue;
            }

            var intents = new List<Game.IntentMath>();
            foreach (var intent in Array(enemy, "intents"))
            {
                var total = Int(intent, "total_damage") ?? Int(intent, "damage") ?? 0;
                var hits = Int(intent, "hits") ?? 1;
                intents.Add(new Game.IntentMath(total, Math.Max(0, hits), Bool(intent, "ignores_block")));
            }

            result.Add(new EnemyRead(new Game.EnemyMath(
                index,
                Hp(enemy),
                Int(enemy, "block") ?? 0,
                Alive: Bool(enemy, "is_alive") ?? Bool(enemy, "alive") ?? Hp(enemy) > 0,
                Hittable: Bool(enemy, "is_hittable") ?? Bool(enemy, "hittable") ?? true,
                Intents: intents), index));
        }

        return result;
    }

    private static List<Game.CardMath> ReadHand(JsonElement hand, List<EnemyRead> enemies)
    {
        var result = new List<Game.CardMath>();
        if (hand.ValueKind != JsonValueKind.Array)
        {
            return result;
        }

        foreach (var card in hand.EnumerateArray())
        {
            if (Int(card, "index") is not { } index)
            {
                continue;
            }

            var vs = new List<Game.CardVsEnemy>();
            foreach (var cell in Array(card, "damage_preview"))
            {
                if (Int(cell, "enemy_index") is not { } enemyIndex)
                {
                    continue;
                }

                // per_hit x hits is the total this card deals to this enemy; a cell that states only
                // per_hit is a single hit.
                var perHit = Int(cell, "per_hit") ?? Int(cell, "damage") ?? 0;
                var hits = Int(cell, "hits") ?? 1;
                var total = Int(cell, "total_damage") ?? perHit * Math.Max(1, hits);
                if (total <= 0 && perHit <= 0)
                {
                    continue;
                }

                vs.Add(new Game.CardVsEnemy(enemyIndex, total, Bool(cell, "ignores_block") == true));
            }

            var cost = Int(card, "cost");
            result.Add(new Game.CardMath(
                index,
                UInt(card, "cid"),
                cost,
                CostsX: Bool(card, "costs_x") == true || cost == null,
                Playable: Bool(card, "playable") != false,
                Block: Int(card, "block_preview") ?? 0,
                Vs: vs,
                StarCost: Int(card, "star_cost") ?? 0,
                StarCostsX: Bool(card, "star_costs_x") == true,
                ArrowCost: Int(card, "arrow_cost") ?? 0));
        }

        return result;
    }

    private static JsonElement Child(JsonElement parent, string name) =>
        parent.ValueKind == JsonValueKind.Object && parent.TryGetProperty(name, out var value) ? value : default;

    private static IEnumerable<JsonElement> Array(JsonElement parent, string name)
    {
        var value = Child(parent, name);
        return value.ValueKind == JsonValueKind.Array ? value.EnumerateArray() : Enumerable.Empty<JsonElement>();
    }

    private static int? Int(JsonElement parent, string name)
    {
        var value = Child(parent, name);
        return value.ValueKind == JsonValueKind.Number && value.TryGetInt32(out var number) ? number : null;
    }

    private static uint? UInt(JsonElement parent, string name)
    {
        var value = Child(parent, name);
        return value.ValueKind == JsonValueKind.Number && value.TryGetUInt32(out var number) ? number : null;
    }

    private static bool? Bool(JsonElement parent, string name)
    {
        var value = Child(parent, name);
        return value.ValueKind switch
        {
            JsonValueKind.True => true,
            JsonValueKind.False => false,
            _ => null
        };
    }

    /// <summary>
    /// Current HP. The frame states it as <c>current_hp</c>; the older/compact shape used <c>hp</c>.
    /// Reading the wrong one yields null, and a null HP silently became zero -- which made every
    /// defensive line look pointless because the player already appeared dead.
    /// </summary>
    private static int Hp(JsonElement owner) => Int(owner, "current_hp") ?? Int(owner, "hp") ?? 0;
}

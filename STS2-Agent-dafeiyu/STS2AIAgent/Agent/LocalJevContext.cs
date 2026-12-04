using System.Text.Json;
using System.Text.Json.Nodes;

namespace STS2AIAgent.Agent;

/// <summary>Bounded facts for Laya's state segment, separate from its short question/option head.</summary>
internal static class LocalJevContext
{
    // Default JSON serialization escapes non-ASCII text. Its ASCII length is a conservative
    // byte/token bound; leave room for the head inside the installed 2048-token embedding batch.
    internal const int MaxSerializedLength = 1400;

    internal static JsonNode Build(string snapshotJson)
    {
        using var document = JsonDocument.Parse(snapshotJson);
        var root = document.RootElement;
        var result = new JsonObject();
        if (root.ValueKind != JsonValueKind.Object) return result;
        var state = root.TryGetProperty("state", out var nested) && nested.ValueKind == JsonValueKind.Object
            ? nested : root;
        Copy(state, result, result, "screen", "turn");

        // Reserve invariant facts before optional hand/scene rows can consume the state budget.
        if (state.TryGetProperty("run", out var run) && run.ValueKind == JsonValueKind.Object)
        {
            var brief = new JsonObject();
            if (TryAdd(result, result, "run", brief))
                Copy(run, brief, result, "hp", "current_hp", "max_hp", "gold", "floor", "act_id");
        }
        if (state.TryGetProperty("combat", out var combat) && combat.ValueKind == JsonValueKind.Object)
        {
            var player = new JsonObject();
            TryAdd(result, result, "player", player);
            combat.TryGetProperty("player", out var sourcePlayer);
            Copy(sourcePlayer, player, result, "hp", "current_hp", "max_hp", "block", "energy", "stars",
                "focus", "pet_missing", "cards_played_this_turn", "attacks_played_this_turn", "skills_played_this_turn");
            Copy(combat, result, result, "end_turn_will_kill_player");
            if (combat.TryGetProperty("action_readiness", out var readiness) && readiness.ValueKind == JsonValueKind.Object)
            {
                var ready = new JsonObject();
                if (TryAdd(result, result, "action_readiness", ready))
                    Copy(readiness, ready, result, "can_use_combat_actions", "local_ready_to_end_turn", "reason");
            }
            if (sourcePlayer.ValueKind == JsonValueKind.Object)
            {
                AddRows(sourcePlayer, player, result, "powers", "id", "power_id", "amount");
                AddRows(sourcePlayer, player, result, "orbs");
                AddRows(sourcePlayer, player, result, "pets");
            }
            AddRows(combat, result, result, "enemies", "i", "index", "hp", "current_hp", "max_hp", "block",
                "alive", "is_alive", "hittable", "is_hittable");
            AddRows(combat, result, result, "hand", "i", "index", "line", "name", "energy_cost", "star_cost", "playable");
        }
        else
        {
            foreach (var scene in new[] { "event", "reward", "rest", "shop", "map", "selection", "chest", "character_select" })
            {
                if (!state.TryGetProperty(scene, out var value) || value.ValueKind != JsonValueKind.Object) continue;
                var brief = new JsonObject();
                // Attach first: each row is measured with its wrapper and the rest of the state.
                if (!TryAdd(result, result, scene, brief)) continue;
                Copy(value, brief, result, "name", "title", "open", "pending_card_choice");
                foreach (var list in new[] { "options", "cards", "rewards", "relics" })
                    AddRows(value, brief, result, list, "i", "index", "line", "name", "price", "affordable", "claimable", "locked");
            }
        }
        return result;
    }

    internal static string Question(PlayStrategy strategy)
    {
        var goal = PlayStrategy.ClampGoal(strategy.Goal);
        if (goal.Length > 90) goal = goal[..90];
        return "Choose the best legal move; survive and win. " + goal;
    }

    private static void AddRows(JsonElement source, JsonObject target, JsonObject budgetRoot, string name, params string[] fields)
    {
        if (source.ValueKind != JsonValueKind.Object
            || !source.TryGetProperty(name, out var array) || array.ValueKind != JsonValueKind.Array) return;
        var rows = new JsonArray();
        if (!TryAdd(target, budgetRoot, name, rows)) return;
        var omitted = 0;
        foreach (var item in array.EnumerateArray())
        {
            JsonNode row;
            if (item.ValueKind == JsonValueKind.String && name is "powers" or "orbs" or "pets")
            {
                // The actual compact view uses formatted strings; raw powers remain objects.
                row = JsonValue.Create(item.GetString())!;
            }
            else if (item.ValueKind == JsonValueKind.Object)
            {
                var fact = new JsonObject();
                Copy(item, fact, fact, fields);
                if (fact.Count == 0) continue;
                row = fact;
            }
            else continue;

            rows.Add(row);
            if (!Fits(budgetRoot))
            {
                rows.RemoveAt(rows.Count - 1);
                omitted++;
                continue;
            }
            if (row is JsonObject obj && name == "enemies")
            {
                AddRows(item, obj, budgetRoot, "intents", "type", "intent_type", "damage", "hits", "total_damage");
                AddRows(item, obj, budgetRoot, "powers", "id", "power_id", "amount");
            }
        }
        if (omitted > 0) TryAdd(target, budgetRoot, name + "_omitted", JsonValue.Create(omitted)!);
    }

    private static void Copy(JsonElement source, JsonObject target, JsonObject budgetRoot, params string[] fields)
    {
        if (source.ValueKind != JsonValueKind.Object) return;
        foreach (var field in fields)
        {
            if (!source.TryGetProperty(field, out var value)
                || value.ValueKind is not (JsonValueKind.String or JsonValueKind.Number or JsonValueKind.True or JsonValueKind.False)) continue;
            TryAdd(target, budgetRoot, field, JsonNode.Parse(value.GetRawText())!);
        }
    }

    private static bool Fits(JsonObject budgetRoot) => budgetRoot.ToJsonString().Length <= MaxSerializedLength - 40;

    private static bool TryAdd(JsonObject target, JsonObject budgetRoot, string name, JsonNode value)
    {
        target[name] = value;
        if (Fits(budgetRoot)) return true;
        target.Remove(name);
        return false;
    }
}

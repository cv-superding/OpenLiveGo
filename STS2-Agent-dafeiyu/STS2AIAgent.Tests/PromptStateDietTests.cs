using System.Text.Json;
using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// The prompt is a projection of the frame, and the projection must not change an answer.
/// </summary>
/// <remarks>
/// Ported from <c>CharTyr/STS2-Agent</c> v0.20.0. Measured on the 2026-12-03 run, the same
/// <c>agent_view</c> was pasted into every request: 140 decisions spent 247k tokens, and roughly
/// 2,500-2,900 tokens per frame were fields no decision reads -- the whole map graph while a reward
/// was on screen, the solo player's deck repeated inside <c>run.players</c>, <c>run.piles</c>
/// duplicating <c>combat.draw/discard/exhaust</c>, ~25 readiness flags, and ~10 nulls per hand card.
///
/// Two invariants make this safe to wire into the prompt path and nowhere else:
/// <list type="bullet">
/// <item>Only the string handed in is transformed; the HTTP and MCP surfaces keep their shape, and
/// every planner in this build still reads the untouched frame.</item>
/// <item>Bad input comes back verbatim. This runs while a turn is being decided, where throwing
/// would end the turn.</item>
/// </list>
/// </remarks>
internal static class PromptStateDietTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("Diet.KeepsWhatDecisionsRead", () => Task.Run(KeepsWhatDecisionsRead));
        yield return ("Diet.DropsTheMapGraphOffTheMap", () => Task.Run(DropsTheMapGraphOffTheMap));
        yield return ("Diet.SlimsSoloPlayersButNotCoop", () => Task.Run(SlimsSoloPlayersButNotCoop));
        yield return ("Diet.TrimsReadinessAndHandNulls", () => Task.Run(TrimsReadinessAndHandNulls));
        yield return ("Diet.BadInputPassesThrough", () => Task.Run(BadInputPassesThrough));
        yield return ("Split.HoistsRunInventory", () => Task.Run(HoistsRunInventory));
        yield return ("Split.StaticPrefixSurvivesHpAndPotions", () => Task.Run(StaticPrefixSurvivesHpAndPotions));
        yield return ("Split.NewDeckCardRefreshesThePrefix", () => Task.Run(NewDeckCardRefreshesThePrefix));
    }

    /// <summary>
    /// The whole diet, applied at once, keeps every field a decision turns on and cuts the frame
    /// noticeably. Applying it twice must be a no-op, because the prompt path can be re-entered.
    /// </summary>
    private static Task KeepsWhatDecisionsRead()
    {
        var output = PromptStateDiet.Apply(Combat);
        var root = Parse(output);

        Assert.Equal("COMBAT", root.GetProperty("screen").GetString());
        Assert.Equal(2, root.GetProperty("available_actions").GetArrayLength());
        Assert.True(root.GetProperty("combat").GetProperty("action_readiness")
            .GetProperty("can_use_combat_actions").GetBoolean());
        Assert.Equal(2, root.GetProperty("combat").GetProperty("enemies").GetArrayLength());
        Assert.False(root.GetProperty("combat").GetProperty("end_turn_will_kill_player").GetBoolean());
        Assert.Equal(1, root.GetProperty("run").GetProperty("potions").GetArrayLength());
        Assert.Equal(9, root.GetProperty("combat").GetProperty("threat").GetProperty("incoming").GetInt32(),
            "unknown and future keys pass through untouched");
        var strike = root.GetProperty("combat").GetProperty("hand")[0];
        Assert.Equal(17, strike.GetProperty("cid").GetInt32());
        Assert.Equal(1, strike.GetProperty("vs").GetArrayLength(), "the damage preview is what the play is scored on");
        Assert.True(output.Contains("打击", StringComparison.Ordinal), "Chinese text stays literal UTF-8");
        Assert.True(output.Length < Compact(Combat).Length,
            $"the diet must shrink the frame (got {output.Length} of {Compact(Combat).Length})");
        Assert.Equal(output, PromptStateDiet.Apply(output), "applying twice changes nothing");
        return Task.CompletedTask;
    }

    /// <summary>
    /// Off the map screen the node graph is unactionable; the four keys a room can still react to
    /// stay, and on the map screen the graph itself is untouched.
    /// </summary>
    private static Task DropsTheMapGraphOffTheMap()
    {
        var offMap = Parse(PromptStateDiet.Apply(Combat, DietRules.MapGraphOnlyOnMap));
        Assert.False(offMap.GetProperty("map").TryGetProperty("nodes", out _), "no graph off the map screen");
        Assert.True(offMap.GetProperty("map").TryGetProperty("options", out _));
        Assert.True(offMap.GetProperty("run").TryGetProperty("piles", out _), "other rules did not run");

        var onMap = Parse(PromptStateDiet.Apply(
            Combat.Replace("\"screen\":\"COMBAT\"", "\"screen\":\"MAP\"", StringComparison.Ordinal),
            DietRules.MapGraphOnlyOnMap));
        Assert.True(onMap.GetProperty("map").TryGetProperty("nodes", out _), "the map screen keeps its graph");
        return Task.CompletedTask;
    }

    /// <summary>
    /// In a solo run <c>run.players[0]</c> re-lists the deck and relics the top level already carries.
    /// In co-op those same fields are the other players' inventories and must survive.
    /// </summary>
    private static Task SlimsSoloPlayersButNotCoop()
    {
        var solo = Parse(PromptStateDiet.Apply(Combat, DietRules.SoloPlayersSlim))
            .GetProperty("run").GetProperty("players")[0];
        Assert.False(solo.TryGetProperty("deck", out _), "the solo deck is a copy, not a fact");
        Assert.Equal(30, solo.GetProperty("current_hp").GetInt32());

        var coopFrame = Combat
            .Replace("\"multiplayer\":null",
                "\"multiplayer\":{\"is_multiplayer\":true,\"player_count\":2}", StringComparison.Ordinal)
            .Replace("\"players\":[{",
                "\"players\":[{\"player_id\":\"2\",\"is_local\":false,\"deck\":[]},{", StringComparison.Ordinal);
        var players = Parse(PromptStateDiet.Apply(coopFrame)).GetProperty("run").GetProperty("players");
        Assert.True(players[1].TryGetProperty("deck", out _),
            "in co-op the party's inventories are facts, not copies");
        return Task.CompletedTask;
    }

    /// <summary>
    /// ~25 readiness flags reduce to the ten a decision reads, and the nulls on a hand card go --
    /// except the unplayable diagnostics, which are the only explanation an unplayable card gives.
    /// </summary>
    private static Task TrimsReadinessAndHandNulls()
    {
        var readiness = Parse(PromptStateDiet.Apply(Combat, DietRules.ReadinessTrim))
            .GetProperty("combat").GetProperty("action_readiness");
        Assert.True(readiness.TryGetProperty("reason", out _));
        Assert.False(readiness.TryGetProperty("snapshot_stable", out _));

        var hand = Parse(PromptStateDiet.Apply(Combat, DietRules.HandCardNulls))
            .GetProperty("combat").GetProperty("hand");
        Assert.False(hand[0].TryGetProperty("why", out _), "a playable card's diagnostics are stale noise");
        Assert.False(hand[0].TryGetProperty("can_play_result", out _));
        Assert.False(hand[0].TryGetProperty("keywords", out _), "empty arrays go");
        Assert.True(hand[0].TryGetProperty("targets", out _), "a non-empty target list stays");
        Assert.Equal("unplayable", hand[1].GetProperty("why").GetString(),
            "an unplayable card keeps its reason");
        Assert.False(hand[1].TryGetProperty("target", out _));

        var top = Parse(PromptStateDiet.Apply(Combat, DietRules.NullTopLevelSections));
        Assert.False(top.TryGetProperty("shop", out _), "a null section is an absence the screen already states");
        Assert.True(top.TryGetProperty("combat", out _));
        Assert.True(top.TryGetProperty("screen", out _), "screen, actions, in_combat, run_id and turn keep their nulls");
        return Task.CompletedTask;
    }

    /// <summary>Nothing here may throw: this runs while a turn is being decided.</summary>
    private static Task BadInputPassesThrough()
    {
        Assert.Equal(string.Empty, PromptStateDiet.Apply(null));
        Assert.Equal("  ", PromptStateDiet.Apply("  "));
        Assert.Equal("[]", PromptStateDiet.Apply("[]"));
        Assert.Equal("{not json", PromptStateDiet.Apply("{not json"));
        Assert.Equal("null", PromptStateDiet.Apply("null"));
        return Task.CompletedTask;
    }

    /// <summary>
    /// The split moves the deck, relics, their descriptions and the baseline glossary into a prefix
    /// that is byte-identical between turns, leaving only the volatile frame in the state message.
    /// </summary>
    private static Task HoistsRunInventory()
    {
        var cache = new PlayStateSplitCache();
        var dieted = PromptStateDiet.Apply(BossCombat(1));
        var split = cache.Split(dieted, "COMBAT");

        Assert.NotNull(split.StaticRunJson);
        using var staticDoc = JsonDocument.Parse(split.StaticRunJson!);
        using var dynamicDoc = JsonDocument.Parse(split.DynamicStateJson);

        var staticRoot = staticDoc.RootElement;
        Assert.Equal("RUN_BOSS", staticRoot.GetProperty("run_id").GetString());
        var staticRun = staticRoot.GetProperty("run");
        Assert.Equal("铁甲战士", staticRun.GetProperty("character").GetString());
        Assert.Equal(2, staticRun.GetProperty("deck").GetArrayLength());
        Assert.Equal(2, staticRun.GetProperty("relics").GetArrayLength());
        Assert.Equal(2, staticRun.GetProperty("relic_descriptions").GetArrayLength());
        Assert.Equal(2, staticRoot.GetProperty("glossary").EnumerateObject().Count());

        var dynamicRoot = dynamicDoc.RootElement;
        var dynamicRun = dynamicRoot.GetProperty("run");
        Assert.False(dynamicRun.TryGetProperty("deck", out _), "the deck is hoisted out of the volatile state");
        Assert.False(dynamicRun.TryGetProperty("relics", out _));
        Assert.False(dynamicRun.TryGetProperty("relic_descriptions", out _));
        Assert.False(dynamicRoot.TryGetProperty("glossary", out _), "the baseline glossary is hoisted too");
        Assert.Equal("52/80", dynamicRun.GetProperty("hp").GetString(), "hp stays volatile");
        Assert.Equal(1, dynamicRun.GetProperty("potions").GetArrayLength(), "potions stay volatile");
        Assert.Equal(2, dynamicRun.GetProperty("relic_stacks").GetArrayLength(), "live counters stay volatile");
        return Task.CompletedTask;
    }

    /// <summary>
    /// HP, potions, relic counters and a keyword that only appears mid-fight must not disturb the
    /// prefix: a changed prefix is a cold provider cache on the next request.
    /// </summary>
    private static Task StaticPrefixSurvivesHpAndPotions()
    {
        var cache = new PlayStateSplitCache();
        var turn1 = cache.Split(PromptStateDiet.Apply(BossCombat(1, hp: "52/80", stacks: 7, potion: true)), "COMBAT");
        var turn2 = cache.Split(PromptStateDiet.Apply(
            BossCombat(2, hp: "41/80", stacks: 9, potion: false, extraGlossary: "砂坑")), "COMBAT");
        var turn3 = cache.Split(PromptStateDiet.Apply(BossCombat(3, hp: "33/80", stacks: 1, potion: false)), "COMBAT");

        Assert.Equal(turn1.StaticRunJson, turn2.StaticRunJson,
            "the prefix must stay byte-for-byte identical when HP, potions and counters change");
        Assert.Equal(turn1.StaticRunJson, turn3.StaticRunJson);

        using var turn2Dynamic = JsonDocument.Parse(turn2.DynamicStateJson);
        var delta = turn2Dynamic.RootElement.GetProperty("glossary");
        Assert.Equal(1, delta.EnumerateObject().Count(), "only the mid-fight keyword stays in the volatile state");
        Assert.True(delta.TryGetProperty("砂坑", out _));

        using var turn3Dynamic = JsonDocument.Parse(turn3.DynamicStateJson);
        Assert.False(turn3Dynamic.RootElement.TryGetProperty("glossary", out _),
            "a frame without the keyword carries no glossary at all");
        return Task.CompletedTask;
    }

    /// <summary>Picking up a card changes the prefix immediately -- the next decision must see it.</summary>
    private static Task NewDeckCardRefreshesThePrefix()
    {
        var cache = new PlayStateSplitCache();
        var before = cache.Split(PromptStateDiet.Apply(BossCombat(1)), "COMBAT");
        var after = cache.Split(PromptStateDiet.Apply(BossCombat(2, extraDeckCard: "腐化+ [2] ×1")), "COMBAT");

        Assert.NotNull(before.StaticRunJson);
        Assert.NotNull(after.StaticRunJson);
        Assert.True(!string.Equals(before.StaticRunJson, after.StaticRunJson, StringComparison.Ordinal),
            "adding a card to run.deck must refresh the prefix immediately");
        Assert.True(after.StaticRunJson!.Contains("腐化+", StringComparison.Ordinal));
        return Task.CompletedTask;
    }

    private static JsonElement Parse(string json) => JsonDocument.Parse(json).RootElement.Clone();

    private static string Compact(string json) => json.Replace("\n", string.Empty, StringComparison.Ordinal)
        .Replace("  ", string.Empty, StringComparison.Ordinal);

    /// <summary>
    /// A boss frame in this build's own compact shape: the fields the split reads
    /// (<c>run.deck/relics/relic_ids/relic_descriptions/ascension_effects</c>, <c>glossary</c>) plus the
    /// fields it must leave behind (hp, potions, relic counters, hand, enemies).
    /// </summary>
    private static string BossCombat(int turn, string hp = "52/80", int stacks = 7, bool potion = true,
        string? extraGlossary = null, string? extraDeckCard = null)
    {
        var deck = """{"line":"打击*5","card_ids":["STRIKE_IRONCLAD"]},{"line":"防御*4","card_ids":["DEFEND_IRONCLAD"]}""";
        if (extraDeckCard != null)
        {
            deck += ",{\"line\":" + JsonSerializer.Serialize(extraDeckCard) + "}";
        }
        var potions = potion
            ? """{"i":0,"potion_id":"FIRE_POTION","usable":true,"line":"火焰药水"}"""
            : string.Empty;
        var glossary = "{\"易伤\":\"受到的攻击伤害提高50%。\",\"力量\":\"每层使攻击伤害+1。\"";
        if (extraGlossary != null)
        {
            glossary += "," + JsonSerializer.Serialize(extraGlossary) + ":"
                + JsonSerializer.Serialize(extraGlossary + "的说明");
        }

        glossary += "}";

        return $$"""
            {"version":13,"screen":"COMBAT","in_combat":true,"run_id":"RUN_BOSS","turn":{{turn}},
             "available_actions":["play_card","end_turn"],"multiplayer":null,"shop":null,"event":null,
             "combat":{"action_readiness":{"can_use_combat_actions":true,"reason":"ready",
                         "actions_settled":true,"is_paused":false,"snapshot_stable":true,
                         "player_action_phase":true,"combat_room_mode":"ActiveCombat"},
                       "player":{"hp":"{{hp}}","block":0,"energy":3},
                       "end_turn_will_kill_player":false,
                       "hand":[{"i":0,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","playable":true,
                                "energy_cost":1,"targets":[0],"keywords":[],"mods":[]}],
                       "enemies":[{"i":0,"enemy_id":"SLIME","hp":"12/40","alive":true,"hittable":true,
                                   "intents":[{"intent_type":"Attack","damage":9,"hits":1,"total_damage":9}]}]},
             "run":{"character":"铁甲战士","ascension":0,"ascension_effects":[],"floor":12,
                    "hp":"{{hp}}","gold":99,"max_energy":3,"base_orb_slots":0,
                    "deck":[{{deck}}],
                    "relics":["燃烧之血","金刚杵"],"relic_ids":["BURNING_BLOOD","VAJRA"],
                    "relic_stacks":[{{stacks}},null],
                    "relic_descriptions":["战斗结束时回复6点生命。","战斗开始时获得1点力量。"],
                    "potions":[{{potions}}]},
             "glossary":{{glossary}}}
            """;
    }

    // A combat frame with every shape the diet reads: a map graph off the map screen, a solo player
    // re-listing the inventory, duplicated piles, a full readiness block and null-laden hand cards.
    private const string Combat = """
        {"version":13,"screen":"COMBAT","in_combat":true,"run_id":"R1","turn":2,"available_actions":["play_card","end_turn"],
         "multiplayer":null,"shop":null,"event":null,
         "combat":{"action_readiness":{"can_use_combat_actions":true,"reason":"ready","actions_settled":true,"is_paused":false,"snapshot_stable":true,"player_action_phase":true,"combat_room_mode":"ActiveCombat"},
                   "threat":{"incoming":9},
                   "player":{"hp":"30/80","block":0,"energy":3},
                   "end_turn_will_kill_player":false,
                   "hand":[{"i":0,"cid":17,"type":"attack","card_id":"STRIKE","line":"打击 [1]","playable":true,"can_play_result":true,"why":null,"unplayable_reason":null,"target":"enemy","targets":[0,1],"keywords":[],"mods":[],"vs":[{"enemy":0,"damage":6}]},
                           {"i":1,"cid":18,"card_id":"WOUND","line":"伤口","playable":false,"why":"unplayable","unplayable_reason":"unplayable","targets":[],"target":null}],
                   "enemies":[{"i":0,"hp":"12/40","alive":true,"hittable":true},{"i":1,"hp":"8/20","alive":true,"hittable":true}]},
         "run":{"hp":"30/80","gold":99,"deck":[{"line":"打击*5"}],"potions":[{"i":0,"potion_id":"FIRE_POTION","usable":true}],
                "players":[{"player_id":"1","is_local":true,"current_hp":30,"max_hp":80,"gold":99,"deck":[{"line":"打击*5"}],"relics":["燃烧之血"],"potions":[]}],
                "piles":{"draw":[{"line":"防御*4"}],"discard":[],"exhaust":[]}},
         "map":{"open":false,"current":"3,1","boss_node":"14,3","nodes":[{"coord":"0,0","children":["1,1"]},{"coord":"1,1","children":["2,1"]}],"votes":[],"options":[]}}
        """;
}

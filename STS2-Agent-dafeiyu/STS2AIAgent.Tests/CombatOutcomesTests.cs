using System.Text.Json.Nodes;
using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>Supported-only arithmetic estimates, conditional on ending the turn after the option.</summary>
internal static class CombatOutcomesTests
{
    public static void AttackIntoLethalSaysThePlayerDies()
    {
        var options = JevOptionEnumerator.Enumerate(SurviveSnapshot);
        var strike = options.First(option => option.Id == "play_card:0->0");
        var defend = options.First(option => option.Id == "play_card:1");
        var endTurn = options.First(option => option.Id == "end_turn");

        Assert.Contains("enemy 0 9 -> 3 hp", strike.Description);
        Assert.Contains("if end now: 24 damage from shown attacks, hp 20 -> -4", strike.Description);
        Assert.Contains("if end now: 19 damage from shown attacks, hp 20 -> 1", defend.Description);
        Assert.Contains("block 0 + 5 = 5 vs 24 incoming", defend.Description);
        Assert.Contains("if end now: 24 damage from shown attacks, hp 20 -> -4", endTurn.Description);
    }

    public static void LethalAttackSaysTheAttackDoesNotLand()
    {
        var strike = JevOptionEnumerator.Enumerate(KillSnapshot).First(option => option.Id == "play_card:0->0");

        Assert.Contains("enemy 0 at 6 hp dies", strike.Description);
        Assert.Contains("its attack does not land", strike.Description);
        Assert.Contains("if end now: 0 damage from shown attacks, hp 12 -> 12", strike.Description);
    }

    public static void NonCombatScreensAreUntouched()
    {
        var options = JevOptionEnumerator.Enumerate(MapSnapshot);
        Assert.True(options.Count > 0, "map frame still enumerates");
        foreach (var option in options)
        {
            Assert.False(option.Description.Contains(" -> ", StringComparison.Ordinal), option.Description);
        }
    }

    public static void FrameWithoutHpIsLeftAlone()
    {
        var strike = JevOptionEnumerator.Enumerate(NoHpSnapshot).First(option => option.Id == "play_card:0->0");
        Assert.False(strike.Description.Contains(" -> ", StringComparison.Ordinal), strike.Description);
    }

    public static void MultiHitLineIsLeftAlone()
    {
        var strike = JevOptionEnumerator.Enumerate(MultiHitSnapshot).First(option => option.Id == "play_card:0->0");
        Assert.False(strike.Description.Contains(" -> ", StringComparison.Ordinal), strike.Description);
    }

    public static void ChineseBlockCardIsNotReadAsDamage()
    {
        var defend = JevOptionEnumerator.Enumerate(ChineseSnapshot).First(option => option.Id == "play_card:1");

        Assert.Contains("if end now: 19 damage from shown attacks, hp 20 -> 1", defend.Description);
        Assert.Contains("block 0 + 5 = 5 vs 24 incoming", defend.Description);
        Assert.False(defend.Description.Contains("24 damage from shown attacks", StringComparison.Ordinal));
    }

    public static void KillingOneOfTwoAttackersKeepsTheOther()
    {
        var options = JevOptionEnumerator.Enumerate(TwoEnemySnapshot);
        var kill = options.First(option => option.Id == "play_card:0->0");
        var other = options.First(option => option.Id == "play_card:0->1");

        Assert.Contains("enemy 0 at 6 hp dies", kill.Description);
        Assert.Contains("if end now: 9 damage from shown attacks, hp 10 -> 1", kill.Description);
        Assert.Contains("if end now: 15 damage from shown attacks, hp 10 -> -5", other.Description);
    }

    public static void AttackSubtractsExistingPlayerBlock()
    {
        var strike = ChangedOption(SurviveSnapshot, "play_card:0->0", combat =>
            combat["player"]!["block"] = 10);

        Assert.Contains("if end now: 14 damage from shown attacks, hp 20 -> 6", strike.Description);
    }

    public static void EnemyBlockPreventsFalseKill()
    {
        var strike = ChangedOption(KillSnapshot, "play_card:0->0", combat =>
            combat["enemies"]![0]!["block"] = 6);

        Assert.Contains("enemy 0 6 -> 6 hp", strike.Description);
        Assert.Contains("if end now: 11 damage from shown attacks, hp 12 -> 1", strike.Description);
        Assert.False(strike.Description.Contains("dies", StringComparison.Ordinal));
    }

    public static void EnemyBlockAbsorbsDamageBeforeHp()
    {
        var strike = ChangedOption(KillSnapshot, "play_card:0->0", combat =>
            combat["enemies"]![0]!["block"] = 4);

        Assert.Contains("enemy 0 6 -> 4 hp", strike.Description);
    }

    public static void DamageThroughEnemyBlockCanStillKill()
    {
        var strike = ChangedOption(KillSnapshot, "play_card:0->0", combat =>
        {
            combat["enemies"]![0]!["block"] = 4;
            combat["hand"]![0]!["line"] = "Strike [1费] 10 dmg";
        });

        Assert.Contains("enemy 0 at 6 hp dies", strike.Description);
        Assert.Contains("if end now: 0 damage from shown attacks, hp 12 -> 12", strike.Description);
    }

    public static void UnknownEnemyBlockDoesNotPredictKillButKeepsEndTurnEstimate()
    {
        var strike = ChangedOption(KillSnapshot, "play_card:0->0", combat =>
            combat["enemies"]![0]!.AsObject().Remove("block"));
        Assert.False(strike.Description.Contains(" -> ", StringComparison.Ordinal));

        var endTurn = ChangedOption(KillSnapshot, "end_turn", combat =>
            combat["enemies"]![0]!.AsObject().Remove("block"));
        Assert.Contains("if end now: 11 damage from shown attacks, hp 12 -> 1", endTurn.Description);
    }

    public static void NullEnemyBlockDoesNotPredictKillButKeepsEndTurnEstimate()
    {
        var strike = ChangedOption(KillSnapshot, "play_card:0->0", combat =>
            combat["enemies"]![0]! ["block"] = null);
        Assert.False(strike.Description.Contains(" -> ", StringComparison.Ordinal));

        var endTurn = ChangedOption(KillSnapshot, "end_turn", combat =>
            combat["enemies"]![0]! ["block"] = null);
        Assert.Contains("if end now: 11 damage from shown attacks, hp 12 -> 1", endTurn.Description);
    }

    public static void MalformedEnemyBlockDoesNotPredictKillButKeepsEndTurnEstimate()
    {
        var strike = ChangedOption(KillSnapshot, "play_card:0->0", combat =>
            combat["enemies"]![0]! ["block"] = "unknown");
        Assert.False(strike.Description.Contains(" -> ", StringComparison.Ordinal));

        var endTurn = ChangedOption(KillSnapshot, "end_turn", combat =>
            combat["enemies"]![0]! ["block"] = "unknown");
        Assert.Contains("if end now: 11 damage from shown attacks, hp 12 -> 1", endTurn.Description);
    }

    public static void UnknownAttackDamageIsNotAssumedSafe()
    {
        var endTurn = ChangedOption(KillSnapshot, "end_turn", combat =>
            combat["enemies"]![0]!["intents"] = JsonNode.Parse("""[{"intent_type":"Attack","damage":null,"hits":1,"total_damage":null}]"""));

        Assert.Equal("end_turn", endTurn.Description);
    }

    public static void MissingOrEmptyIntentsAreNotAssumedSafe()
    {
        foreach (var intents in new[] { "null", "[]" })
        {
            var endTurn = ChangedOption(KillSnapshot, "end_turn", combat =>
                combat["enemies"]![0]!["intents"] = JsonNode.Parse(intents));
            Assert.Equal("end_turn", endTurn.Description);
        }
    }

    public static void UnknownIntentTypeIsNotAssumedSafe()
    {
        var endTurn = ChangedOption(KillSnapshot, "end_turn", combat =>
            combat["enemies"]![0]!["intents"] = JsonNode.Parse("""[{"intent_type":"Unknown","total_damage":0}]"""));

        Assert.Equal("end_turn", endTurn.Description);
    }

    public static void DeadEnemiesDoNotAddIncomingOrReceivePredictedKills()
    {
        var endTurn = ChangedOption(TwoEnemySnapshot, "end_turn", combat =>
            combat["enemies"]![0]!["alive"] = false);
        Assert.Contains("if end now: 9 damage from shown attacks, hp 10 -> 1", endTurn.Description);

        var deadTarget = ChangedOption(TwoEnemySnapshot, "play_card:0->0", combat =>
            combat["enemies"]![0]!["alive"] = false);
        Assert.False(deadTarget.Description.Contains(" -> ", StringComparison.Ordinal));
    }

    public static void NonAttackingTargetDoesNotHaveAPhantomAttackStopped()
    {
        var strike = ChangedOption(KillSnapshot, "play_card:0->0", combat =>
            combat["enemies"]![0]!["intents"] = JsonNode.Parse("""[{"intent_type":"DebuffStrong","damage":null,"hits":null,"total_damage":null}]"""));

        Assert.Contains("if end now: 0 damage from shown attacks, hp 12 -> 12", strike.Description);
        Assert.False(strike.Description.Contains("its attack does not land", StringComparison.Ordinal));
    }

    public static void IncomingDamageFallbackRequiresKnownHitCount()
    {
        var endTurn = ChangedOption(KillSnapshot, "end_turn", combat =>
            combat["enemies"]![0]!["intents"] = JsonNode.Parse("""[{"intent_type":"Attack","damage":4,"hits":3}]"""));
        Assert.Contains("if end now: 12 damage from shown attacks, hp 12 -> 0", endTurn.Description);

        var unknownHits = ChangedOption(KillSnapshot, "end_turn", combat =>
            combat["enemies"]![0]!["intents"] = JsonNode.Parse("""[{"intent_type":"Attack","damage":4}]"""));
        Assert.Equal("end_turn", unknownHits.Description);
    }

    public static void NonPositiveOrMalformedHitCountsDoNotCreatePhantomDamage()
    {
        foreach (var hits in new[] { "0", "-1", "\"unknown\"" })
        {
            var endTurn = ChangedOption(KillSnapshot, "end_turn", combat =>
                combat["enemies"]![0]!["intents"] = JsonNode.Parse("[{\"intent_type\":\"Attack\",\"damage\":4,\"hits\":" + hits + "}]"));
            Assert.Equal("end_turn", endTurn.Description);
        }
    }

    public static void ConditionalAndWordedMultiHitEffectsAreNotExact()
    {
        foreach (var line in new[]
                 {
                     "Strike [1费] If the enemy is vulnerable, deal 6 damage",
                     "Strike [1费] Deal 6 damage twice",
                     "Strike [1费] Deal 6 damage to all enemies",
                     "Strike [1费] Deal 6 damage. Draw a card.",
                     "打击 [1费]：若敌人有易伤，造成6点伤害。",
                     "打击 [1费]：造成6点伤害两次。"
                 })
        {
            var strike = ChangedOption(KillSnapshot, "play_card:0->0", combat =>
                combat["hand"]![0]!["line"] = line);
            Assert.False(strike.Description.Contains(" -> ", StringComparison.Ordinal), line);
        }
    }

    public static void TargetlessDamageDoesNotPredictASingleTargetOutcome()
    {
        var strike = ChangedOption(KillSnapshot, "play_card:0", combat =>
            combat["hand"]![0]!["targets"] = new JsonArray());
        Assert.False(strike.Description.Contains(" -> ", StringComparison.Ordinal));
    }

    public static void EstimatesAreConditionalOnEndingNow()
    {
        foreach (var option in JevOptionEnumerator.Enumerate(SurviveSnapshot))
        {
            Assert.Contains("if end now:", option.Description);
            Assert.False(option.Description.Contains("and dies", StringComparison.Ordinal));
            Assert.False(option.Description.Contains("survives", StringComparison.Ordinal));
        }
    }

    private static JevOption ChangedOption(string snapshot, string id, Action<JsonObject> change)
    {
        var root = JsonNode.Parse(snapshot)!.AsObject();
        change(root["state"]!["combat"]!.AsObject());
        return JevOptionEnumerator.Enumerate(root.ToJsonString()).First(option => option.Id == id);
    }

    private const string TwoEnemySnapshot = """
{
  "state": {
    "screen": "COMBAT",
    "combat": {
      "player": {"hp": "10/80", "block": 0, "energy": 2},
      "hand": [
        {"i": 0, "line": "Strike [1费] 6 dmg", "playable": true, "targets": [0, 1]}
      ],
      "enemies": [
        {"i": 0, "name": "Louse", "hp": "6/20", "block": 0, "alive": true,
         "intents": [{"i": 0, "intent_type": "attack", "damage": 6, "hits": 1, "total_damage": 6}]},
        {"i": 1, "name": "Jaw Worm", "hp": "30/44", "block": 0, "alive": true,
         "intents": [{"i": 0, "intent_type": "attack", "damage": 9, "hits": 1, "total_damage": 9}]}
      ]
    }
  },
  "available_actions": [
    {"name": "play_card", "requires_index": true, "requires_target": false},
    {"name": "end_turn", "requires_index": false, "requires_target": false}
  ]
}
""";

    private const string SurviveSnapshot = """
{
  "state": {
    "screen": "COMBAT",
    "combat": {
      "player": {"hp": "20/80", "block": 0, "energy": 2},
      "hand": [
        {"i": 0, "line": "Strike [1费] 6 dmg", "playable": true, "targets": [0]},
        {"i": 1, "line": "Defend [1费] 5 block", "playable": true, "targets": []}
      ],
      "enemies": [
        {"i": 0, "name": "Book of Stabbing", "hp": "9/160", "block": 0, "alive": true,
         "intents": [{"i": 0, "intent_type": "attack", "damage": 24, "hits": 1, "total_damage": 24}]}
      ]
    }
  },
  "available_actions": [
    {"name": "play_card", "requires_index": true, "requires_target": false},
    {"name": "end_turn", "requires_index": false, "requires_target": false}
  ]
}
""";

    private const string KillSnapshot = """
{
  "state": {
    "screen": "COMBAT",
    "combat": {
      "player": {"hp": "12/80", "block": 0, "energy": 3},
      "hand": [
        {"i": 0, "line": "Strike [1费] 6 dmg", "playable": true, "targets": [0]}
      ],
      "enemies": [
        {"i": 0, "name": "Jaw Worm", "hp": "6/44", "block": 0, "alive": true,
         "intents": [{"i": 0, "intent_type": "attack", "damage": 11, "hits": 1, "total_damage": 11}]}
      ]
    }
  },
  "available_actions": [
    {"name": "play_card", "requires_index": true, "requires_target": false},
    {"name": "end_turn", "requires_index": false, "requires_target": false}
  ]
}
""";

    private const string MapSnapshot = """
{
  "state": {
    "screen": "MAP",
    "map": {"options": [{"i": 0, "line": "Monster (0,1)"}, {"i": 2, "line": "Elite (0,2)"}]}
  },
  "available_actions": [{"name": "choose_map_node", "requires_index": true, "requires_target": false}]
}
""";

    private const string ChineseSnapshot = """
{
  "state": {
    "screen": "COMBAT",
    "combat": {
      "player": {"hp": "20/80", "block": 0, "energy": 2},
      "hand": [
        {"i": 0, "line": "打击 [1费]：造成6点伤害", "playable": true, "targets": [0]},
        {"i": 1, "line": "防御 [1费]：获得5点格挡", "playable": true, "targets": []}
      ],
      "enemies": [
        {"i": 0, "name": "棘刺之书", "hp": "9/160", "block": 0, "alive": true,
         "intents": [{"i": 0, "intent_type": "attack", "damage": 24, "hits": 1, "total_damage": 24}]}
      ]
    }
  },
  "available_actions": [
    {"name": "play_card", "requires_index": true, "requires_target": false},
    {"name": "end_turn", "requires_index": false, "requires_target": false}
  ]
}
""";

    private const string MultiHitSnapshot = """
{
  "state": {
    "screen": "COMBAT",
    "combat": {
      "player": {"hp": "12/80", "block": 0, "energy": 1},
      "hand": [{"i": 0, "line": "Dagger Spray [1费] 3 damage 3 times", "playable": true, "targets": [0]}],
      "enemies": [
        {"i": 0, "name": "Louse", "hp": "9/20", "block": 0, "alive": true,
         "intents": [{"i": 0, "intent_type": "attack", "damage": 5, "hits": 1, "total_damage": 5}]}
      ]
    }
  },
  "available_actions": [
    {"name": "play_card", "requires_index": true, "requires_target": false},
    {"name": "end_turn", "requires_index": false, "requires_target": false}
  ]
}
""";

    private const string NoHpSnapshot = """
{
  "state": {
    "screen": "COMBAT",
    "combat": {
      "player": {"block": 0, "energy": 2},
      "hand": [{"i": 0, "line": "Strike [1费] 6 dmg", "playable": true, "targets": [0]}],
      "enemies": [
        {"i": 0, "name": "Book of Stabbing", "hp": "9/160", "block": 0, "alive": true,
         "intents": [{"i": 0, "intent_type": "attack", "damage": 24, "hits": 1, "total_damage": 24}]}
      ]
    }
  },
  "available_actions": [
    {"name": "play_card", "requires_index": true, "requires_target": false},
    {"name": "end_turn", "requires_index": false, "requires_target": false}
  ]
}
""";
}

using System.Text.Json.Nodes;
using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>Turn ordering must follow reachable states, not stale previews or traversal order.</summary>
internal static class CombatOrderingRegressionTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("CombatOrdering.BashThenStrikeFindsSeventeenDamageLethal", () => Task.Run(BashThenStrikeFindsSeventeenDamageLethal));
        yield return ("CombatOrdering.ImmediateLethalDoesNotRequireBashFirst", () => Task.Run(ImmediateLethalDoesNotRequireBashFirst));
        yield return ("CombatOrdering.InitialVulnerablePreviewIsNotScaledTwice", () => Task.Run(InitialVulnerablePreviewIsNotScaledTwice));
        yield return ("CombatOrdering.InitialVulnerableSurvivesAnUnrelatedFirstPlay", () => Task.Run(InitialVulnerableSurvivesAnUnrelatedFirstPlay));
        yield return ("CombatOrdering.BodySlamRecomputesAfterBlockDespiteZeroRootPreview", () => Task.Run(BodySlamRecomputesAfterBlockDespiteZeroRootPreview));
        yield return ("CombatOrdering.HandEnumerationCannotPruneTheStrongerSibling", () => Task.Run(HandEnumerationCannotPruneTheStrongerSibling));
        yield return ("CombatOrdering.CommutingAttacksHaveEqualRootLineScores", () => Task.Run(CommutingAttacksHaveEqualRootLineScores));
        yield return ("CombatOrdering.PenetratingPreviewAndAppliedKillAgree", () => Task.Run(PenetratingPreviewAndAppliedKillAgree));
        yield return ("CombatOrdering.RageWithoutAnAttackDoesNotCreateBlock", () => Task.Run(RageWithoutAnAttackDoesNotCreateBlock));
        yield return ("CombatOrdering.RageTriggersOnlyOnAttacksPlayedAfterIt", () => Task.Run(RageTriggersOnlyOnAttacksPlayedAfterIt));
    }

    private static void BashThenStrikeFindsSeventeenDamageLethal()
    {
        // Both previews belong to the ORIGINAL frame: Bash 8, Strike 6. Only Bash -> Strike
        // changes the second hit to floor(6 * 1.5) = 9, reaching this enemy's exact 17 HP.
        var frame = Frame(Bash + "," + Strike, enemyHp: 17, energy: 3);
        var plan = Choose(frame, reverseOptions: true);

        Assert.NotNull(plan.Chosen);
        Assert.Equal("play_card:0->0", plan.Chosen!.Id);
        Assert.True(plan.Score > 900, $"8 + 9 must be recognized as a kill, not the stale 8 + 6: {plan.Score}, {plan.Reason}");
    }

    private static void ImmediateLethalDoesNotRequireBashFirst()
    {
        const string lethal = """
            {"i":1,"card_id":"CARNAGE","energy_cost":2,"playable":true,"targets":[0],
             "line":"Deal 20 damage.","damage_preview":[{"enemy_index":0,"total_damage":20,"hits":1,"ignores_block":false}]}
            """;
        var plan = Choose(Frame(Bash + "," + lethal, enemyHp: 17, energy: 4));

        Assert.NotNull(plan.Chosen);
        Assert.Equal("play_card:1->0", plan.Chosen!.Id,
            "an immediate one-card kill must beat spending a card on Vulnerable first");
    }

    private static void InitialVulnerablePreviewIsNotScaledTwice()
    {
        const string vulnerableStrike = """
            {"i":0,"card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0],
             "line":"Deal 6 damage.","damage_preview":[{"enemy_index":0,"total_damage":9,"hits":1,"ignores_block":false}]}
            """;
        var plan = Choose(Frame(vulnerableStrike, enemyHp: 12, energy: 1,
            powers: "[\"VULNERABLE_POWER 2 [debuff]\"]"));

        Assert.NotNull(plan.Chosen);
        Assert.Equal("play_card:0->0", plan.Chosen!.Id);
        // Nine stated damage leaves three HP. Applying Vulnerable again would invent a kill;
        // ignoring the preview would leave six. The isolated score must represent neither error.
        Assert.True(plan.Score > -4 && plan.Score < -2,
            $"the root preview already includes Vulnerable and must leave 3 HP: {plan.Score}, {plan.Reason}");
    }

    private static void InitialVulnerableSurvivesAnUnrelatedFirstPlay()
    {
        const string hand = """
            {"i":0,"card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[],"line":"Gain 5 Block."},
            {"i":1,"card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0],
             "line":"Deal 6 damage.","damage_preview":[{"enemy_index":0,"total_damage":9,"hits":1,"ignores_block":false}]}
            """;
        foreach (var powers in new[]
        {
            "[\"VULNERABLE_POWER 2\"]",
            "[\"VULNERABLE_POWER 2 [debuff]\"]",
            "[{\"power_id\":\"VULNERABLE_POWER\",\"amount\":2}]"
        })
        {
            // Restrict only the first action, not the hand available to the actual turn search.
            var plan = Choose(Frame(hand, enemyHp: 10, energy: 2, powers: powers), onlyFirstCard: 0);
            Assert.NotNull(plan.Chosen);
            Assert.Equal("play_card:0", plan.Chosen!.Id);
            Assert.True(plan.Score > -2 && plan.Score < 0,
                $"Defend does not remove Vulnerable: the next Strike deals 9 once, leaving 1 HP ({powers}): {plan.Score}");
        }
    }

    private static void BodySlamRecomputesAfterBlockDespiteZeroRootPreview()
    {
        const string hand = """
            {"i":0,"card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[],
             "line":"Gain 10 Block.","block_preview":10},
            {"i":1,"card_id":"BODY_SLAM","energy_cost":1,"playable":true,"targets":[0],
             "line":"Deal damage equal to your current Block.",
             "damage_preview":[{"enemy_index":0,"total_damage":0,"hits":1,"ignores_block":false}]}
            """;
        var plan = Choose(Frame(hand, enemyHp: 10, energy: 2));

        Assert.NotNull(plan.Chosen);
        Assert.Equal("play_card:0", plan.Chosen!.Id);
        Assert.True(plan.Score > 900,
            $"10 block followed by Body Slam must kill despite its original zero preview: {plan.Score}, {plan.Reason}");
    }

    private static void HandEnumerationCannotPruneTheStrongerSibling()
    {
        const string root = """
            {"i":0,"card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[],"line":"Gain 1 Block."}
            """;
        const string small = """
            {"i":1,"card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[],"line":"Gain 2 Block."}
            """;
        const string large = """
            {"i":2,"card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[],"line":"Gain 10 Block."}
            """;
        const string slam = """
            {"i":3,"card_id":"BODY_SLAM","energy_cost":1,"playable":true,"targets":[0],"line":"Deal damage equal to your current Block."}
            """;
        // The root is fixed in both searches. The same Slam at the same energy is reached with
        // either 3 or 11 block; visiting the 3-block branch cannot discard the 11-block sibling.
        var smallFirst = Choose(Frame(string.Join(",", root, small, large, slam), enemyHp: 11, energy: 3), onlyFirstCard: 0);
        var largeFirst = Choose(Frame(string.Join(",", root, large, small, slam), enemyHp: 11, energy: 3), onlyFirstCard: 0);

        Assert.NotNull(smallFirst.Chosen);
        Assert.NotNull(largeFirst.Chosen);
        Assert.Equal("play_card:0", smallFirst.Chosen!.Id);
        Assert.Equal("play_card:0", largeFirst.Chosen!.Id);
        Assert.True(smallFirst.Score > 900, $"small sibling first hid the reachable 1 + 10 Slam kill: {smallFirst.Score}");
        Assert.True(largeFirst.Score > 900, $"the 1 + 10 Slam kill must remain reachable: {largeFirst.Score}");
        Assert.True(Math.Abs(smallFirst.Score - largeFirst.Score) < 0.001,
            $"hand serialization order changed the same root's best reachable state: {smallFirst.Score} vs {largeFirst.Score}");
    }

    private static void CommutingAttacksHaveEqualRootLineScores()
    {
        const string hand = """
            {"i":0,"card_id":"ATTACK_SIX","energy_cost":1,"playable":true,"targets":[0],"line":"Deal 6 damage."},
            {"i":1,"card_id":"ATTACK_EIGHT","energy_cost":1,"playable":true,"targets":[0],"line":"Deal 8 damage."}
            """;
        var plan = Choose(Frame(hand, enemyHp: 30, energy: 2),
            weights: ArithmeticWeights with { KillProximityWeight = 1 });
        var sixFirst = plan.Ranked.Single(row => row.Id == "play_card:0->0").Score;
        var eightFirst = plan.Ranked.Single(row => row.Id == "play_card:1->0").Score;

        // Both legal orders spend two cards and two energy, deal 14, and leave the same enemy
        // at 16 HP. Crediting only the LAST transition makes the 8/24 and 6/22 fractions disagree.
        Assert.True(Math.Abs(sixFirst - eightFirst) < 0.001,
            $"equivalent terminal positions cannot depend on the last attack's size: {sixFirst} vs {eightFirst}");
    }

    private static void PenetratingPreviewAndAppliedKillAgree()
    {
        const string penetrating = """
            {"i":0,"card_id":"PENETRATING_HIT","energy_cost":1,"playable":true,"targets":[0],
             "line":"Deal 5 damage.","damage_preview":[{"enemy_index":0,"total_damage":5,"hits":1,"ignores_block":true}]}
            """;
        const string ordinary = """
            {"i":0,"card_id":"ORDINARY_HIT","energy_cost":1,"playable":true,"targets":[0],
             "line":"Deal 5 damage.","damage_preview":[{"enemy_index":0,"total_damage":5,"hits":1,"ignores_block":false}]}
            """;
        var bypass = Choose(Frame(penetrating, enemyHp: 5, enemyBlock: 20, energy: 1));
        var clear = Choose(Frame(ordinary, enemyHp: 5, enemyBlock: 0, energy: 1));
        var blocked = Choose(Frame(ordinary, enemyHp: 5, enemyBlock: 20, energy: 1));

        Assert.NotNull(bypass.Chosen);
        Assert.Equal("play_card:0->0", bypass.Chosen!.Id);
        Assert.True(clear.Score > 900, "the ordinary unblocked five-damage hit must kill five HP");
        Assert.True(Math.Abs(bypass.Score - clear.Score) < 0.001,
            $"bypassing block must actually clear the board, not only claim a transition kill: {bypass.Score} vs {clear.Score}");
        Assert.True(blocked.Score < 0, $"an ordinary hit absorbed by 20 block must not invent a kill: {blocked.Score}");
    }

    private static void RageWithoutAnAttackDoesNotCreateBlock()
    {
        var plan = Choose(Frame(Rage, enemyHp: 30, energy: 0, incoming: 5, playerHp: 5),
            weights: TriggerWeights);

        Assert.NotNull(plan.Chosen);
        Assert.Equal("end_turn", plan.Chosen!.Id,
            "Rage installs an attack trigger; without any attack it grants zero immediate block");
    }

    private static void RageTriggersOnlyOnAttacksPlayedAfterIt()
    {
        const string attack = """
            {"i":1,"card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0],"line":"Deal 6 damage."}
            """;
        var plan = Choose(Frame(Rage + "," + attack, enemyHp: 20, energy: 1, incoming: 5, playerHp: 5),
            weights: TriggerWeights);
        var rageFirst = plan.Ranked.Single(row => row.Id == "play_card:0").Score;
        var attackFirst = plan.Ranked.Single(row => row.Id == "play_card:1->0").Score;

        Assert.NotNull(plan.Chosen);
        Assert.Equal("play_card:0", plan.Chosen!.Id);
        Assert.True(rageFirst > attackFirst + 400,
            $"Rage -> Attack grants 3 block and survives; Attack -> Rage grants none and stays lethal: {rageFirst} vs {attackFirst}");
    }

    private static CombatPlanner.Plan Choose(string frame, bool reverseOptions = false,
        int? onlyFirstCard = null, CombatEvaluator.Weights? weights = null)
    {
        var options = JevOptionEnumerator.Enumerate(frame);
        if (onlyFirstCard is { } index)
        {
            options = options.Where(option => option.CardIndex == index || option.Id == "end_turn").ToList();
        }
        if (reverseOptions) options.Reverse();
        return CombatPlanner.Choose(frame, options, weights ?? ArithmeticWeights);
    }

    private static string Frame(string hand, int enemyHp = 30, int energy = 3,
        int enemyBlock = 0, int incoming = 0, int playerBlock = 0, int playerHp = 40,
        string powers = "[]")
    {
        var root = JsonNode.Parse("""
            {"state":{"screen":"COMBAT","turn":1,"available_actions":["play_card","end_turn"],
              "combat":{"player":{"hp":"40/80","block":0,"energy":3},"hand":[],
                "enemies":[{"i":0,"hp":"30/30","block":0,"is_alive":true,"powers":[],
                  "intents":[{"intent_type":"Attack","damage":0,"hits":1,"total_damage":0}]}]}},
             "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
            """)!;
        var combat = root["state"]!["combat"]!;
        combat["player"]!["hp"] = $"{playerHp}/80";
        combat["player"]!["block"] = playerBlock;
        combat["player"]!["energy"] = energy;
        combat["hand"] = JsonNode.Parse("[" + hand + "]");
        var enemy = combat["enemies"]![0]!;
        enemy["hp"] = $"{enemyHp}/{enemyHp}";
        enemy["block"] = enemyBlock;
        enemy["powers"] = JsonNode.Parse(powers);
        enemy["intents"]![0]!["damage"] = incoming;
        enemy["intents"]![0]!["total_damage"] = incoming;
        return root.ToJsonString();
    }

    // Fixed literal fixtures keep the two original previews visible; neither is computed by
    // CombatPlanner, CombatMath, CombatEvaluator or any other production test oracle.
    private const string Bash = """
        {"i":0,"card_id":"BASH","energy_cost":2,"playable":true,"targets":[0],
         "line":"Deal 8 damage. Apply 2 Vulnerable.",
         "damage_preview":[{"enemy_index":0,"total_damage":8,"hits":1,"ignores_block":false}]}
        """;
    private const string Strike = """
        {"i":1,"card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0],
         "line":"Deal 6 damage.","damage_preview":[{"enemy_index":0,"total_damage":6,"hits":1,"ignores_block":false}]}
        """;
    private const string Rage = """
        {"i":0,"card_id":"RAGE","energy_cost":0,"playable":true,"targets":[],
         "line":"Whenever you play an Attack this turn, gain 3 Block."}
        """;

    // Isolate HP remaining and real kills so the expected damage follows hand arithmetic,
    // not a call to the evaluator under test. Other heuristics cannot hide a missing kill.
    private static readonly CombatEvaluator.Weights ArithmeticWeights = new()
    {
        KillBonus = 1000, BuffKillBonus = 0, StrengthKillBonusPer = 0,
        DamageAliveWeight = 1, DamageDeadWeight = 0, KillProximityWeight = 0, KilledThreatValue = 0,
        ThreatBuffIntent = 0, ThreatStrengthPer = 0, ThreatAttackDamagePer = 0, ThreatMaxHpPer = 0,
        ThreatStatusIntent = 0, ThreatDebuffIntent = 0,
        EffectiveBlockWeight = 0, WastedBlockPenalty = 0, IdleBlockWeight = 0,
        HpBlockFraction = 0, HpBlockScale = 0,
        UnblockedDamagePenalty = 0, LethalDamagePenalty = 0,
        HurtUnblockedMultiplier = 1, HurtHpFraction = 0, RemainingHpValue = 0, SelfDamageWeight = 0,
        VulnerableValue = 0, WeakVsAttackValue = 0, WeakVsOtherValue = 0,
        StrengthGainedValue = 0, DexterityGainedValue = 0, UnspentEnergyPenalty = 0, CardDrawValue = 0
    };
    private static readonly CombatEvaluator.Weights TriggerWeights = ArithmeticWeights with
    {
        EffectiveBlockWeight = 1, UnblockedDamagePenalty = 1, LethalDamagePenalty = 500
    };
}

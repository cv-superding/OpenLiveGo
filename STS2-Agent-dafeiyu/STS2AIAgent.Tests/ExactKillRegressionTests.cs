using System.Text.Json.Nodes;
using STS2AIAgent.Agent;
using STS2AIAgent.Llm;

namespace STS2AIAgent.Tests;

internal static class ExactKillRegressionTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("ExactKill.BlockedDamageIsNotLethal", BlockedDamageIsNotLethal);
        yield return ("ExactKill.UnblockableDamageIsLethal", UnblockableDamageIsLethal);
        yield return ("ExactKill.MixedDamagePaysBlockOnlyOnce", MixedDamagePaysBlockOnlyOnce);
        yield return ("ExactKill.MixedDamageCannotSpendUnblockableOnBlock", MixedDamageCannotSpendUnblockableOnBlock);
        yield return ("ExactKill.DamageMustFitTheEnergyBudget", DamageMustFitTheEnergyBudget);
        yield return ("ExactKill.UnaffordableUnknownDoesNotHideKnownLethal", UnaffordableUnknownDoesNotHideKnownLethal);
        yield return ("ExactKill.NegativeCostCannotFinanceAnotherCard", NegativeCostCannotFinanceAnotherCard);
        yield return ("ExactKill.MissingPreviewStaysUnknown", MissingPreviewStaysUnknown);
        yield return ("ExactKill.ChangingPreviewContextStaysUnknown", ChangingPreviewContextStaysUnknown);
        yield return ("ExactKill.TruncatedHandIsNotProvenNonlethal", TruncatedHandIsNotProvenNonlethal);
        yield return ("ExactKill.DeciderStartsInsideAffordableLethalSubset", DeciderStartsInsideAffordableLethalSubset);
        yield return ("ExactKill.DeciderKeepsPlannerTargetDespiteOptionOrder", DeciderKeepsPlannerTargetDespiteOptionOrder);
        yield return ("ExactKill.OneTargetKillIsNotAllEnemyClear", OneTargetKillIsNotAllEnemyClear);
        yield return ("ExactKill.ValidSingleCardLethalRemainsLocal", ValidSingleCardLethalRemainsLocal);
    }

    private static Task BlockedDamageIsNotLethal()
    {
        // 12 raw damage into 5 block leaves the 10 HP enemy alive on 3 HP.
        var frame = Frame([Attack(0, 1, 12)], [Enemy(0, 10, 5)], energy: 1);
        Assert.Equal<bool?>(false, CombatMath.CanKillThisTurn(frame, 0));
        return Task.CompletedTask;
    }

    private static Task UnblockableDamageIsLethal()
    {
        var frame = Frame([Attack(0, 1, 10, ignoresBlock: true)], [Enemy(0, 10, 100)], energy: 1);
        Assert.Equal<bool?>(true, CombatMath.CanKillThisTurn(frame, 0));
        return Task.CompletedTask;
    }

    private static Task MixedDamagePaysBlockOnlyOnce()
    {
        // The two regular hits remove 5 block and 7 HP; unblockable supplies the last 3 HP.
        var frame = Frame(
            [Attack(0, 1, 6), Attack(1, 1, 6), Attack(2, 0, 3, ignoresBlock: true)],
            [Enemy(0, 10, 5)], energy: 2);
        Assert.Equal<bool?>(true, CombatMath.CanKillThisTurn(frame, 0));
        return Task.CompletedTask;
    }

    private static Task MixedDamageCannotSpendUnblockableOnBlock()
    {
        // 8 regular damage loses 5 to block; 6 unblockable damage leaves the enemy on 1 HP.
        var frame = Frame(
            [Attack(0, 1, 8), Attack(1, 1, 6, ignoresBlock: true)],
            [Enemy(0, 10, 5)], energy: 2);
        Assert.Equal<bool?>(false, CombatMath.CanKillThisTurn(frame, 0));
        return Task.CompletedTask;
    }

    private static Task DamageMustFitTheEnergyBudget()
    {
        var hand = new[] { Attack(0, 1, 6), Attack(1, 1, 6) };
        Assert.Equal<bool?>(false, CombatMath.CanKillThisTurn(Frame(hand, [Enemy(0, 10)], energy: 1), 0));
        Assert.Equal<bool?>(true, CombatMath.CanKillThisTurn(Frame(hand, [Enemy(0, 10)], energy: 2), 0));
        return Task.CompletedTask;
    }

    private static Task UnaffordableUnknownDoesNotHideKnownLethal()
    {
        var expensive = Attack(0, 2, 50);
        expensive.Remove("damage_preview");
        var frame = Frame([expensive, Attack(1, 1, 10)], [Enemy(0, 10)], energy: 1);
        Assert.Equal<bool?>(true, CombatMath.CanKillThisTurn(frame, 0));
        return Task.CompletedTask;
    }

    private static Task NegativeCostCannotFinanceAnotherCard()
    {
        var frame = Frame([Attack(0, -1, 0), Attack(1, 2, 10)], [Enemy(0, 10)], energy: 1);
        Assert.True(CombatMath.CanKillThisTurn(frame, 0) != true,
            "a non-X negative cost is not an energy refund that finances a lethal card");
        return Task.CompletedTask;
    }

    private static Task MissingPreviewStaysUnknown()
    {
        var unknown = Attack(0, 1, 6);
        unknown.Remove("damage_preview");
        Assert.Null(CombatMath.CanKillThisTurn(Frame([unknown], [Enemy(0, 10)], energy: 1), 0));
        return Task.CompletedTask;
    }

    private static Task ChangingPreviewContextStaysUnknown()
    {
        var bash = Attack(0, 2, 8);
        bash["line"] = "Deal 8 damage. Apply 2 Vulnerable.";
        bash["resolved_rules_text"] = "Deal 8 damage. Apply 2 Vulnerable.";
        var frame = Frame([bash, Attack(1, 1, 6)], [Enemy(0, 16)], energy: 3);
        Assert.Null(CombatMath.CanKillThisTurn(frame, 0));
        return Task.CompletedTask;
    }

    private static Task TruncatedHandIsNotProvenNonlethal()
    {
        var hand = Enumerable.Range(0, CombatMath.MaxCardsSearched)
            .Select(index => Attack(index, 0, 0)).Append(Attack(12, 0, 10));
        var frame = Frame(hand, [Enemy(0, 10)], energy: 0);
        Assert.True(CombatMath.CanKillThisTurn(frame, 0) != false,
            "the search limit must not report false while an omitted card can kill");
        return Task.CompletedTask;
    }

    private static async Task DeciderStartsInsideAffordableLethalSubset()
    {
        // Spending the only energy on the first card strands the actual 10-damage lethal card.
        var frame = Frame([Attack(0, 1, 1), Attack(1, 1, 10)], [Enemy(0, 10)], energy: 1);
        var decision = await DecideLocally(frame);
        Assert.Equal("play_card", decision.Action);
        Assert.Equal<int?>(1, decision.CardIndex,
            "the returned first action must belong to the affordable lethal subset, not be the first attack");
        Assert.Equal<int?>(0, decision.TargetIndex);
    }

    private static async Task DeciderKeepsPlannerTargetDespiteOptionOrder()
    {
        // Either enemy is individually killable, but only killing target 1 prevents the 20 HP hit.
        foreach (var targets in new[] { new[] { 0, 1 }, new[] { 1, 0 } })
        {
            var frame = ThreatFrame(targets);
            var (options, verdicts) = JevOptionEnumerator.EnumerateWithVerdicts(frame);
            var plan = CombatPlanner.Choose(frame, EndTurnDominance.Apply(options, verdicts));
            Assert.NotNull(plan.Chosen);
            Assert.Equal<int?>(1, plan.Chosen!.TargetIndex,
                "the concrete fixture's correct planner target is the dangerous attacker");

            var decision = await DecideLocally(frame);
            Assert.Equal("play_card", decision.Action);
            Assert.Equal<int?>(0, decision.CardIndex);
            Assert.Equal<int?>(1, decision.TargetIndex,
                "target option order must not replace the planner's independently verified best action");
        }
    }

    private static async Task OneTargetKillIsNotAllEnemyClear()
    {
        var decision = await DecideLocally(ThreatFrame([0, 1]));
        Assert.False(decision.Reason?.Contains("kills every enemy", StringComparison.OrdinalIgnoreCase) == true,
            "one 1-cost single-target attack with one energy cannot clear two living enemies");
        Assert.Equal("play_card", decision.Action);
        Assert.Equal<int?>(1, decision.TargetIndex,
            "verify the actual action as well as the explanation: remove the 20-damage attacker");
    }

    private static async Task ValidSingleCardLethalRemainsLocal()
    {
        var decision = await DecideLocally(Frame([Attack(0, 1, 10)], [Enemy(0, 10)], energy: 1));
        Assert.Equal("play_card", decision.Action);
        Assert.Equal<int?>(0, decision.CardIndex);
        Assert.Equal<int?>(0, decision.TargetIndex);
    }

    private static string ThreatFrame(int[] targets) => Frame(
        [Attack(0, 1, 6, targets: targets)],
        [Enemy(0, 6, incoming: 1), Enemy(1, 6, incoming: 20)], energy: 1, hp: 10);

    private static async Task<ExecutionDecision> DecideLocally(string frame)
    {
        var decision = await new JevExecutionDecider(new NoNetworkClient(), "unused", compactLocalState: true)
            .DecideAsync(frame, PlayStrategy.Default, CancellationToken.None);
        Assert.Null(decision.Error);
        Assert.False(decision.WaitingForGame);
        Assert.Equal(0, decision.RequestsSpent);
        return decision;
    }

    private static string Frame(
        IEnumerable<JsonObject> hand, IEnumerable<JsonObject> enemies, int energy, int hp = 40)
    {
        var state = new JsonObject
        {
            ["screen"] = "COMBAT",
            ["turn"] = 1,
            ["available_actions"] = new JsonArray("play_card", "end_turn"),
            ["combat"] = new JsonObject
            {
                ["player"] = new JsonObject
                {
                    ["hp"] = $"{hp}/80", ["block"] = 0, ["energy"] = energy, ["powers"] = new JsonArray()
                },
                ["hand"] = new JsonArray(hand.Select(card => (JsonNode)card.DeepClone()).ToArray()),
                ["enemies"] = new JsonArray(enemies.Select(enemy => (JsonNode)enemy.DeepClone()).ToArray())
            }
        };
        return new JsonObject
        {
            ["state"] = state,
            ["available_actions"] = new JsonArray(
                new JsonObject { ["name"] = "play_card", ["requires_index"] = true },
                new JsonObject { ["name"] = "end_turn" })
        }.ToJsonString();
    }

    private static JsonObject Attack(int index, int cost, int damage, bool ignoresBlock = false, int[]? targets = null)
    {
        targets ??= [0];
        return new JsonObject
        {
            ["i"] = index,
            ["card_id"] = "STRIKE_IRONCLAD",
            ["name"] = $"Hit{index}",
            ["line"] = $"Deal {damage} damage.",
            ["energy_cost"] = cost,
            ["costs_x"] = false,
            ["playable"] = true,
            ["targets"] = new JsonArray(targets.Select(target => (JsonNode)JsonValue.Create(target)!).ToArray()),
            ["damage_preview"] = new JsonArray(targets.Select(target => (JsonNode)new JsonObject
            {
                ["enemy_index"] = target, ["per_hit"] = damage, ["hits"] = 1,
                ["total_damage"] = damage, ["ignores_block"] = ignoresBlock
            }).ToArray())
        };
    }

    private static JsonObject Enemy(int index, int hp, int block = 0, int incoming = 9) => new()
    {
        ["i"] = index,
        ["name"] = $"Enemy{index}",
        ["hp"] = $"{hp}/{hp}",
        ["block"] = block,
        ["is_alive"] = true,
        ["powers"] = new JsonArray(),
        ["intents"] = new JsonArray(new JsonObject
        {
            ["intent_type"] = "Attack", ["damage"] = incoming, ["hits"] = 1, ["total_damage"] = incoming
        })
    };

    private sealed class NoNetworkClient : IJevClient
    {
        public Task<string> PingAsync(CancellationToken cancellationToken) =>
            throw new InvalidOperationException("exact-kill regression tests must never contact a model");

        public Task<JevResponse> SystemOneAsync(JevRequest request, CancellationToken cancellationToken) =>
            throw new InvalidOperationException("combat decisions must use the real local planner, not a model response");
    }
}

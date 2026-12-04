using STS2AIAgent.Game;

namespace STS2AIAgent.Tests;

/// <summary>
/// The arithmetic itself: threat, kill options and max block over stated numbers.
/// </summary>
/// <remarks>
/// These are the numbers a play order is judged by, so they are pinned directly rather than through a
/// planner that could hide a wrong total behind a right decision. Every case is a hand-built input:
/// the point is what the arithmetic says about numbers, not what a frame happens to contain.
/// </remarks>
internal static class CombatMathPolicyTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("CombatMathPolicy.UnblockableIgnoresBlock", () => Task.Run(UnblockableIgnoresBlock));
        yield return ("CombatMathPolicy.BlockAbsorbsOnlyBlockable", () => Task.Run(BlockAbsorbsOnlyBlockable));
        yield return ("CombatMathPolicy.KillNeedsThroughBlock", () => Task.Run(KillNeedsThroughBlock));
        yield return ("CombatMathPolicy.PenetratingCardIgnoresBlock", () => Task.Run(PenetratingCardIgnoresBlock));
        yield return ("CombatMathPolicy.StarBudgetLimitsSubset", () => Task.Run(StarBudgetLimitsSubset));
        yield return ("CombatMathPolicy.SelfDamageCanBeLethal", () => Task.Run(SelfDamageCanBeLethal));
        yield return ("CombatMathPolicy.MaxBlockPicksTheCheapestPlan", () => Task.Run(MaxBlockPicksTheCheapestPlan));
    }

    private static CombatMathInput Input(
        int hp = 50, int block = 0, int energy = 3, int selfDamage = 0,
        EnemyMath[]? enemies = null, CardMath[]? hand = null, int stars = 0)
    {
        return new CombatMathInput(hp, block, energy, selfDamage,
            enemies ?? Array.Empty<EnemyMath>(), hand ?? Array.Empty<CardMath>(), Stars: stars);
    }

    private static EnemyMath Enemy(int index, int hp, int block = 0, params IntentMath[] intents) =>
        new(index, hp, block, Alive: hp > 0, Hittable: true, Intents: intents);

    private static CardMath Attack(int index, int cost, int damage, bool ignoresBlock = false, int starCost = 0) =>
        new(index, null, cost, CostsX: false, Playable: true, Block: 0,
            Vs: new[] { new CardVsEnemy(0, damage, ignoresBlock) }, StarCost: starCost);

    private static CardMath BlockCard(int index, int cost, int block) =>
        new(index, null, cost, CostsX: false, Playable: true, Block: block, Vs: Array.Empty<CardVsEnemy>());

    /// <summary>An unblockable 8 is not absorbed by any amount of block.</summary>
    private static void UnblockableIgnoresBlock()
    {
        var threat = CombatMathPolicy.Threat(Input(
            hp: 30, block: 20,
            enemies: new[] { Enemy(0, 40, 0, new IntentMath(8, 1, Unblockable: true)) }));

        Assert.Equal(8, threat.Incoming);
        Assert.Equal(8, threat.IncomingUnblockable);
        Assert.Equal(8, threat.Unblocked);
        Assert.Equal(22, threat.HpAfter);
    }

    /// <summary>Block covers blockable damage first; only the remainder reaches HP.</summary>
    private static void BlockAbsorbsOnlyBlockable()
    {
        var threat = CombatMathPolicy.Threat(Input(
            hp: 30, block: 5,
            enemies: new[] { Enemy(0, 40, 0, new IntentMath(12, 1, Unblockable: false)) }));

        Assert.Equal(7, threat.BlockNeeded);
        Assert.Equal(7, threat.Unblocked);
        Assert.Equal(23, threat.HpAfter);
        Assert.False(threat.Lethal);
    }

    /// <summary>An enemy with 10 HP behind 4 block needs 14 damage to die.</summary>
    private static void KillNeedsThroughBlock()
    {
        var input = Input(
            energy: 3,
            enemies: new[] { Enemy(0, 10, 4) },
            hand: new[] { Attack(0, 1, 9), Attack(1, 1, 5) });
        var options = CombatMathPolicy.KillOptions(input);
        var enemy = options.Single(option => option.EnemyIndex == 0);

        Assert.True(enemy.Killable, "9 + 5 through 4 block is 10 damage on HP, which kills 10 HP");
        Assert.Equal(2, enemy.CardIndices.Count);
    }

    /// <summary>A card whose preview ignores block reaches HP through any block.</summary>
    private static void PenetratingCardIgnoresBlock()
    {
        var input = Input(
            energy: 1,
            enemies: new[] { Enemy(0, 8, 20) },
            hand: new[] { Attack(0, 1, 8, ignoresBlock: true) });
        var enemy = CombatMathPolicy.KillOptions(input).Single(option => option.EnemyIndex == 0);

        Assert.True(enemy.Killable, "8 penetrating damage kills 8 HP behind 20 block");
    }

    /// <summary>A card that costs stars cannot be played without them, however much energy is left.</summary>
    private static void StarBudgetLimitsSubset()
    {
        var input = Input(
            energy: 3, stars: 0,
            enemies: new[] { Enemy(0, 10) },
            hand: new[] { Attack(0, 1, 12, starCost: 2) });
        var enemy = CombatMathPolicy.KillOptions(input).Single(option => option.EnemyIndex == 0);

        Assert.False(enemy.Killable, "a 2-star card with 0 stars is not affordable");
    }

    /// <summary>End-of-turn self damage counts toward the player's death.</summary>
    private static void SelfDamageCanBeLethal()
    {
        var threat = CombatMathPolicy.Threat(Input(
            hp: 5, block: 99, selfDamage: 5,
            enemies: Array.Empty<EnemyMath>()));

        Assert.Equal(5, threat.EndOfTurnSelfDamage);
        Assert.Equal(0, threat.HpAfter);
        Assert.True(threat.Lethal, "5 self damage at 5 HP is lethal even with 99 block");
    }

    /// <summary>
    /// With 1 energy, an 8-for-1 and an 8-for-2 reach the same block; the affordable one is reported.
    /// </summary>
    private static void MaxBlockPicksTheCheapestPlan()
    {
        var input = Input(
            energy: 1,
            hand: new[] { BlockCard(0, 2, 8), BlockCard(1, 1, 8) });
        var plan = CombatMathPolicy.MaxBlock(input);

        Assert.Equal(8, plan.Block);
        Assert.Equal(1, plan.Energy);
        Assert.Equal(1, plan.CardIndices.Count);
        Assert.Equal(1, plan.CardIndices[0]);
    }

    /// <summary>When both fit, the plan buys the most block the energy allows.</summary>
    private static void MaxBlockBuysAllAffordable()
    {
        var input = Input(
            energy: 3,
            hand: new[] { BlockCard(0, 2, 8), BlockCard(1, 1, 8) });
        var plan = CombatMathPolicy.MaxBlock(input);

        Assert.Equal(16, plan.Block);
        Assert.Equal(3, plan.Energy);
    }
}

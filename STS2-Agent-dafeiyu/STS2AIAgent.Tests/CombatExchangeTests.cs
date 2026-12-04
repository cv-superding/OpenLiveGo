using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// The one trade the game is: enemy HP lost against player HP lost.
/// </summary>
/// <remarks>
/// These cases pin the exchange rate rather than any single weight, because the failure they guard
/// against was structural: damage carried several separate bonuses (flat kill, per-damage weight,
/// kill proximity) while block carried one, so on any board that was not already lethal the planner
/// preferred attacking. Measured on the 2026-12-03 live run, which reached floor 11 on 6/87 HP with
/// no defensive turn in the log.
/// </remarks>
internal static class CombatExchangeTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("CombatExchange.BlockOutranksChipDamageWhenHurt", () => Task.Run(BlockOutranksChipDamageWhenHurt));
        yield return ("CombatExchange.KillOutranksBlockWhenLethal", () => Task.Run(KillOutranksBlockWhenLethal));
        yield return ("CombatExchange.BlockStartsBeforeTwoThirdsHp", () => Task.Run(BlockStartsBeforeTwoThirdsHp));
        yield return ("CombatExchange.OverblockIsWaste", () => Task.Run(OverblockIsWaste));
    }

    private static CombatEvaluator.Enemy Enemy(int hp, int incoming, bool buffing = false) =>
        new(hp, hp, 0, incoming, buffing, false, false, 0, 0, 0);

    private static CombatEvaluator.Position Board(int hp, int maxHp, int block, params CombatEvaluator.Enemy[] enemies) =>
        new(hp, maxHp, block, 3, enemies, 0, 0, 0);

    private static CombatEvaluator.PlayEffect Effect(
        int damage = 0, int block = 0, int kills = 0, int targetHpBefore = 0) =>
        new(damage, targetHpBefore, 0, kills, 0, 0, block, 0, 0, 0, 0, 0, 0);

    /// <summary>
    /// At 30/87 against a 30-damage attacker, a Defend that absorbs 5 beats a Strike that deals 6:
    /// the player's HP is the resource that has to last the whole run.
    /// </summary>
    private static void BlockOutranksChipDamageWhenHurt()
    {
        var enemy = Enemy(hp: 60, incoming: 30);
        // The play's own block, and the same board with the play's damage applied.
        var defending = CombatEvaluator.Score(
            Board(30, 87, 5, enemy), Effect(block: 5));
        var attacking = CombatEvaluator.Score(
            Board(30, 87, 0, Enemy(hp: 54, incoming: 30)), Effect(damage: 6, targetHpBefore: 60));

        Assert.True(defending > attacking,
            $"at 30/87 against 30 incoming, blocking must outrank 6 chip damage (block {defending:F1} vs attack {attacking:F1})");
    }

    /// <summary>
    /// A kill is still worth more than any amount of block: it removes the enemy's damage for the
    /// rest of the fight, while block prevents it once.
    /// </summary>
    private static void KillOutranksBlockWhenLethal()
    {
        // The killed enemy is gone from the board the play leaves, so its 30 damage is gone with it.
        var dead = new CombatEvaluator.Enemy(0, 6, 0, 30, false, false, false, 0, 0, 0);
        var killing = CombatEvaluator.Score(Board(20, 87, 0, dead), Effect(damage: 6, kills: 1, targetHpBefore: 6));
        // Blocking leaves it alive and attacking.
        var blocking = CombatEvaluator.Score(Board(20, 87, 20, Enemy(hp: 6, incoming: 30)), Effect(block: 20));

        Assert.True(killing > blocking,
            $"a lethal play must outrank a full block (kill {killing:F1} vs block {blocking:F1})");
    }

    /// <summary>
    /// The defensive premium starts above two thirds of max HP, not at a flat 60: an 87-HP character
    /// was playing the first two thirds of every run as if HP were free.
    /// </summary>
    private static void BlockStartsBeforeTwoThirdsHp()
    {
        // 55/87 is 63% health, below the 70% fraction; 75/87 is 86%, above it.
        var enemy = Enemy(hp: 100, incoming: 40);
        var at55 = CombatEvaluator.Score(Board(55, 87, 5, enemy), Effect(block: 5));
        var at75 = CombatEvaluator.Score(Board(75, 87, 5, enemy), Effect(block: 5));

        Assert.True(at55 > at75,
            $"the same 5 block is worth more at 55/87 than at 75/87 ({at55:F1} vs {at75:F1})");
    }

    /// <summary>Block beyond what is coming is waste, not defence.</summary>
    private static void OverblockIsWaste()
    {
        var enemy = Enemy(hp: 100, incoming: 5);
        var exact = CombatEvaluator.Score(Board(50, 87, 5, enemy), Effect(block: 5));
        var wasted = CombatEvaluator.Score(Board(50, 87, 20, enemy), Effect(block: 20));

        Assert.True(exact > wasted,
            $"20 block against 5 incoming must score below exactly 5 ({exact:F1} vs {wasted:F1})");
    }
}

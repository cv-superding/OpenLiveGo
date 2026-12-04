using STS2AIAgent.Agent;
using STS2AIAgent.Game;

namespace STS2AIAgent.Tests;

/// <summary>
/// The bridge from a compact combat frame to <see cref="CombatMathPolicy"/>.
/// </summary>
/// <remarks>
/// The policy is pure arithmetic over numbers the frame states, so the only thing that can be wrong
/// here is the reading: a field copied from the wrong place, or an absent field turning into a zero.
/// These cases pin the reading against a frame shaped like the one the mod actually emits.
/// </remarks>
internal static class CombatMathAdapterTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("CombatMathAdapter.ReadsThreatAndBlock", () => Task.Run(ReadsThreatAndBlock));
        yield return ("CombatMathAdapter.SplitsUnblockable", () => Task.Run(SplitsUnblockable));
        yield return ("CombatMathAdapter.PerHitTimesHits", () => Task.Run(PerHitTimesHits));
        yield return ("CombatMathAdapter.AbsentPreviewClaimsNoDamage", () => Task.Run(AbsentPreviewClaimsNoDamage));
        yield return ("CombatMathAdapter.DeadEnemyStopsThreatening", () => Task.Run(DeadEnemyStopsThreatening));
    }

    private const string Frame = """
    {
      "combat": {
        "player": { "hp": 40, "block": 5, "energy": 3 },
        "enemies": [
          { "index": 0, "hp": 17, "block": 0, "alive": true, "hittable": true,
            "intents": [ { "total_damage": 10, "hits": 1, "ignores_block": false } ] },
          { "index": 1, "hp": 30, "block": 4, "alive": true, "hittable": true,
            "intents": [ { "total_damage": 6, "hits": 2, "ignores_block": true } ] }
        ],
        "hand": [
          { "index": 0, "cost": 2, "playable": true, "block_preview": 0,
            "damage_preview": [ { "enemy_index": 0, "per_hit": 8, "hits": 1, "total_damage": 8, "ignores_block": false } ] },
          { "index": 1, "cost": 1, "playable": true, "block_preview": 5,
            "damage_preview": [] },
          { "index": 2, "cost": 1, "playable": true, "block_preview": 0 }
        ]
      }
    }
    """;

    /// <summary>
    /// Incoming 16 (10 plus a two-hit intent whose <c>total_damage</c> is the sum over its hits) with 5
    /// block and 6 of it unblockable: 10 blockable needs 5 more, 11 stays unblocked.
    /// </summary>
    private static void ReadsThreatAndBlock()
    {
        var input = CombatMathAdapter.TryRead(Frame);
        Assert.True(input != null, "a combat frame must produce an arithmetic input");
        var threat = CombatMathPolicy.Threat(input!);

        Assert.Equal(16, threat.Incoming);
        Assert.Equal(5, threat.Block);
        Assert.Equal(5, threat.BlockNeeded);
        Assert.Equal(11, threat.Unblocked);
        Assert.Equal(29, threat.HpAfter);
        Assert.False(threat.Lethal);
    }

    /// <summary>The 6 that ignores block stays unblocked even though block covers the other 16.</summary>
    private static void SplitsUnblockable()
    {
        var threat = CombatMathPolicy.Threat(CombatMathAdapter.TryRead(Frame)!);

        Assert.Equal(6, threat.IncomingUnblockable);
        Assert.Equal(11, threat.Unblocked);
    }

    /// <summary>A cell stating per_hit 8 with no total is eight damage, not zero and not eight per hit twice.</summary>
    private static void PerHitTimesHits()
    {
        var input = CombatMathAdapter.TryRead(Frame)!;
        var strike = input.Hand.Single(card => card.Index == 0);

        Assert.Equal(1, strike.Vs.Count);
        Assert.Equal(8, strike.Vs[0].Damage);
    }

    /// <summary>A card with no preview contributes no target cell, so it cannot claim a kill.</summary>
    private static void AbsentPreviewClaimsNoDamage()
    {
        var input = CombatMathAdapter.TryRead(Frame)!;
        var unreadable = input.Hand.Single(card => card.Index == 2);

        Assert.Equal(0, unreadable.Vs.Count);
    }

    /// <summary>An enemy whose hp is zero stops contributing incoming damage.</summary>
    private static void DeadEnemyStopsThreatening()
    {
        var dead = Frame.Replace("\"index\": 1, \"hp\": 30, \"block\": 4, \"alive\": true",
            "\"index\": 1, \"hp\": 0, \"block\": 0, \"alive\": false", StringComparison.Ordinal);
        var threat = CombatMathPolicy.Threat(CombatMathAdapter.TryRead(dead)!);

        Assert.Equal(10, threat.Incoming);
        Assert.Equal(0, threat.IncomingUnblockable);
    }
}

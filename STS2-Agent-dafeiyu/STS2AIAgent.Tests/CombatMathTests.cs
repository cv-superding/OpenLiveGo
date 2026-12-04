using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// Exact arithmetic for the two questions the position scorer can only approximate.
/// </summary>
/// <remarks>
/// The planner compares positions, which is the right shape for choosing between two survivable lines.
/// It is the wrong tool for "is this fight over this turn": a line that clears the board and a line that
/// leaves an enemy on 1 HP can land within the 0.01-per-depth tie-break once the unspent-energy penalty
/// is applied, and the difference between them is the difference between a won fight and another turn
/// of taking hits.
///
/// The numbers come from the game's own <c>damage_preview</c>, so this is not a second reading of the
/// rules text -- it is the tooltip's number.
/// </remarks>
internal static class CombatMathTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("CombatMath.KillableHandKills", () => Task.Run(KillableHandKills));
        yield return ("CombatMath.InsufficientHandDoesNotKill", () => Task.Run(InsufficientHandDoesNotKill));
        yield return ("CombatMath.PreviewBeatsRulesText", () => Task.Run(PreviewBeatsRulesText));
        yield return ("CombatMath.MissingPreviewIsUnknown", () => Task.Run(MissingPreviewIsUnknown));
        yield return ("CombatMath.XCostEatsTheTurn", () => Task.Run(XCostEatsTheTurn));
        yield return ("CombatMath.MaxBlockAddsUp", () => Task.Run(MaxBlockAddsUp));
    }

    /// <summary>Two Strikes for 6 each against an enemy on 10 HP: the hand kills it.</summary>
    private static Task KillableHandKills()
    {
        Assert.Equal(true, CombatMath.CanKillThisTurn(TwoStrikes, 0));
        return Task.CompletedTask;
    }

    /// <summary>One Strike for 6 against 10 HP does not kill, and the answer must say so.</summary>
    private static Task InsufficientHandDoesNotKill()
    {
        Assert.Equal(false, CombatMath.CanKillThisTurn(OneStrike, 0));
        return Task.CompletedTask;
    }

    /// <summary>
    /// The rules text says 6, the preview says 11 because of 5 Strength. The preview is the number that
    /// decides whether the enemy dies, and reading the text instead would call a kill "cannot kill".
    /// </summary>
    private static Task PreviewBeatsRulesText()
    {
        Assert.Equal(true, CombatMath.CanKillThisTurn(BuffedStrike, 0));
        return Task.CompletedTask;
    }

    /// <summary>
    /// A frame with no preview for the target states nothing about the damage, so the answer is null --
    /// "not known" -- and never false. Reading unknown as "cannot kill" is how a lethal turn gets passed.
    /// </summary>
    private static Task MissingPreviewIsUnknown()
    {
        Assert.Null(CombatMath.CanKillThisTurn(NoPreview, 0));
        return Task.CompletedTask;
    }

    /// <summary>
    /// An X-cost card spends all the energy, so it never combines with a card that costs energy. Here
    /// the X card's preview alone is 20 and the enemy has 10, so it kills by itself.
    /// </summary>
    private static Task XCostEatsTheTurn()
    {
        Assert.Equal(true, CombatMath.CanKillThisTurn(XCost, 0));

        // The same hand against an enemy the X card cannot reach: the 1-cost Strike cannot be added to
        // the X card's spend, so this is not a kill.
        Assert.Equal(false, CombatMath.CanKillThisTurn(XCostTooSmall, 0));
        return Task.CompletedTask;
    }

    /// <summary>Three Defends at 5 each with 3 energy buy 15 block, not 15 plus a card it cannot afford.</summary>
    private static Task MaxBlockAddsUp()
    {
        Assert.Equal(15, CombatMath.MaxBlockThisTurn(ThreeDefends));
        return Task.CompletedTask;
    }

    /// <summary>
    /// Builds a combat frame. Concatenation rather than an interpolated raw string: the JSON needs
    /// three closing braces in a row, and inside an interpolated raw string that sequence is ambiguous
    /// with the interpolation delimiter, so the compiler refuses it. Concatenation says exactly what it
    /// means.
    /// </summary>
    private static string Frame(string hand, string enemyHp, int energy = 3) =>
        "{\"state\":{\"screen\":\"COMBAT\",\"turn\":3,"
        + "\"available_actions\":[\"play_card\",\"end_turn\"],"
        + "\"combat\":{\"player\":{\"hp\":\"40/80\",\"block\":0,\"energy\":" + energy + "},"
        + "\"hand\":[" + hand + "],"
        + "\"enemies\":[{\"i\":0,\"hp\":\"" + enemyHp + "\",\"block\":0,\"is_alive\":true,\"powers\":[],"
        + "\"intents\":[{\"intent_type\":\"Attack\",\"damage\":9,\"hits\":1,\"total_damage\":9}]}]}},"
        + "\"available_actions\":[{\"name\":\"play_card\",\"requires_index\":true},{\"name\":\"end_turn\"}]}";

    private static readonly string TwoStrikes = Frame(
        """
        {"i":0,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","energy_cost":1,"playable":true,
         "targets":[0],"damage_preview":[{"enemy_index":0,"per_hit":6,"hits":1,"total_damage":6,"ignores_block":false}]},
        {"i":1,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","energy_cost":1,"playable":true,
         "targets":[0],"damage_preview":[{"enemy_index":0,"per_hit":6,"hits":1,"total_damage":6,"ignores_block":false}]}
        """,
        "10/40");

    private static readonly string OneStrike = Frame(
        """
        {"i":0,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","energy_cost":1,"playable":true,
         "targets":[0],"damage_preview":[{"enemy_index":0,"per_hit":6,"hits":1,"total_damage":6,"ignores_block":false}]}
        """,
        "10/40");

    // The text says 6; the game's preview says 11, because the player has 5 Strength.
    private static readonly string BuffedStrike = Frame(
        """
        {"i":0,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","energy_cost":1,"playable":true,
         "targets":[0],"damage_preview":[{"enemy_index":0,"per_hit":11,"hits":1,"total_damage":11,"ignores_block":false}]}
        """,
        "10/40");

    private static readonly string NoPreview = Frame(
        """
        {"i":0,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","energy_cost":1,"playable":true,
         "targets":[0]}
        """,
        "10/40");

    private static readonly string XCost = Frame(
        """
        {"i":0,"card_id":"WHIRLWIND","line":"旋风斩 [X费]：对所有敌人造成5点伤害，X次。","energy_cost":0,"costs_x":true,
         "playable":true,"targets":[0],"damage_preview":[{"enemy_index":0,"per_hit":5,"hits":4,"total_damage":20,"ignores_block":false}]}
        """,
        "10/40");

    private static readonly string XCostTooSmall = Frame(
        """
        {"i":0,"card_id":"WHIRLWIND","line":"旋风斩 [X费]：对所有敌人造成5点伤害，X次。","energy_cost":0,"costs_x":true,
         "playable":true,"targets":[0],"damage_preview":[{"enemy_index":0,"per_hit":5,"hits":2,"total_damage":10,"ignores_block":false}]},
        {"i":1,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","energy_cost":1,"playable":true,
         "targets":[0],"damage_preview":[{"enemy_index":0,"per_hit":6,"hits":1,"total_damage":6,"ignores_block":false}]}
        """,
        "20/40");

    private static readonly string ThreeDefends = Frame(
        """
        {"i":0,"card_id":"DEFEND_IRONCLAD","line":"防御 [1费]：获得5点格挡。","energy_cost":1,"playable":true,
         "targets":[],"damage_preview":[]},
        {"i":1,"card_id":"DEFEND_IRONCLAD","line":"防御 [1费]：获得5点格挡。","energy_cost":1,"playable":true,
         "targets":[],"damage_preview":[]},
        {"i":2,"card_id":"DEFEND_IRONCLAD","line":"防御 [1费]：获得5点格挡。","energy_cost":1,"playable":true,
         "targets":[],"damage_preview":[]}
        """,
        "40/40");
}

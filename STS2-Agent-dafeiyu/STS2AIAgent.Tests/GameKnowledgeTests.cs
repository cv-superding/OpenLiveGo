using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// The frame's ids must resolve to what the game actually does, not to a guess.
/// </summary>
/// <remarks>
/// "The model does not know the rules so it guesses" was literal. The repository ships
/// <c>docs/game-knowledge/</c> -- 259 powers with their stack type and hook effect, 123 monsters with
/// every move's damage and powers -- and the mod embedded none of it. The 2026-12-03 run saw a frame
/// saying <c>"powers":["SLOW_POWER 1 [debuff]","STRENGTH_POWER 10"]</c> and had to infer from the names
/// alone that Slow is a debuff which raises damage taken and that 10 Strength is +10 damage a hit.
///
/// The index is 300 KB and a prompt is not, so the lookup is by id and only for what is on the frame.
/// </remarks>
internal static class GameKnowledgeTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("Knowledge.ResolvesTheFrameIds", () => Task.Run(ResolvesTheFrameIds));
        yield return ("Knowledge.ReadsStrengthAsDamage", () => Task.Run(ReadsStrengthAsDamage));
        yield return ("Knowledge.ResolvesTheMonsterMoves", () => Task.Run(ResolvesTheMonsterMoves));
        yield return ("Knowledge.EmptyFrameAddsNothing", () => Task.Run(EmptyFrameAddsNothing));
        yield return ("Knowledge.UnknownIdAddsNothing", () => Task.Run(UnknownIdAddsNothing));
        yield return ("Knowledge.NonCombatAddsNothing", () => Task.Run(NonCombatAddsNothing));
    }

    /// <summary>
    /// The exact frame that reported the problem: the Bygone Effigy carrying Slow 1 and Strength 10.
    /// Both powers and the monster's own moves must resolve.
    /// </summary>
    private static Task ResolvesTheFrameIds()
    {
        var text = GameKnowledge.Describe(Effigy);

        Assert.True(text.Contains("SLOW_POWER", StringComparison.Ordinal), "the power must be looked up");
        Assert.True(text.Contains("STRENGTH_POWER", StringComparison.Ordinal));
        Assert.True(text.Contains("BYGONE_EFFIGY", StringComparison.Ordinal), "the monster must be looked up");
        Assert.True(text.Length <= GameKnowledge.MaxInjectedCharacters * 4,
            $"a single-enemy frame must not flood the prompt (got {text.Length} chars)");
        return Task.CompletedTask;
    }

    /// <summary>Strength is +1 damage per stack, which is the number the model needed.</summary>
    private static Task ReadsStrengthAsDamage()
    {
        var text = GameKnowledge.Describe(Effigy);
        var line = text.Split('\n').First(line => line.Contains("STRENGTH_POWER", StringComparison.Ordinal));

        Assert.True(line.Contains("ModifyDamageAdditive", StringComparison.Ordinal)
                || line.Contains("Amount", StringComparison.Ordinal),
            $"the strength row must state what the stack does, got: {line}");
        return Task.CompletedTask;
    }

    /// <summary>
    /// The monster row carries its moves with their damage, which is how the model can tell a 23-damage
    /// turn from a buff turn.
    /// </summary>
    private static Task ResolvesTheMonsterMoves()
    {
        var text = GameKnowledge.Describe(Effigy);
        var line = text.Split('\n').First(line => line.Contains("BYGONE_EFFIGY", StringComparison.Ordinal));

        Assert.True(line.Contains("SLASHES_MOVE", StringComparison.Ordinal),
            $"the monster row must name its moves, got: {line}");
        Assert.True(line.Contains("15", StringComparison.Ordinal),
            "the move's damage is the point of the lookup");
        return Task.CompletedTask;
    }

    /// <summary>A combat frame with no indexed ids adds nothing, rather than a bare heading.</summary>
    private static Task EmptyFrameAddsNothing()
    {
        Assert.Equal(string.Empty, GameKnowledge.Describe(EmptyCombat));
        return Task.CompletedTask;
    }

    /// <summary>
    /// An id the index does not carry is left out. An invented mechanic is worse than a missing one.
    /// </summary>
    private static Task UnknownIdAddsNothing()
    {
        var text = GameKnowledge.Describe(UnknownCombat);

        Assert.Equal(string.Empty, text);
        return Task.CompletedTask;
    }

    /// <summary>The lookup is a combat mechanic; a shop frame has no combat block to read.</summary>
    private static Task NonCombatAddsNothing()
    {
        Assert.Equal(string.Empty, GameKnowledge.Describe(Shop));
        Assert.Equal(string.Empty, GameKnowledge.Describe(null));
        Assert.Equal(string.Empty, GameKnowledge.Describe("{not json"));
        return Task.CompletedTask;
    }

    // The reported frame: the Bygone Effigy, 8/127, carrying Slow 1 and Strength 10, hitting for 23.
    private const string Effigy = """
        {"state":{"screen":"COMBAT","turn":9,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"3/80","block":0,"energy":3,"powers":[]},
            "hand":[],
            "enemies":[{"i":0,"enemy_id":"BYGONE_EFFIGY","name":"旧日雕像","hp":"8/127","block":0,
              "powers":["SLOW_POWER 1 [debuff]","STRENGTH_POWER 10"],
              "intents":[{"intent_type":"Attack","damage":23,"hits":1,"total_damage":23}],"alive":true}]}}}
        """;

    private const string EmptyCombat = """
        {"state":{"screen":"COMBAT","combat":{"player":{"hp":"30/80","powers":[]},"hand":[],
          "enemies":[{"i":0,"enemy_id":"NOT_A_REAL_ENEMY","hp":"9/9","alive":true,"powers":["NOT_A_REAL_POWER 1"],
            "intents":[{"intent_type":"Attack","damage":3,"hits":1,"total_damage":3}]}]}}}
        """;

    private const string UnknownCombat = """
        {"state":{"screen":"COMBAT","combat":{"player":{"hp":"30/80","powers":[]},"hand":[],
          "enemies":[{"i":0,"enemy_id":"NOT_A_REAL_ENEMY","hp":"9/9","alive":true,"powers":[],
            "intents":[{"intent_type":"Attack","damage":3,"hits":1,"total_damage":3}]}]}}}
        """;

    private const string Shop = """
        {"state":{"screen":"SHOP","run":{"gold":27},"shop":{"open":true,"cards":[],"relics":[],"potions":[]}}}
        """;
}

using System.Text.Json;
using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// The map frame the run parked on, taken verbatim from the live game on 2026-12-04.
/// </summary>
/// <remarks>
/// This is a regression fixture, not a reconstruction: the run sat on this exact frame for minutes
/// while auto-play reported <c>running</c>, and the decision log's last entry was
/// <c>collect_rewards_and_proceed</c> -- nothing ever took the map node. The frame has one reachable
/// node, so the single-path rule is exactly the rule that should have fired.
/// </remarks>
internal static class MapStallRegressionTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("Map.SingleReachableNodeIsTaken", () => Task.Run(SingleReachableNodeIsTaken));
        yield return ("Map.LocalVoteStandsDown", () => Task.Run(LocalVoteStandsDown));
        yield return ("Map.TwoNodesIsADecision", () => Task.Run(TwoNodesIsADecision));
        yield return ("Map.NullTurnIsNotANumber", () => Task.Run(NullTurnIsNotANumber));
    }

    /// <summary>The live frame, compacted to the fields the policy reads.</summary>
    private const string LiveFrame = """
    {"screen":"MAP","in_combat":false,"run_id":"N086QZWQ3XAL","floor":22,
     "available_actions":["save_and_quit","choose_map_node","discard_potion"],
     "map":{"current":"4,2","local_vote":null,"boss_node":"15,3","second_boss_node":null,
       "nodes":[{"coord":"4,2","node_type":"Monster","visited":true,"children":["5,3"]},
                {"coord":"5,3","node_type":"Monster","visited":false,"children":["6,2","6,4"]}],
       "votes":[],
       "options":[{"i":0,"line":"Monster (5,3)"}]}}
    """;

    private static void SingleReachableNodeIsTaken()
    {
        var decision = AutopilotPolicy.Decide(LiveFrame, nonCombatOnlyEnabled: false, playerInstructionQueued: false);
        Assert.True(decision.ShouldAct, "a map with one reachable node has no decision in it");
        Assert.Equal("choose_map_node", decision.Action!);
        Assert.Equal(0, decision.OptionIndex);
        Assert.Equal("map_single_path", decision.RuleId);
    }

    private static void LocalVoteStandsDown()
    {
        // In co-op the host's vote is the human's choice; the companion must not overwrite it.
        const string voted = """
        {"screen":"MAP","in_combat":false,"available_actions":["choose_map_node"],
         "map":{"votes":[{"player_id":"1","local":true,"coord":"5,3"}],
                "options":[{"i":0,"line":"Monster (5,3)"}]}}
        """;
        var decision = AutopilotPolicy.Decide(voted, false, false);
        Assert.False(decision.ShouldAct, "a local vote must stand down");
    }

    /// <summary>
    /// A map frame states `"turn": null`, and reading it as a number used to throw out of the act
    /// path -- see the remark on AgentLoop.ReadInt(JsonElement, string).
    /// </summary>
    /// <remarks>
    /// This is the whole stall: the policy built `choose_map_node index=0` correctly, the projection
    /// that narrates the move threw on the null turn, the throw came back as a rejected action, and
    /// the autopilot then remembered the frame fingerprint and never offered it again. The test pins
    /// the read, because a policy that decides correctly and a projection that throws produce the
    /// same visible result: nothing happens.
    /// </remarks>
    private static void NullTurnIsNotANumber()
    {
        // Same shape as the live frame: a screen that is not combat still carries the field.
        var read = typeof(AutopilotPolicy).Assembly
            .GetType("STS2AIAgent.Agent.AgentLoop")!
            .GetMethod("ReadInt", System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Static,
                null, new[] { typeof(JsonElement), typeof(string) }, null);
        Assert.True(read != null, "the narration projection must keep its snapshot number reader");
        using var frame = JsonDocument.Parse("""{"screen":"MAP","turn":null}""");
        var result = read!.Invoke(null, new object[] { frame.RootElement, "turn" });
        Assert.True(result == null, $"a null turn must read as absent, not throw; got {result}");
    }

    private static void TwoNodesIsADecision()
    {
        const string two = """
        {"screen":"MAP","in_combat":false,"available_actions":["choose_map_node"],
         "map":{"votes":[],"options":[{"i":0,"line":"Monster (5,3)"},{"i":1,"line":"Elite (5,5)"}]}}
        """;
        var decision = AutopilotPolicy.Decide(two, false, false);
        Assert.False(decision.ShouldAct, "two nodes is a real route choice, not a forced step");
    }
}

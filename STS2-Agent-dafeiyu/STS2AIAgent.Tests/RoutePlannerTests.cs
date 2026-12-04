using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// The route is arithmetic on health, gold and node types, and nothing in this build made it.
/// </summary>
/// <remarks>
/// The 2026-12-03 run is the evidence. The agent entered the Bygone Effigy -- 127 HP, +10 Strength,
/// 23 damage a turn -- at 16/80, lost 0/80 to 8/127, and the screenshot reporting it shows three
/// potions still in the belt. <c>AutopilotPolicy</c> only takes the sole option on a single-path map,
/// so every real route decision went to the model, which was given the graph and no rule about it.
///
/// The rules below are the ones <c>references/strategy.md</c> already states, made executable so the
/// decision costs no model request.
/// </remarks>
internal static class RoutePlannerTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("Route.TakesTheEliteWhenHealthy", () => Task.Run(TakesTheEliteWhenHealthy));
        yield return ("Route.AvoidsTheEliteWhenHurt", () => Task.Run(AvoidsTheEliteWhenHurt));
        yield return ("Route.RestsBeforeTheBoss", () => Task.Run(RestsBeforeTheBoss));
        yield return ("Route.ShopIsWorthItOnlyWithGold", () => Task.Run(ShopIsWorthItOnlyWithGold));
        yield return ("Route.SinglePathIsNotItsDecision", () => Task.Run(SinglePathIsNotItsDecision));
        yield return ("Route.UnreadableMapAbstains", () => Task.Run(UnreadableMapAbstains));
    }

    /// <summary>At 72/80 an Elite pays a relic and more gold than a normal fight, so take it.</summary>
    private static Task TakesTheEliteWhenHealthy()
    {
        var pick = Choose(HealthySplit);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("choose_map_node:1", pick.Chosen!.Id);
        Assert.Contains("Elite", pick.Reason);
        return Task.CompletedTask;
    }

    /// <summary>
    /// At 16/80 the Elite is the fight that killed the run. The Rest is the answer.
    /// </summary>
    private static Task AvoidsTheEliteWhenHurt()
    {
        var pick = Choose(HurtSplit);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("choose_map_node:0", pick.Chosen!.Id);
        Assert.True(!pick.Reason.Contains("take the Elite", StringComparison.Ordinal),
            $"at 16/80 the Elite must not be taken, got: {pick.Reason}");
        return Task.CompletedTask;
    }

    /// <summary>
    /// A Rest in the last row before the boss outranks one earlier, because only the late heal can be
    /// spent on the boss.
    /// </summary>
    private static Task RestsBeforeTheBoss()
    {
        var pick = Choose(TwoRests);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("choose_map_node:1", pick.Chosen!.Id);
        Assert.Contains("before the boss", pick.Reason);
        return Task.CompletedTask;
    }

    /// <summary>
    /// A shop with 60 gold is a screen to walk past; with 300 it sells the removal the deck wants.
    /// </summary>
    private static Task ShopIsWorthItOnlyWithGold()
    {
        var rich = Choose(ShopOrFight.Replace("\"gold\":60", "\"gold\":300", StringComparison.Ordinal));
        var poor = Choose(ShopOrFight);

        Assert.NotNull(rich.Chosen);
        Assert.Equal("choose_map_node:1", rich.Chosen!.Id);
        Assert.NotNull(poor.Chosen);
        Assert.Equal("choose_map_node:0", poor.Chosen!.Id);
        return Task.CompletedTask;
    }

    /// <summary>One option is not a decision; the autopilot takes it without a request.</summary>
    private static Task SinglePathIsNotItsDecision()
    {
        var pick = Choose(SinglePath);

        Assert.Null(pick.Chosen);
        return Task.CompletedTask;
    }

    /// <summary>A map whose options carry no coordinates is left to the model.</summary>
    private static Task UnreadableMapAbstains()
    {
        var pick = Choose(NoGraph);

        Assert.Null(pick.Chosen);
        return Task.CompletedTask;
    }

    private static RoutePlanner.Pick Choose(string frame) =>
        RoutePlanner.Choose(frame, JevOptionEnumerator.Enumerate(frame));

    // 72/80 with an Elite and a normal fight on offer.
    private const string HealthySplit = """
        {"state":{"screen":"MAP","run":{"hp":"72/80","gold":120},
          "map":{"current":"3,1","boss_node":"14,3","options":[
            {"i":0,"line":"Monster (4,0)"},
            {"i":1,"line":"Elite (4,1)"}],
            "nodes":[
              {"coord":"4,0","node_type":"Monster","children":["5,0"],"visited":false},
              {"coord":"4,1","node_type":"Elite","children":["5,0"],"visited":false}]}},
         "available_actions":["choose_map_node"]}
        """;

    // The reported situation: 16/80, a Rest beside an Elite.
    private const string HurtSplit = """
        {"state":{"screen":"MAP","run":{"hp":"16/80","gold":120},
          "map":{"current":"3,1","boss_node":"14,3","options":[
            {"i":0,"line":"Rest (4,0)"},
            {"i":1,"line":"Elite (4,1)"}],
            "nodes":[
              {"coord":"4,0","node_type":"Rest","children":["5,0"],"visited":false},
              {"coord":"4,1","node_type":"Elite","children":["5,0"],"visited":false}]}},
         "available_actions":["choose_map_node"]}
        """;

    // Two rests, one in row 12 (one row before the boss in row 13) and one in row 6.
    private const string TwoRests = """
        {"state":{"screen":"MAP","run":{"hp":"40/80","gold":120},
          "map":{"current":"5,1","boss_node":"13,3","options":[
            {"i":0,"line":"Rest (6,0)"},
            {"i":1,"line":"Rest (12,1)"}],
            "nodes":[
              {"coord":"6,0","node_type":"Rest","children":["7,0"],"visited":false},
              {"coord":"12,1","node_type":"Rest","children":["13,3"],"visited":false}]}},
         "available_actions":["choose_map_node"]}
        """;

    private const string ShopOrFight = """
        {"state":{"screen":"MAP","run":{"hp":"60/80","gold":60},
          "map":{"current":"3,1","boss_node":"14,3","options":[
            {"i":0,"line":"Monster (4,0)"},
            {"i":1,"line":"Shop (4,1)"}],
            "nodes":[
              {"coord":"4,0","node_type":"Monster","children":["5,0"],"visited":false},
              {"coord":"4,1","node_type":"Shop","children":["5,0"],"visited":false}]}},
         "available_actions":["choose_map_node"]}
        """;

    private const string SinglePath = """
        {"state":{"screen":"MAP","run":{"hp":"60/80","gold":60},
          "map":{"current":"3,1","boss_node":"14,3","options":[{"i":0,"line":"Monster (4,0)"}],
            "nodes":[{"coord":"4,0","node_type":"Monster","children":["5,0"],"visited":false}]}},
         "available_actions":["choose_map_node"]}
        """;

    // Options with no coordinates and no graph: nothing here can be scored.
    private const string NoGraph = """
        {"state":{"screen":"MAP","run":{"hp":"60/80","gold":60},
          "map":{"options":[{"i":0,"line":"a"},{"i":1,"line":"b"}]}},
         "available_actions":["choose_map_node"]}
        """;
}

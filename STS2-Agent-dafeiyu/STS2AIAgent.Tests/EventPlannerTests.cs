using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// An event option is a trade-off only when the frame states one.
/// </summary>
/// <remarks>
/// Events were the largest remaining request sink once combat went free: ten of the twenty model
/// requests on the 2026-12-03 run were <c>choose_event_option</c>, and the model's own reasoning shows
/// what it was doing with them -- "I don't know the Torus card. Let's try searching? No search tool."
/// It was reading option text and guessing at consequences the frame does not spell out.
///
/// The rule is narrow on purpose. A single option, a list of plain leaves, or a list with one non-fatal
/// choice is settled by the frame. An option that costs HP for a card is not: the event index carries a
/// risk grade per EVENT, not per option, so pricing one option against another from it would be
/// answering a different question.
/// </remarks>
internal static class EventPlannerTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("Event.TakesTheSingleOption", () => Task.Run(TakesTheSingleOption));
        yield return ("Event.NeverTakesTheKillingOption", () => Task.Run(NeverTakesTheKillingOption));
        yield return ("Event.TakesTheOnlySafeOption", () => Task.Run(TakesTheOnlySafeOption));
        yield return ("Event.LeavesWhenEveryOptionLeaves", () => Task.Run(LeavesWhenEveryOptionLeaves));
        yield return ("Event.LeavesARealTradeOffToTheModel", () => Task.Run(LeavesARealTradeOffToTheModel));
        yield return ("Event.AllLockedAbstains", () => Task.Run(AllLockedAbstains));
    }

    /// <summary>A list of one has no trade-off in it.</summary>
    private static Task TakesTheSingleOption()
    {
        var pick = Choose(SingleOption);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("choose_event_option:0", pick.Chosen!.Id);
        return Task.CompletedTask;
    }

    /// <summary>
    /// The game marks an option that kills the player. Nothing on the screen outranks that mark, and it
    /// holds even when the fatal option is the only one.
    /// </summary>
    private static Task NeverTakesTheKillingOption()
    {
        var pick = Choose(OnlyFatal);

        Assert.Null(pick.Chosen);
        return Task.CompletedTask;
    }

    /// <summary>One safe option beside a fatal one: the safe one is forced, so it is taken.</summary>
    private static Task TakesTheOnlySafeOption()
    {
        var pick = Choose(FatalBesideSafe);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("choose_event_option:1", pick.Chosen!.Id);
        return Task.CompletedTask;
    }

    /// <summary>
    /// Several options that all just leave the event are the same answer, so the first is taken rather
    /// than paid for.
    /// </summary>
    private static Task LeavesWhenEveryOptionLeaves()
    {
        var pick = Choose(AllLeaves);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("choose_event_option:0", pick.Chosen!.Id);
        return Task.CompletedTask;
    }

    /// <summary>
    /// Two real options, neither marked fatal: one costs 14 HP for a relic, the other takes a card.
    /// That is a trade-off and the frame does not price it.
    /// </summary>
    private static Task LeavesARealTradeOffToTheModel()
    {
        var pick = Choose(RealTradeOff);

        Assert.Null(pick.Chosen);
        return Task.CompletedTask;
    }

    /// <summary>A locked option is not a choice, and a screen with nothing else has none to make.</summary>
    private static Task AllLockedAbstains()
    {
        var pick = Choose(AllLocked);

        Assert.Null(pick.Chosen);
        return Task.CompletedTask;
    }

    private static EventPlanner.Pick Choose(string frame) =>
        EventPlanner.Choose(frame, JevOptionEnumerator.Enumerate(frame));

    private const string SingleOption = """
        {"state":{"screen":"EVENT","run":{"hp":"60/80"},
          "event":{"id":"TORUS","title":"圆环","finished":false,
            "options":[{"i":0,"line":"继续","locked":false,"proceed":true,"kill":false}]}},
         "available_actions":["choose_event_option"]}
        """;

    private const string OnlyFatal = """
        {"state":{"screen":"EVENT","run":{"hp":"4/80"},
          "event":{"id":"ABYSSAL_BATHS","title":"深渊浴场","finished":false,
            "options":[{"i":0,"line":"跳进去","locked":false,"proceed":false,"kill":true}]}},
         "available_actions":["choose_event_option"]}
        """;

    private const string FatalBesideSafe = """
        {"state":{"screen":"EVENT","run":{"hp":"4/80"},
          "event":{"id":"ABYSSAL_BATHS","title":"深渊浴场","finished":false,
            "options":[
              {"i":0,"line":"跳进去","locked":false,"proceed":false,"kill":true},
              {"i":1,"line":"离开","locked":false,"proceed":true,"kill":false}]}},
         "available_actions":["choose_event_option"]}
        """;

    private const string AllLeaves = """
        {"state":{"screen":"EVENT","run":{"hp":"60/80"},
          "event":{"id":"DONE","title":"结束","finished":false,
            "options":[
              {"i":0,"line":"离开","locked":false,"proceed":true,"kill":false},
              {"i":1,"line":"走开","locked":false,"proceed":true,"kill":false}]}},
         "available_actions":["choose_event_option"]}
        """;

    // The reported frame: "Option 1 costs 14 HP for a relic that gives +Max HP at each combat".
    private const string RealTradeOff = """
        {"state":{"screen":"EVENT","run":{"hp":"60/80"},
          "event":{"id":"GRAVE_OF_THE_FORGOTTEN","title":"被遗忘者的墓","finished":false,
            "options":[
              {"i":0,"line":"支付14点生命，获得一件遗物","locked":false,"proceed":false,"kill":false},
              {"i":1,"line":"获得一张牌","locked":false,"proceed":false,"kill":false}]}},
         "available_actions":["choose_event_option"]}
        """;

    private const string AllLocked = """
        {"state":{"screen":"EVENT","run":{"hp":"60/80"},
          "event":{"id":"LOCKED","title":"锁住","finished":false,
            "options":[
              {"i":0,"line":"需要金币","locked":true,"proceed":false,"kill":false},
              {"i":1,"line":"需要遗物","locked":true,"proceed":false,"kill":false}]}},
         "available_actions":["choose_event_option"]}
        """;
}

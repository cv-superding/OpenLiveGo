using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// A campfire must be spent on the run's needs, not left to a model that cannot read the frame.
/// </summary>
/// <remarks>
/// The rest site offers the same small menu every time, and the choice between its options is
/// arithmetic: how much HP is missing, and whether the deck still has something to upgrade. The
/// 2026-12-03 run skipped shops the same way -- it entered one holding 59 gold and answered
/// <c>proceed</c> at 0.30 confidence -- which is what a model that ranks option TEXT rather than the
/// frame's numbers does with a menu.
/// </remarks>
internal static class RestPlannerTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("RestPlanner.RestsWhenWounded", () => Task.Run(RestsWhenWounded));
        yield return ("RestPlanner.SmithsAtFullHp", () => Task.Run(SmithsAtFullHp));
        yield return ("RestPlanner.SmithsWhenNearlyFull", () => Task.Run(SmithsWhenNearlyFull));
        yield return ("RestPlanner.DigsOverRestingFull", () => Task.Run(DigsOverRestingFull));
        yield return ("RestPlanner.SkipsDisabledOption", () => Task.Run(SkipsDisabledOption));
        yield return ("RestPlanner.NotARestAbstains", () => Task.Run(NotARestAbstains));
    }

    /// <summary>A badly wounded run rests: the heal is what keeps it alive to the next fight.</summary>
    private static Task RestsWhenWounded()
    {
        var pick = Choose(WoundedRest);

        Assert.NotNull(pick.Chosen);
        Assert.Equal(0, pick.Chosen!.OptionIndex);
        return Task.CompletedTask;
    }

    /// <summary>At full HP a rest heals nothing, so the smith is the only option that does anything.</summary>
    private static Task SmithsAtFullHp()
    {
        var pick = Choose(FullHpRest);

        Assert.NotNull(pick.Chosen);
        Assert.Equal(1, pick.Chosen!.OptionIndex);
        return Task.CompletedTask;
    }

    /// <summary>
    /// 74/80 is above the rest threshold, so the campfire goes to the deck. A heal there tops off a
    /// scratch; an upgrade pays out in every later fight.
    /// </summary>
    private static Task SmithsWhenNearlyFull()
    {
        var pick = Choose(NearlyFullRest);

        Assert.NotNull(pick.Chosen);
        Assert.Equal(1, pick.Chosen!.OptionIndex);
        return Task.CompletedTask;
    }

    /// <summary>With no smith on offer, dig is the permanent gain and beats a heal that is not needed.</summary>
    private static Task DigsOverRestingFull()
    {
        var pick = Choose(DigRest);

        Assert.NotNull(pick.Chosen);
        Assert.Equal(1, pick.Chosen!.OptionIndex);
        return Task.CompletedTask;
    }

    /// <summary>
    /// A disabled option cannot be chosen, so a wounded run with a locked rest must not pick it --
    /// even though resting is what the policy would prefer.
    /// </summary>
    private static Task SkipsDisabledOption()
    {
        var pick = Choose(LockedRest);

        Assert.True(pick.Chosen == null || pick.Chosen!.OptionIndex != 0,
            $"a disabled rest option must never be chosen: {pick.Chosen?.Id}");
        return Task.CompletedTask;
    }

    /// <summary>A combat frame is not a campfire and the planner must not answer for it.</summary>
    private static Task NotARestAbstains()
    {
        var pick = Choose(Combat);

        Assert.Null(pick.Chosen);
        return Task.CompletedTask;
    }

    private static RestPlanner.Pick Choose(string frame)
    {
        var options = JevOptionEnumerator.Enumerate(frame);
        return RestPlanner.Choose(frame, options);
    }

    // Wounded: 30/80 is well under the rest threshold, so rest (index 0) wins over smith (index 1).
    private const string WoundedRest = """
        {"state":{"screen":"REST","run":{"current_hp":30,"max_hp":80,"floor":6},
          "rest":{"options":[
            {"index":0,"option_id":"REST","title":"休息","description":"恢复生命。","is_enabled":true},
            {"index":1,"option_id":"SMITH","title":"锻造","description":"升级一张牌。","is_enabled":true}]}},
         "available_actions":["choose_rest_option","save_and_quit"]}
        """;

    // Full HP: a rest heals nothing at all, so the smith is the only useful option.
    private const string FullHpRest = """
        {"state":{"screen":"REST","run":{"current_hp":80,"max_hp":80,"floor":6},
          "rest":{"options":[
            {"index":0,"option_id":"REST","title":"休息","description":"恢复生命。","is_enabled":true},
            {"index":1,"option_id":"SMITH","title":"锻造","description":"升级一张牌。","is_enabled":true}]}},
         "available_actions":["choose_rest_option","save_and_quit"]}
        """;

    // 74/80: above the threshold, so the campfire goes to the deck.
    private const string NearlyFullRest = """
        {"state":{"screen":"REST","run":{"current_hp":74,"max_hp":80,"floor":6},
          "rest":{"options":[
            {"index":0,"option_id":"REST","title":"休息","description":"恢复生命。","is_enabled":true},
            {"index":1,"option_id":"SMITH","title":"锻造","description":"升级一张牌。","is_enabled":true}]}},
         "available_actions":["choose_rest_option","save_and_quit"]}
        """;

    // No smith offered; dig is the permanent gain.
    private const string DigRest = """
        {"state":{"screen":"REST","run":{"current_hp":80,"max_hp":80,"floor":6},
          "rest":{"options":[
            {"index":0,"option_id":"REST","title":"休息","description":"恢复生命。","is_enabled":true},
            {"index":1,"option_id":"DIG","title":"挖掘","description":"获得一件遗物。","is_enabled":true}]}},
         "available_actions":["choose_rest_option","save_and_quit"]}
        """;

    // The rest is disabled, so the wounded run still cannot pick it.
    private const string LockedRest = """
        {"state":{"screen":"REST","run":{"current_hp":20,"max_hp":80,"floor":6},
          "rest":{"options":[
            {"index":0,"option_id":"REST","title":"休息","description":"恢复生命。","is_enabled":false},
            {"index":1,"option_id":"SMITH","title":"锻造","description":"升级一张牌。","is_enabled":true}]}},
         "available_actions":["choose_rest_option","save_and_quit"]}
        """;

    private const string Combat = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"60/80","block":0,"energy":3},
            "hand":[{"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[{"i":0,"hp":"20/30","block":0,"is_alive":true,"powers":[],
              "intents":[{"intent_type":"Attack","damage":6,"hits":1,"total_damage":6}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;
}

using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// A potion must be spent on the turn that would otherwise kill the player.
/// </summary>
/// <remarks>
/// Ported from the shape of <c>HZhangM/The-Spire-Agent</c> <c>scripts/default_strategy.lua</c>, whose
/// first phase is exactly this: "if incoming &gt; p.hp + p.block", use a healing potion. That script is
/// cruder than this build's combat scoring everywhere else -- it plays any Attack at the lowest-HP
/// enemy -- but it does spend potions, and this build did not: <c>CombatPlanner</c> only considered
/// <c>play_card</c>, so the 2026-12-03 run carried an Explosive Ampoule through six floors and never
/// used it.
/// </remarks>
internal static class PotionRescueTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("PotionRescue.HealsThroughLethal", () => Task.Run(HealsThroughLethal));
        yield return ("PotionRescue.BlocksThroughLethal", () => Task.Run(BlocksThroughLethal));
        yield return ("PotionRescue.LeavesTurnToCardsWhenSurvivable", () => Task.Run(LeavesTurnToCardsWhenSurvivable));
        yield return ("PotionRescue.RefusesPartialHeal", () => Task.Run(RefusesPartialHeal));
        yield return ("PotionRescue.RefusesUnreadablePotion", () => Task.Run(RefusesUnreadablePotion));
        yield return ("PotionRescue.AbstainsOnHiddenIntent", () => Task.Run(AbstainsOnHiddenIntent));
    }

    /// <summary>A heal that covers the gap is the answer to a lethal turn.</summary>
    private static Task HealsThroughLethal()
    {
        var pick = Choose(LethalWithHeal);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("use_potion", pick.Chosen!.Action);
        Assert.Equal(0, pick.Chosen!.OptionIndex);
        return Task.CompletedTask;
    }

    /// <summary>Block closes the gap too, so a block potion is spent on the same turn.</summary>
    private static Task BlocksThroughLethal()
    {
        var pick = Choose(LethalWithBlock);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("use_potion", pick.Chosen!.Action);
        return Task.CompletedTask;
    }

    /// <summary>
    /// A survivable turn is the cards' business. Spending a potion there wastes it on a fight that was
    /// never in doubt, which is the failure mode a blanket "use potions" rule would create.
    /// </summary>
    private static Task LeavesTurnToCardsWhenSurvivable()
    {
        var pick = Choose(Survivable);

        Assert.Null(pick.Chosen);
        return Task.CompletedTask;
    }

    /// <summary>
    /// A heal smaller than the gap still dies, so spending it trades the potion for nothing.
    /// </summary>
    private static Task RefusesPartialHeal()
    {
        var pick = Choose(PartialHeal);

        Assert.Null(pick.Chosen);
        return Task.CompletedTask;
    }

    /// <summary>A potion whose numbers this build cannot read is not evidence of a rescue.</summary>
    private static Task RefusesUnreadablePotion()
    {
        var pick = Choose(UnreadablePotion);

        Assert.Null(pick.Chosen);
        return Task.CompletedTask;
    }

    /// <summary>
    /// An intent that could be an attack makes the incoming total an undercount, and an undercount
    /// would spend a potion on a turn that did not need it.
    /// </summary>
    private static Task AbstainsOnHiddenIntent()
    {
        var pick = Choose(HiddenIntent);

        Assert.Null(pick.Chosen);
        return Task.CompletedTask;
    }

    private static PotionRescue.Pick Choose(string frame)
    {
        var options = JevOptionEnumerator.Enumerate(frame);
        return PotionRescue.Choose(frame, options);
    }

    // 8 HP, 20 incoming, and a 15 HP heal: 12 past block is lethal, the heal covers it.
    private const string LethalWithHeal = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn","use_potion"],
          "run":{"potions":[{"i":0,"potion_id":"BLOOD_POTION","name":"血瓶","line":"0: 血瓶：CombatOnly",
            "resolved_description":"恢复15点生命。","usable":true,"discard":true,"target":null,"targets":[]}]},
          "combat":{"player":{"hp":"8/80","block":0,"energy":3},
            "hand":[{"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[{"i":0,"hp":"30/30","block":0,"is_alive":true,"powers":[],
              "intents":[{"intent_type":"Attack","damage":20,"hits":1,"total_damage":20}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"},{"name":"use_potion","requires_index":true}]}
        """;

    // 8 HP, 20 incoming, and a 15 block potion: block is damage prevented, so it covers the gap.
    private const string LethalWithBlock = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn","use_potion"],
          "run":{"potions":[{"i":0,"potion_id":"BLOCK_POTION","name":"格挡药水","line":"0: 格挡药水：CombatOnly",
            "resolved_description":"获得12点格挡。","usable":true,"discard":true,"target":null,"targets":[]}]},
          "combat":{"player":{"hp":"8/80","block":0,"energy":3},
            "hand":[{"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[{"i":0,"hp":"30/30","block":0,"is_alive":true,"powers":[],
              "intents":[{"intent_type":"Attack","damage":20,"hits":1,"total_damage":20}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"},{"name":"use_potion","requires_index":true}]}
        """;

    // 60 HP against 12 incoming: survivable, so the potion stays in the belt.
    private const string Survivable = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn","use_potion"],
          "run":{"potions":[{"i":0,"potion_id":"BLOOD_POTION","name":"血瓶","line":"0: 血瓶：CombatOnly",
            "resolved_description":"恢复15点生命。","usable":true,"discard":true,"target":null,"targets":[]}]},
          "combat":{"player":{"hp":"60/80","block":0,"energy":3},
            "hand":[{"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[{"i":0,"hp":"30/30","block":0,"is_alive":true,"powers":[],
              "intents":[{"intent_type":"Attack","damage":12,"hits":1,"total_damage":12}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"},{"name":"use_potion","requires_index":true}]}
        """;

    // 5 HP, 20 incoming, a 10 HP heal: still 5 short, so the potion cannot save the turn.
    private const string PartialHeal = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn","use_potion"],
          "run":{"potions":[{"i":0,"potion_id":"BLOOD_POTION","name":"血瓶","line":"0: 血瓶：CombatOnly",
            "resolved_description":"恢复10点生命。","usable":true,"discard":true,"target":null,"targets":[]}]},
          "combat":{"player":{"hp":"5/80","block":0,"energy":3},
            "hand":[{"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[{"i":0,"hp":"30/30","block":0,"is_alive":true,"powers":[],
              "intents":[{"intent_type":"Attack","damage":20,"hits":1,"total_damage":20}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"},{"name":"use_potion","requires_index":true}]}
        """;

    // The template never got its number resolved: no arithmetic is possible, so no rescue is claimed.
    private const string UnreadablePotion = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn","use_potion"],
          "run":{"potions":[{"i":0,"potion_id":"BLOOD_POTION","name":"血瓶","line":"0: 血瓶：CombatOnly",
            "resolved_description":"恢复{Damage}点生命。","usable":true,"discard":true,"target":null,"targets":[]}]},
          "combat":{"player":{"hp":"8/80","block":0,"energy":3},
            "hand":[{"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[{"i":0,"hp":"30/30","block":0,"is_alive":true,"powers":[],
              "intents":[{"intent_type":"Attack","damage":20,"hits":1,"total_damage":20}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"},{"name":"use_potion","requires_index":true}]}
        """;

    // The enemy's intent could be a bigger attack, so the shown 4 is an undercount, not a total.
    private const string HiddenIntent = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn","use_potion"],
          "run":{"potions":[{"i":0,"potion_id":"BLOOD_POTION","name":"血瓶","line":"0: 血瓶：CombatOnly",
            "resolved_description":"恢复15点生命。","usable":true,"discard":true,"target":null,"targets":[]}]},
          "combat":{"player":{"hp":"2/80","block":0,"energy":3},
            "hand":[{"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[
              {"i":0,"hp":"30/30","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":4,"hits":1,"total_damage":4}]},
              {"i":1,"hp":"30/30","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Hidden","total_damage":null}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"},{"name":"use_potion","requires_index":true}]}
        """;
}

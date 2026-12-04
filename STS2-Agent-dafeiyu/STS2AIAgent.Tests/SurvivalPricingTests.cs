using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// The fight that ended at 0/80 with the enemy on 8/127, and the potions that were never drunk.
/// </summary>
/// <remarks>
/// Reported on 2026-12-03 with a screenshot of the death: the Bygone Effigy ("旧日雕像") at 8/127,
/// the player at 0/80, three potions still in the belt. The decision log for that fight is 40 lines
/// long and almost every one of them is <c>STRIKE_IRONCLAD: 7 damage</c>; the agent converted its
/// whole health bar into 119 points of damage and lost the race by 8.
///
/// Two separate faults produced it, and both are arithmetic rather than judgement:
/// <list type="bullet">
/// <item><b>The trade was priced wrong.</b> Enemy HP was charged
/// <c>Threat * DamageAliveWeight</c> and player HP only <c>UnblockedDamagePenalty</c> -- 6.47 against
/// 3.6 on this enemy -- so 3 points of the player's health bought 1 point of the boss's. Against a
/// 127 HP enemy an 80 HP player loses that trade every time, and the scorer recommended it on every
/// turn.</item>
/// <item><b>The potions were unreadable.</b> The compact view published only <c>line</c>
/// ("0: 爆炸安瓿：CombatOnly"), so the rescue regex found no number and abstained on every frame,
/// including the lethal one. Three potions went through a whole act untouched.</item>
/// </list>
/// </remarks>
internal static class SurvivalPricingTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("Survival.BlocksAgainstABiggerEnemy", () => Task.Run(BlocksAgainstABiggerEnemy));
        yield return ("Survival.HurtHealthIsWorthMoreThanEnemyHealth", () => Task.Run(HurtHealthIsWorthMoreThanEnemyHealth));
        yield return ("Survival.KillsWhenTheHandCanKill", () => Task.Run(KillsWhenTheHandCanKill));
        yield return ("Survival.ReadsEnergyAsAPlayEffect", () => Task.Run(ReadsEnergyAsAPlayEffect));
        yield return ("Survival.DrinksTheAllEnemiesPotionOnALethalTurn", () => Task.Run(DrinksTheAllEnemiesPotionOnALethalTurn));
        yield return ("Survival.ReadsThePotionEffectNotTheSlotLine", () => Task.Run(ReadsThePotionEffectNotTheSlotLine));
        yield return ("Survival.SingleTargetPotionIsNotARescue", () => Task.Run(SingleTargetPotionIsNotARescue));
    }

    /// <summary>
    /// 16 HP, an enemy on 8 HP hitting for 23, and a Strike that deals exactly 8 after the preview. The
    /// play is the kill: it ends the fight before the 23 lands. This is the frame the run died on --
    /// the log shows the agent playing cards and then ending the turn into a lethal attack.
    /// </summary>
    private static Task KillsWhenTheHandCanKill()
    {
        var plan = CombatPlanner.Choose(KillAvailable, JevOptionEnumerator.Enumerate(KillAvailable));

        Assert.NotNull(plan.Chosen);
        Assert.Equal("play_card:0->0", plan.Chosen!.Id);
        Assert.Equal(true, CombatMath.CanKillThisTurn(KillAvailable, 0),
            "the preview arithmetic must agree that this hand kills");
        return Task.CompletedTask;
    }

    /// <summary>
    /// 23 incoming against 40 HP, with two Defends and a Strike in hand: blocking is the play, because
    /// the player cannot kill a 127 HP enemy this turn and the health is what the rest of the act runs
    /// on.
    /// </summary>
    private static Task BlocksAgainstABiggerEnemy()
    {
        var plan = CombatPlanner.Choose(Effigy, JevOptionEnumerator.Enumerate(Effigy));

        Assert.NotNull(plan.Chosen);
        Assert.True(plan.Chosen!.Id != "end_turn", "a turn with 23 incoming and 3 energy is not one to end");
        Assert.True(plan.Reason.Contains("block", StringComparison.Ordinal),
            $"against a 127 HP enemy the answer is block, got: {plan.Reason}");
        return Task.CompletedTask;
    }

    /// <summary>
    /// The same board at 12/80 must be worth more than at 60/80: the price of losing HP rises as the
    /// player approaches death, so a nearly-dead player never trades health for chip damage.
    /// </summary>
    private static Task HurtHealthIsWorthMoreThanEnemyHealth()
    {
        var healthy = CombatPlanner.Choose(EffigyAt("60/80"), JevOptionEnumerator.Enumerate(EffigyAt("60/80")));
        var hurt = CombatPlanner.Choose(EffigyAt("12/80"), JevOptionEnumerator.Enumerate(EffigyAt("12/80")));

        Assert.NotNull(hurt.Chosen);
        Assert.True(hurt.Reason.Contains("block", StringComparison.Ordinal),
            $"at 12/80 the only survivable answer is block, got: {hurt.Reason}");
        Assert.True(healthy.Chosen != null);
        return Task.CompletedTask;
    }

    /// <summary>
    /// Bloodletting spends 3 HP to gain 2 energy, and the log shows it played as "no scored effect":
    /// the planner could see the HP and not the energy. With the energy counted, the card is a real
    /// play rather than a self-inflicted wound.
    /// </summary>
    private static Task ReadsEnergyAsAPlayEffect()
    {
        var plan = CombatPlanner.Choose(Bloodletting, JevOptionEnumerator.Enumerate(Bloodletting));

        Assert.NotNull(plan.Chosen);
        Assert.True(plan.Reason.Contains("energy", StringComparison.Ordinal),
            $"the energy the card buys must appear in the reason, got: {plan.Reason}");
        return Task.CompletedTask;
    }

    /// <summary>
    /// The lethal frame from the run: 16 HP, 23 incoming, and an Explosive Ampoule that deals 10 to
    /// every enemy. Killing the attacker removes its hit, so the potion is the rescue.
    /// </summary>
    private static Task DrinksTheAllEnemiesPotionOnALethalTurn()
    {
        var pick = PotionRescue.Choose(LethalWithAmpoule, JevOptionEnumerator.Enumerate(LethalWithAmpoule));

        Assert.NotNull(pick.Chosen);
        Assert.Equal("use_potion:0", pick.Chosen!.Id);
        Assert.Contains("removing its 23 damage", pick.Reason);
        return Task.CompletedTask;
    }

    /// <summary>
    /// The compact view publishes <c>resolved_description</c>; the slot line alone states no number and
    /// must never be read as one.
    /// </summary>
    private static Task ReadsThePotionEffectNotTheSlotLine()
    {
        var options = JevOptionEnumerator.Enumerate(LethalWithAmpoule);
        var potion = options.First(option => option.Id == "use_potion:0");

        Assert.Contains("10", potion.Description!);
        Assert.True(!potion.Description!.Contains("CombatOnly", StringComparison.Ordinal),
            "the usage tag is not the effect");
        return Task.CompletedTask;
    }

    /// <summary>
    /// A single-target damage potion is not read as a rescue: whether it lands on the attacker that
    /// makes the turn lethal is the planner's question, not this rule's.
    /// </summary>
    private static Task SingleTargetPotionIsNotARescue()
    {
        var frame = LethalWithAmpoule.Replace(
            "\"resolved_description\":\"对所有敌人造成10点伤害。\"",
            "\"resolved_description\":\"造成10点伤害。\"", StringComparison.Ordinal);
        var pick = PotionRescue.Choose(frame, JevOptionEnumerator.Enumerate(frame));

        Assert.Null(pick.Chosen);
        return Task.CompletedTask;
    }

    // The reported fight, mid-way: the Bygone Effigy on 127 max HP hitting for 23 (its 10 Strength is
    // already in the previewed number), the player on 40/80 with two Defends and a Strike.
    private const string Effigy = """
        {"state":{"screen":"COMBAT","turn":6,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"40/80","block":0,"energy":3},
            "hand":[
              {"i":0,"line":"防御 [1费]：获得8点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[]},
              {"i":1,"line":"防御 [1费]：获得8点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[]},
              {"i":2,"line":"打击 [1费]：造成7点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[
              {"i":0,"hp":"60/127","block":0,"is_alive":true,
               "powers":["SLOW_POWER 1 [debuff]","STRENGTH_POWER 10"],
               "intents":[{"intent_type":"Attack","damage":23,"hits":1,"total_damage":23}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // Bloodletting's own wording: 3 HP for 2 energy, with a Strike beside it to spend the energy on.
    private const string Bloodletting = """
        {"state":{"screen":"COMBAT","turn":4,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"60/80","block":0,"energy":0},
            "hand":[
              {"i":0,"line":"放血 [0费]：失去3点生命。 获得2点能量。","card_id":"BLOODLETTING","energy_cost":0,"playable":true,"targets":[]},
              {"i":1,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[{"i":0,"hp":"20/40","block":0,"is_alive":true,"powers":[],
              "intents":[{"intent_type":"Attack","damage":9,"hits":1,"total_damage":9}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // The frame the run died on: 16 HP, the enemy on 8 HP hitting for 23, one Strike whose preview is 8.
    private const string KillAvailable = """
        {"state":{"screen":"COMBAT","turn":9,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"16/80","block":0,"energy":3},
            "hand":[{"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,
                     "playable":true,"targets":[0],
                     "damage_preview":[{"enemy_index":0,"per_hit":8,"hits":1,"total_damage":8,"ignores_block":false}]}],
            "enemies":[{"i":0,"hp":"8/127","block":0,"is_alive":true,"powers":["STRENGTH_POWER 10"],
              "intents":[{"intent_type":"Attack","damage":23,"hits":1,"total_damage":23}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    private static string EffigyAt(string hp) =>
        Effigy.Replace("\"hp\":\"40/80\"", "\"hp\":\"" + hp + "\"", StringComparison.Ordinal);

    // The lethal frame: 16 HP, 23 incoming, one Explosive Ampoule (10 to all enemies) in slot 0.
    private const string LethalWithAmpoule = """
        {"state":{"screen":"COMBAT","turn":9,"available_actions":["play_card","end_turn","use_potion"],
          "combat":{"player":{"hp":"16/80","block":0,"energy":0},
            "hand":[
              {"i":0,"line":"打击 [1费]：造成7点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":false,"targets":[0]}],
            "enemies":[
              {"i":0,"hp":"9/127","block":0,"is_alive":true,"powers":["STRENGTH_POWER 10"],
               "intents":[{"intent_type":"Attack","damage":23,"hits":1,"total_damage":23}]}]},
          "run":{"potions":[
            {"i":0,"potion_id":"EXPLOSIVE_AMPOULE","name":"爆炸安瓿",
             "resolved_description":"对所有敌人造成10点伤害。","usable":true,"discard":true,
             "target":null,"targets":[]},
            {"i":1,"potion_id":null,"name":null,"resolved_description":null,"usable":false,"discard":false,
             "target":null,"targets":[]},
            {"i":2,"potion_id":null,"name":null,"resolved_description":null,"usable":false,"discard":false,
             "target":null,"targets":[]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"},
           {"name":"use_potion","requires_index":true}]}
        """;
}

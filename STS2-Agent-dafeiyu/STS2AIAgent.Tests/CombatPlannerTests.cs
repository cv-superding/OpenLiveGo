using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// The combat planner must choose by what a play does to the board, not by option order or text.
/// </summary>
/// <remarks>
/// This is the contract the model could not hold. Measured on the 2026-12-03 build, Laya scored five
/// identical-hand options 0.088-0.151 and changed its pick only when the option ORDER changed: two
/// swapped card descriptions left the choice on the same index, and deleting every enemy intent
/// changed nothing. A planner that reads the board must do the opposite -- reordering the options
/// cannot move its choice, and changing what the enemies are about to do must.
///
/// Ported from <c>dbyrne/ClawTheSpire</c>, which scored 76.8% over 1000 benchmark combats with a
/// solver over these same weights.
/// </remarks>
internal static class CombatPlannerTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("CombatPlanner.KillsTheBuffingEnemy", () => Task.Run(KillsTheBuffingEnemy));
        yield return ("CombatPlanner.OrderDoesNotChangeTheChoice", () => Task.Run(OrderDoesNotChangeTheChoice));
        yield return ("CombatPlanner.IntentChangesTheChoice", () => Task.Run(IntentChangesTheChoice));
        yield return ("CombatPlanner.BlocksWhenItCannotKill", () => Task.Run(BlocksWhenItCannotKill));
        yield return ("CombatPlanner.EndsTurnWhenNoPlayHelps", () => Task.Run(EndsTurnWhenNoPlayHelps));
        yield return ("CombatPlanner.UnreadableCardCannotWin", () => Task.Run(UnreadableCardCannotWin));
        yield return ("CombatPlanner.UnknownIntentAbstains", () => Task.Run(UnknownIntentAbstains));
        yield return ("CombatPlanner.NoEnergyNoPlay", () => Task.Run(NoEnergyNoPlay));
        yield return ("CombatPlanner.BlockIsADamageCard", () => Task.Run(BlockIsADamageCard));
        yield return ("CombatPlanner.PlansTheWholeTurn", () => Task.Run(PlansTheWholeTurn));
        yield return ("CombatPlanner.KillsInsteadOfBlockingTwice", () => Task.Run(KillsInsteadOfBlockingTwice));
        yield return ("CombatPlanner.OneCopyIsPlayedOnce", () => Task.Run(OneCopyIsPlayedOnce));
        yield return ("CombatPlanner.UnreadableCardIsNotFreeEnergy", () => Task.Run(UnreadableCardIsNotFreeEnergy));
        yield return ("CombatPlanner.PlaysIntoALiveBoard", () => Task.Run(PlaysIntoALiveBoard));
        yield return ("CombatPlanner.SurvivesTheEndTurnGate", () => Task.Run(SurvivesTheEndTurnGate));
        yield return ("CombatPlanner.ReadsStatusCardIntent", () => Task.Run(ReadsStatusCardIntent));
        yield return ("CombatPlanner.HiddenIntentStillAbstains", () => Task.Run(HiddenIntentStillAbstains));
        yield return ("CombatPlanner.FatalTurnIsTakenWhenNothingIsPlayable", () => Task.Run(FatalTurnIsTakenWhenNothingIsPlayable));
    }

    /// <summary>
    /// A fatal end_turn with no playable card must still be taken: a hang is worse than a death.
    /// </summary>
    /// <remarks>
    /// Measured live on 2026-12-03: 3 HP, 0 energy, a hand of three unplayable cards
    /// (SPOILS_MAP, INFECTION, and a 1-cost card the empty energy cannot pay for), and
    /// <c>end_turn_will_kill_player: true</c>. Refusing the fatal turn left the planner with no legal
    /// answer, so it returned Plan.None and the run stalled for five minutes instead of ending. The
    /// refusal rule is right; its blind spot is a hand with nothing to play.
    /// </remarks>
    private static async Task FatalTurnIsTakenWhenNothingIsPlayable()
    {
        var plan = Plan(FatalAndStuck, Order.BufferFirst);

        Assert.NotNull(plan.Chosen);
        Assert.Equal("end_turn", plan.Chosen!.Id);
        Assert.Contains("only move left", plan.Reason);
    }

    // 3 HP, no energy, nothing affordable in hand, and the frame says the turn kills.
    private const string FatalAndStuck = """
        {"state":{"screen":"COMBAT","turn":4,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"3/80","block":5,"energy":0},
            "end_turn_will_kill_player":true,
            "hand":[
              {"i":0,"card_id":"SPOILS_MAP","line":"藏宝图 [不可打出]","energy_cost":-1,"playable":false},
              {"i":1,"card_id":"INFECTION","line":"感染 [不可打出]","energy_cost":-1,"playable":false},
              {"i":2,"line":"闪电霹雳 [1费]：对所有敌人造成4点伤害。","card_id":"THUNDERCLAP","energy_cost":1,"playable":true}],
            "enemies":[
              {"i":0,"hp":"18/18","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":8,"hits":1,"total_damage":8}]},
              {"i":1,"hp":"14/20","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":8,"hits":1,"total_damage":8}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    /// <summary>
    /// With a Buff-intent enemy on 6 hp and a plain attacker on 6 hp, a 6-damage Strike must go to the
    /// buffer: upstream weights a buff kill at +85 over the base +50 because that enemy scales every
    /// turn it survives.
    /// </summary>
    private static async Task KillsTheBuffingEnemy()
    {
        var plan = Plan(BufferAndAttacker, Order.BufferFirst);

        Assert.NotNull(plan.Chosen);
        Assert.Equal("play_card:0->0", plan.Chosen!.Id);
        Assert.Contains("kills 1", plan.Reason);
    }

    /// <summary>Reversing the option order must not move the choice.</summary>
    private static async Task OrderDoesNotChangeTheChoice()
    {
        var forward = Plan(BufferAndAttacker, Order.BufferFirst);
        var reversed = Plan(BufferAndAttacker, Order.BufferLast);

        Assert.NotNull(forward.Chosen);
        Assert.NotNull(reversed.Chosen);
        Assert.Equal(forward.Chosen!.Id, reversed.Chosen!.Id);
        Assert.True(Math.Abs(forward.Score - reversed.Score) < 0.001,
            $"the same play must score the same either way: {forward.Score} vs {reversed.Score}");
    }

    /// <summary>
    /// The same two enemies, but the buffer is now attacking for 20 while the other attacks for 2.
    /// The threat ordering flips, so the choice must flip with it.
    /// </summary>
    private static async Task IntentChangesTheChoice()
    {
        var buffing = Plan(BufferAndAttacker, Order.BufferFirst);
        var attacking = Plan(SwapIntents, Order.BufferFirst);

        Assert.NotNull(buffing.Chosen);
        Assert.NotNull(attacking.Chosen);
        Assert.True(buffing.Chosen!.Id != attacking.Chosen!.Id,
            $"changing the intents must change the choice, got {buffing.Chosen.Id} both times");
    }

    /// <summary>
    /// Nothing can be killed and 18 damage is incoming, so block is the play: it is worth more the
    /// lower the player is, which is the hp-aware scaling upstream tuned from 50/0.04 to 60/0.05.
    /// </summary>
    private static async Task BlocksWhenItCannotKill()
    {
        var plan = Plan(BigHitter, Order.BufferFirst);

        Assert.NotNull(plan.Chosen);
        Assert.Equal("play_card:0", plan.Chosen!.Id);
        Assert.Contains("block", plan.Reason);
    }

    /// <summary>A card that costs more than the energy available is not a candidate.</summary>
    private static async Task NoEnergyNoPlay()
    {
        var plan = Plan(NoEnergy, Order.BufferFirst);

        Assert.NotNull(plan.Chosen);
        Assert.Equal("end_turn", plan.Chosen!.Id);
    }

    /// <summary>
    /// A card whose effect line this build cannot parse must not be preferred: it is skipped, and the
    /// play that can be scored wins.
    /// </summary>
    private static async Task UnreadableCardCannotWin()
    {
        var plan = Plan(WithUnreadableCard, Order.BufferFirst);

        Assert.NotNull(plan.Chosen);
        Assert.True("play_card:1->0" != plan.Chosen!.Id,
            "a card whose effect cannot be read must not be chosen");
    }

    /// <summary>
    /// An enemy intent this build does not recognize makes the board unscoreable rather than safe.
    /// Reading a hidden intent as zero damage is how a blocker decides it is safe and dies.
    /// </summary>
    private static async Task UnknownIntentAbstains()
    {
        var plan = Plan(UnknownIntent, Order.BufferFirst);

        Assert.Null(plan.Chosen);
    }

    /// <summary>
    /// Ending the turn when nothing improves the board is a real answer, not an abstention.
    /// </summary>
    private static async Task EndsTurnWhenNoPlayHelps()
    {
        var plan = Plan(NothingPlayable, Order.BufferFirst);

        Assert.NotNull(plan.Chosen);
        Assert.Equal("end_turn", plan.Chosen!.Id);
    }

    /// <summary>
    /// Body Slam deals the player's current block as damage, so it must be scored as a real attack.
    /// The 2026-12-03 run logged it as "no scored effect" and skipped it every time.
    /// </summary>
    private static async Task BlockIsADamageCard()
    {
        var plan = Plan(BodySlam, Order.BufferFirst);

        Assert.NotNull(plan.Chosen);
        Assert.Equal("play_card:0->0", plan.Chosen!.Id);
        Assert.Contains("damage", plan.Reason);
    }

    /// <summary>
    /// A turn is scored as a whole: two Defends plus a Body Slam must be reachable as one line, which
    /// a single-ply scorer cannot see.
    /// </summary>
    private static async Task PlansTheWholeTurn()
    {
        var plan = Plan(DefendThenSlam, Order.BufferFirst);

        Assert.NotNull(plan.Chosen);
        Assert.Equal("play_card:0", plan.Chosen!.Id);
        Assert.Contains("then", plan.Reason);
    }

    /// <summary>
    /// At low HP with a kill available, the kill must beat stacking block.
    /// </summary>
    /// <remarks>
    /// Measured on the 2026-12-03 run: at 13 HP the low-HP block multiplier reached 3.35, so two
    /// Defends scored 67 against a kill's 50 and the agent blocked twice on a turn it could have
    /// finished the fight. A kill removes that enemy's damage for the rest of the encounter; block
    /// prevents one turn of it. The multiplier is capped at 2 so this ordering cannot invert.
    /// </remarks>
    private static async Task KillsInsteadOfBlockingTwice()
    {
        var plan = Plan(KillOrBlock, Order.BufferFirst);

        Assert.NotNull(plan.Chosen);
        Assert.Equal("play_card:0->0", plan.Chosen!.Id);
        Assert.Contains("kills 1", plan.Reason);
    }

    /// <summary>
    /// A hand holds one copy per index, so the turn search must not play the same card twice.
    /// </summary>
    /// <remarks>
    /// Measured 2026-12-03: the search excluded only the immediately previous card, so a three-energy
    /// line played the single Strike twice. That inflated every long line and made a defensive board
    /// prefer "Strike, Defend, Strike" over the block that actually kept the player alive.
    /// </remarks>
    private static Task OneCopyIsPlayedOnce()
    {
        var plan = Plan(OneStrikeTwoDefends, Order.BufferFirst);

        Assert.NotNull(plan.Chosen);
        var strikes = plan.Reason.Split("STRIKE_IRONCLAD").Length - 1;
        Assert.True(strikes <= 1, $"one Strike in hand was played {strikes} times: {plan.Reason}");
        return Task.CompletedTask;
    }

    /// <summary>
    /// A card whose effect this build cannot read must not win by spending energy for free.
    /// </summary>
    /// <remarks>
    /// Measured 2026-12-03: an unparsed INFERNAL_BLADE scored 116 against a real kill's 104, because
    /// paying its cost removed the unspent-energy penalty while its unread effect cost nothing. An
    /// unreadable card's value is unknown, not zero, so it is excluded rather than scored.
    /// </remarks>
    private static Task UnreadableCardIsNotFreeEnergy()
    {
        var plan = Plan(WithUnreadableCard, Order.BufferFirst);

        Assert.NotNull(plan.Chosen);
        Assert.True("play_card:1" != plan.Chosen!.Id && "play_card:1->0" != plan.Chosen!.Id
                && "play_card:1->1" != plan.Chosen!.Id,
            $"a card whose effect cannot be read must not be chosen: {plan.Chosen.Id}");
        return Task.CompletedTask;
    }

    private enum Order
    {
        BufferFirst,
        BufferLast
    }

    private static CombatPlanner.Plan Plan(string frame, Order order)
    {
        var options = JevOptionEnumerator.Enumerate(frame);
        if (order == Order.BufferLast)
        {
            options.Reverse();
        }

        return CombatPlanner.Choose(frame, options);
    }

    // Two 6 hp enemies: index 0 is buffing, index 1 is attacking for 6. A 6-damage Strike can kill
    // either, and only one of those kills removes a scaling threat.
    private const string BufferAndAttacker = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"60/80","block":0,"energy":3},
            "hand":[
              {"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0,1]}],
            "enemies":[
              {"i":0,"hp":"6/30","block":0,"is_alive":true,"powers":["STRENGTH_POWER 2"],
               "intents":[{"intent_type":"Buff","total_damage":0}]},
              {"i":1,"hp":"6/30","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":6,"hits":1,"total_damage":6}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // Same board, but the intents swap: now index 0 attacks for 20 and index 1 only attacks for 2.
    private const string SwapIntents = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"60/80","block":0,"energy":3},
            "hand":[
              {"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0,1]}],
            "enemies":[
              {"i":0,"hp":"6/30","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":2,"hits":1,"total_damage":2}]},
              {"i":1,"hp":"6/30","block":0,"is_alive":true,"powers":["STRENGTH_POWER 2"],
               "intents":[{"intent_type":"Attack","damage":20,"hits":1,"total_damage":20}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // 30 hp enemy hitting for 18, player at 30. Nothing can be killed, so block is the answer.
    private const string BigHitter = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"30/80","block":0,"energy":3},
            "hand":[
              {"i":0,"line":"防御 [1费]：获得10点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[]},
              {"i":1,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[
              {"i":0,"hp":"30/30","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":18,"hits":1,"total_damage":18}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // The only card costs 3 and the player has 0 energy.
    private const string NoEnergy = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"30/80","block":0,"energy":0},
            "hand":[
              {"i":0,"line":"痛击 [3费]：造成20点伤害。","card_id":"BASH","energy_cost":3,"playable":true,"targets":[0]}],
            "enemies":[
              {"i":0,"hp":"30/30","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":5,"hits":1,"total_damage":5}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // Card 1 has no readable effect line, so it cannot be scored.
    private const string WithUnreadableCard = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"60/80","block":0,"energy":3},
            "hand":[
              {"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0,1]},
              {"i":1,"line":"Infernal Blade","card_id":"INFERNAL_BLADE","energy_cost":1,"playable":true,"targets":[0,1]}],
            "enemies":[
              {"i":0,"hp":"6/30","block":0,"is_alive":true,"powers":["STRENGTH_POWER 2"],
               "intents":[{"intent_type":"Buff","total_damage":0}]},
              {"i":1,"hp":"6/30","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":6,"hits":1,"total_damage":6}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // An intent type this build does not know: it could be an attack, so the board is unscoreable.
    private const string UnknownIntent = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"60/80","block":0,"energy":3},
            "hand":[
              {"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[
              {"i":0,"hp":"6/30","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Mystery","total_damage":0}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // 20 block already up, and Body Slam deals that block as damage to a 15 hp enemy.
    private const string BodySlam = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"40/80","block":20,"energy":1},
            "hand":[
              {"i":0,"line":"全身撞击 [1费]：造成你当前格挡值的伤害。","card_id":"BODY_SLAM","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[
              {"i":0,"hp":"15/30","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":5,"hits":1,"total_damage":5}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // 3 energy, two Defends and a Body Slam: the line is Defend, Defend, Slam.
    private const string DefendThenSlam = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"40/80","block":0,"energy":3},
            "hand":[
              {"i":0,"line":"防御 [1费]：获得5点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[]},
              {"i":1,"line":"防御 [1费]：获得5点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[]},
              {"i":2,"line":"全身撞击 [1费]：造成你当前格挡值的伤害。","card_id":"BODY_SLAM","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[
              {"i":0,"hp":"30/30","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":10,"hits":1,"total_damage":10}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // 13 HP, one enemy on 6 hp attacking for 9. Two Defends and a Strike are affordable: the Strike
    // kills, the Defends only delay.
    private const string KillOrBlock = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"13/80","block":0,"energy":3},
            "hand":[
              {"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]},
              {"i":1,"line":"防御 [1费]：获得5点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[]},
              {"i":2,"line":"防御 [1费]：获得5点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[]}],
            "enemies":[
              {"i":0,"hp":"6/40","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":9,"hits":1,"total_damage":9}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // One Strike and two Defends against a 30 hp enemy: the Strike is worth playing once, never twice.
    private const string OneStrikeTwoDefends = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"30/80","block":0,"energy":3},
            "hand":[
              {"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]},
              {"i":1,"line":"防御 [1费]：获得5点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[]},
              {"i":2,"line":"防御 [1费]：获得5点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[]}],
            "enemies":[
              {"i":0,"hp":"30/30","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":18,"hits":1,"total_damage":18}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    /// <summary>
    /// A board whose enemies all state StatusCard must still be scoreable.
    /// </summary>
    /// <remarks>
    /// This is the second 2026-12-03 stall, captured live: four slimes, three energy, four playable
    /// cards, full HP. Every enemy's intent was <c>StatusCard</c>, which the intent whitelist did not
    /// list, so <c>ReadEnemies</c> refused the whole board, the planner returned <c>Plan.None</c>, the
    /// decider called that "not scoreable yet", and the loop waited out its limit without playing a
    /// card. The enum has fifteen values; a whitelist written from memory had seven.
    /// </remarks>
    private static Task ReadsStatusCardIntent()
    {
        var plan = Plan(FourSlimes, Order.BufferFirst);

        Assert.NotNull(plan.Chosen);
        Assert.Equal("play_card", plan.Chosen!.Action);
        return Task.CompletedTask;
    }

    /// <summary>
    /// Hidden and Unknown intents must still refuse the board.
    /// </summary>
    /// <remarks>
    /// The fix above accepts the no-damage kinds; it must not accept the ones that could be an attack.
    /// Reading a hidden intent as zero damage is how a blocker decides it is safe and dies, so this
    /// stays an abstention even though it costs the turn.
    /// </remarks>
    private static Task HiddenIntentStillAbstains()
    {
        var plan = Plan(HiddenEnemy, Order.BufferFirst);

        Assert.Null(plan.Chosen);
        return Task.CompletedTask;
    }

    // The 2026-12-03 frame that stalled: a live 38 hp beetle, 3 energy, and five playable cards.
    private const string LiveBeetle = """
        {"state":{"screen":"COMBAT","turn":1,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"80/80","block":0,"energy":3},
            "hand":[
              {"i":0,"line":"痛击 [2费]：造成8点伤害。 给予2层易伤。","card_id":"BASH","energy_cost":2,"playable":true,"targets":[0]},
              {"i":1,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]},
              {"i":2,"line":"防御 [1费]：获得5点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[]},
              {"i":3,"line":"防御 [1费]：获得5点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[]},
              {"i":4,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[
              {"i":0,"hp":"38/38","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"DebuffStrong","total_damage":null}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // The second 2026-12-03 stall, captured live: four slimes all stating StatusCard intents.
    private const string FourSlimes = """
        {"state":{"screen":"COMBAT","turn":3,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"80/80","block":0,"energy":3},
            "hand":[
              {"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0,1,2,3]},
              {"i":1,"line":"武装 [1费]：获得5点格挡。","card_id":"ARMAMENTS","energy_cost":1,"playable":true,"targets":[]},
              {"i":3,"line":"真正的勇气 [1费]：获得7点格挡。","card_id":"TRUE_GRIT","energy_cost":1,"playable":true,"targets":[]},
              {"i":4,"line":"防御 [1费]：获得5点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[]}],
            "enemies":[
              {"i":0,"hp":"28/28","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"StatusCard","label":"1","status_card_count":1}]},
              {"i":1,"hp":"34/34","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"StatusCard","label":"2","status_card_count":2}]},
              {"i":2,"hp":"7/7","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":4,"hits":1,"total_damage":4}]},
              {"i":3,"hp":"11/11","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":3,"hits":1,"total_damage":3}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // An intent the game itself marks as unknown: it could be anything, so the board is refused.
    private const string HiddenEnemy = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"60/80","block":0,"energy":3},
            "hand":[
              {"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[
              {"i":0,"hp":"30/30","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Hidden","total_damage":null}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // 2 hp, 40 incoming, and the only card is a 3-block Defend. Blocking still loses less than not
    // blocking, so playing it is the correct line even though the turn is lost either way -- the
    // evaluator must not throw away a play just because it cannot save the turn.
    private const string AlreadyLethal = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"2/80","block":0,"energy":3},
            "hand":[
              {"i":0,"line":"防御 [1费]：获得3点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[]}],
            "enemies":[
              {"i":0,"hp":"30/30","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":40,"hits":1,"total_damage":40}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    /// <summary>
    /// A full hand against a live enemy must produce a play, not end_turn.
    /// </summary>
    /// <remarks>
    /// This is the 2026-12-03 frame that stalled the run: one 38 hp beetle with a DebuffStrong intent,
    /// 3 energy, and Bash/Strike/Defend/Defend/Strike in hand. Ending the turn was scored with
    /// <c>Score</c> while plays were scored with <c>ScorePosition</c>, and only the latter charges
    /// the enemy's remaining HP -- so the baseline read -36 and every play read worse (-64 to -85) no
    /// matter what it did. The agent ended the turn holding five playable cards, and because
    /// <see cref="EndTurnDominance"/> had withheld end_turn on that same board the planner returned
    /// <c>Plan.None</c>, which the decider reports as "not scoreable yet" and waits out.
    /// </remarks>
    private static Task PlaysIntoALiveBoard()
    {
        var plan = Plan(LiveBeetle, Order.BufferFirst);

        Assert.NotNull(plan.Chosen);
        Assert.True(plan.Chosen!.Action == "play_card",
            $"a live board with five playable cards must produce a play, not '{plan.Chosen.Id}'");
        return Task.CompletedTask;
    }

    /// <summary>
    /// The whole decision chain must answer this frame: gate first, then plan the gated set.
    /// </summary>
    /// <remarks>
    /// The two halves disagreed on the same board -- <see cref="EndTurnDominance"/> removed end_turn
    /// because a Strike deals damage without losing HP, and the planner wanted end_turn because its
    /// baseline was scored on a different scale. Planning the gated set is what the decider actually
    /// does, so that is what this asserts: a non-null choice, or the loop waits.
    /// </remarks>
    private static Task SurvivesTheEndTurnGate()
    {
        var (options, verdicts) = JevOptionEnumerator.EnumerateWithVerdicts(LiveBeetle);
        var gated = EndTurnDominance.Apply(options, verdicts);
        var plan = CombatPlanner.Choose(LiveBeetle, gated);

        Assert.NotNull(plan.Chosen);
        Assert.Equal("play_card", plan.Chosen!.Action);
        return Task.CompletedTask;
    }

    // A hand whose every card costs more than the energy available: nothing can be played, so the
    // only legal move is to end the turn. This is the real "no play helps" case.
    private const string NothingPlayable = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"60/80","block":0,"energy":0},
            "hand":[
              {"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[
              {"i":0,"hp":"30/30","block":0,"is_alive":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":5,"hits":1,"total_damage":5}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;
}

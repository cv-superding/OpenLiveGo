using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// Which enemy a card hits must be a decision, and which card a selection takes must be arithmetic.
/// </summary>
/// <remarks>
/// Both were reported from the same 2026-12-03 session and both had the same cause: the choice was not
/// actually being made.
///
/// <list type="bullet">
/// <item>"It hits randomly" -- killing any enemy scored the same flat KillBonus, and the only thing
/// separating two killable targets was <c>IncomingDamage * 0.01</c>. On the reported frame (three
/// slimes on 1/2/1 hp attacking for 11/8/4) the two best targets scored 25.76 and 25.43, a 0.33 gap
/// that any unrelated tweak could flip.</item>
/// <item>"It thinks for ages" -- a "choose a card to exhaust" prompt went to the model, which spent
/// three requests guessing the parameter shape and said so in its own reasoning.</item>
/// </list>
/// </remarks>
internal static class TargetAndSelectionTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("Target.KillsTheBiggestAttacker", () => Task.Run(KillsTheBiggestAttacker));
        yield return ("Target.GapIsADecision", () => Task.Run(GapIsADecision));
        yield return ("Selection.ExhaustsTheWorstCard", () => Task.Run(ExhaustsTheWorstCard));
        yield return ("Selection.UpgradesTheBestCard", () => Task.Run(UpgradesTheBestCard));
        yield return ("Selection.UnknownPromptAbstains", () => Task.Run(UnknownPromptAbstains));
        yield return ("Selection.MultiPickSkipsPickedCards", () => Task.Run(MultiPickSkipsPickedCards));
        yield return ("Selection.MultiPickMovesOn", () => Task.Run(MultiPickMovesOn));
    }

    /// <summary>
    /// Three killable slimes attacking for 11, 8 and 4: the Strike must go to the 11-damage one.
    /// </summary>
    private static Task KillsTheBiggestAttacker()
    {
        var plan = Plan(ThreeSlimes);

        Assert.NotNull(plan.Chosen);
        Assert.Equal("play_card:1->0", plan.Chosen!.Id);
        return Task.CompletedTask;
    }

    /// <summary>
    /// The margin between the best two targets must be wide enough to be a decision, not a coin flip.
    /// </summary>
    /// <remarks>
    /// Measured before the fix: 25.76 against 25.43. The threshold is deliberately well above the
    /// planner's own 0.01-per-depth tie-break, which is what a real margin must not be confusable with.
    /// </remarks>
    private static Task GapIsADecision()
    {
        var plan = Plan(ThreeSlimes);
        var scores = plan.Ranked.ToDictionary(item => item.Id, item => item.Score);

        Assert.True(scores.ContainsKey("play_card:1->0") && scores.ContainsKey("play_card:1->1"),
            "both killable targets must be ranked");
        var gap = scores["play_card:1->0"] - scores["play_card:1->1"];
        Assert.True(gap >= 2.0, $"killing the 11-damage attacker must beat the 8-damage one by a real "
            + $"margin, not {gap:F2}");
        return Task.CompletedTask;
    }

    /// <summary>
    /// "选择1张牌来消耗" gives up the least useful card -- here the Slimed status card, not the first
    /// entry and not the Strike.
    /// </summary>
    /// <remarks>
    /// The first version of this test asserted the Strike (index 2) and failed against a correct
    /// answer: a status card is the worst card in any deck, so exhausting it is exactly what the
    /// prompt is for. The assertion was wrong, not the planner.
    /// </remarks>
    private static Task ExhaustsTheWorstCard()
    {
        var pick = Choose(ExhaustPrompt);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("select_deck_card:1", pick.Chosen!.Id);
        return Task.CompletedTask;
    }

    /// <summary>An upgrade prompt takes the card that improves most.</summary>
    private static Task UpgradesTheBestCard()
    {
        var pick = Choose(UpgradePrompt);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("select_deck_card:0", pick.Chosen!.Id);
        return Task.CompletedTask;
    }

    /// <summary>A prompt with no verb this build reads leaves the choice to the model.</summary>
    private static Task UnknownPromptAbstains()
    {
        var pick = Choose(UnknownPrompt);

        Assert.Null(pick.Chosen);
        return Task.CompletedTask;
    }

    private static CombatPlanner.Plan Plan(string frame) =>
        CombatPlanner.Choose(frame, JevOptionEnumerator.Enumerate(frame));

    /// <summary>
    /// A "remove 5 cards" screen where card 0 is already picked must not be answered with card 0.
    /// </summary>
    /// <remarks>
    /// This is the 2026-12-04 stall: fifty consecutive `select_deck_card 0` decisions on a screen whose
    /// own payload said `selected_count: 1` and `cards[0].selected: true`. Re-clicking a picked card
    /// toggles it off, so the count never reached the minimum of 5 and the run sat on floor 18 with
    /// auto-play still reporting <c>running</c>.
    /// </remarks>
    private static Task MultiPickSkipsPickedCards()
    {
        var pick = Choose(MultiRemoveOnePicked);

        Assert.NotNull(pick.Chosen);
        Assert.True(pick.Chosen!.OptionIndex != 0,
            $"a card already marked selected must not be chosen again; got index {pick.Chosen.OptionIndex}");
        return Task.CompletedTask;
    }

    /// <summary>With every card picked, the planner has nothing left and must say so.</summary>
    private static Task MultiPickMovesOn()
    {
        var pick = Choose(MultiRemoveAllPicked);

        Assert.Null(pick.Chosen);
        return Task.CompletedTask;
    }

    // The live floor-18 frame: "选择5张牌来移除。", five Strikes and four Defends, card 0 already picked.
    private const string MultiRemoveOnePicked = """
        {"state":{"screen":"CARD_SELECTION","available_actions":["select_deck_card","save_and_quit"],
          "selection":{"kind":"deck_card_select","prompt":"选择[blue]5[/blue]张牌来[gold]移除[/gold]。",
            "min":5,"max":5,"selected":1,"confirm":false,
            "cards":[
              {"i":0,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","selected":true},
              {"i":1,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","selected":false},
              {"i":2,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","selected":false},
              {"i":5,"card_id":"DEFEND_IRONCLAD","line":"防御 [1费]：获得5点格挡。","selected":false}]}},
         "available_actions":[{"name":"select_deck_card","requires_index":true}]}
        """;

    private const string MultiRemoveAllPicked = """
        {"state":{"screen":"CARD_SELECTION","available_actions":["select_deck_card"],
          "selection":{"kind":"deck_card_select","prompt":"选择[blue]5[/blue]张牌来[gold]移除[/gold]。",
            "min":5,"max":5,"selected":4,"confirm":true,
            "cards":[
              {"i":0,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","selected":true},
              {"i":1,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","selected":true},
              {"i":2,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","selected":true},
              {"i":5,"card_id":"DEFEND_IRONCLAD","line":"防御 [1费]：获得5点格挡。","selected":true}]}},
         "available_actions":[{"name":"select_deck_card","requires_index":true}]}
        """;

    private static SelectionPlanner.Pick Choose(string frame) =>
        SelectionPlanner.Choose(frame, JevOptionEnumerator.Enumerate(frame));

    // The reported frame: three slimes on 1/2/1 hp attacking for 11/8/4, 1 energy, a Strike and a Slimed.
    private const string ThreeSlimes = """
        {"state":{"screen":"COMBAT","turn":5,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"43/80","block":0,"energy":1},
            "hand":[
              {"i":0,"line":"黏液 [1费]","card_id":"SLIMED","energy_cost":1,"playable":true,"targets":[]},
              {"i":1,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0,1,2]}],
            "enemies":[
              {"i":0,"hp":"1/28","block":0,"is_alive":true,"powers":[],"intents":[{"intent_type":"Attack","damage":11,"hits":1,"total_damage":11}]},
              {"i":1,"hp":"2/34","block":0,"is_alive":true,"powers":[],"intents":[{"intent_type":"Attack","damage":8,"hits":1,"total_damage":8}]},
              {"i":2,"hp":"1/7","block":0,"is_alive":true,"powers":[],"intents":[{"intent_type":"Attack","damage":4,"hits":1,"total_damage":4}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // True Grit's exhaust prompt, exactly as the screenshot showed it: 坚毅+, 黏液, 打击+.
    private const string ExhaustPrompt = """
        {"state":{"screen":"COMBAT","turn":5,"available_actions":["select_deck_card","save_and_quit"],
          "selection":{"kind":"combat_hand_select","prompt":"选择1张牌来消耗。","min":1,"max":1,"selected":0,"confirm":false,
            "cards":[
              {"i":0,"card_id":"TRUE_GRIT","name":"坚毅+","energy_cost":1,"line":"坚毅+ [1费]：获得9点格挡。 消耗1张牌。"},
              {"i":1,"card_id":"SLIMED","name":"黏液","energy_cost":1,"line":"黏液 [1费]"},
              {"i":2,"card_id":"STRIKE_IRONCLAD","name":"打击+","energy_cost":1,"line":"打击+ [1费]：造成9点伤害。"}]}},
         "available_actions":[{"name":"select_deck_card","requires_index":true}]}
        """;

    // A smith prompt: the Bash is the card worth upgrading.
    private const string UpgradePrompt = """
        {"state":{"screen":"REST","available_actions":["select_deck_card","save_and_quit"],
          "selection":{"kind":"deck_upgrade_select","prompt":"选择1张牌来升级。","min":1,"max":1,"selected":0,"confirm":false,
            "cards":[
              {"i":0,"card_id":"BASH","name":"痛击","energy_cost":2,"line":"痛击 [2费]：造成8点伤害。 给予2层易伤。"},
              {"i":1,"card_id":"SLIMED","name":"黏液","energy_cost":1,"line":"黏液 [1费]"},
              {"i":2,"card_id":"DEFEND_IRONCLAD","name":"防御","energy_cost":1,"line":"防御 [1费]：获得5点格挡。"}]}},
         "available_actions":[{"name":"select_deck_card","requires_index":true}]}
        """;

    // A prompt with no recognized verb: this planner must not invent a direction for it.
    private const string UnknownPrompt = """
        {"state":{"screen":"COMBAT","available_actions":["select_deck_card","save_and_quit"],
          "selection":{"kind":"combat_hand_select","prompt":"选择一张牌。","min":1,"max":1,"selected":0,"confirm":false,
            "cards":[
              {"i":0,"card_id":"BASH","name":"痛击","energy_cost":2,"line":"痛击 [2费]：造成8点伤害。"}]}},
         "available_actions":[{"name":"select_deck_card","requires_index":true}]}
        """;
}

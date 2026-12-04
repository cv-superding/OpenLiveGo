using STS2AIAgent.Agent;
using STS2AIAgent.Llm;

namespace STS2AIAgent.Tests;

/// <summary>
/// Ending the turn must not stand while a card play's own arithmetic is at least as good.
/// </summary>
/// <remarks>
/// Replaces the card-whitelist witness, which never fired on a live frame. Measured on the
/// 2026-12-03 build, that filter abstained on every real combat for four independent reasons at
/// once: the hand held <c>TAUNT</c> (not in the whitelist), the relic list held <c>GORGET</c>
/// (only <c>BURNING_BLOOD</c> was accepted), the first enemy carried <c>STRENGTH_POWER 3</c>, and
/// the player carried <c>PLATING_POWER</c> and <c>FRAIL_POWER</c>. Each condition was there to
/// avoid inventing a verdict about an unknown mechanic, so the filter was safe and completely
/// inert: Laya kept answering <c>end_turn</c> at 0.979 confidence with three energy and five
/// playable cards, and every such turn cost a 14k-token model fallback.
///
/// The arithmetic already knows enough without identifying any mechanic. If a play's stated
/// outcome loses no more HP than ending the turn and does something (damage, block, a kill),
/// then ending the turn is dominated and can be withheld. Anything unstated abstains, so an
/// unreadable card can never cause a suppression.
/// </remarks>
internal static class EndTurnDominanceTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("EndTurnDominance.BlockThatSavesHpSuppresses", () => Task.Run(BlockThatSavesHpSuppresses));
        yield return ("EndTurnDominance.AttackAtEqualLossSuppresses", () => Task.Run(AttackAtEqualLossSuppresses));
        yield return ("EndTurnDominance.WorseSurvivalKeepsEndTurn", () => Task.Run(WorseSurvivalKeepsEndTurn));
        yield return ("EndTurnDominance.UnstatedNeverSuppresses", () => Task.Run(UnstatedNeverSuppresses));
        yield return ("EndTurnDominance.NoEndTurnNothingToDo", () => Task.Run(NoEndTurnNothingToDo));
        yield return ("EndTurnDominance.EveryPlayableCardIsJudged", () => Task.Run(EveryPlayableCardIsJudged));
    }

    private static async Task BlockThatSavesHpSuppresses()
    {
        // 3 hp, 18 incoming. Defend blocks 3: loses 15 instead of 18.
        var decision = await Decide(TwoAttackers, "end_turn");

        Assert.Null(decision.Error);
        Assert.Equal("play_card", decision.Action);
        Assert.Equal(0, decision.CardIndex);
        Assert.Equal(LethalGate.EndTurnDominatedReason, decision.LethalGateReason);
        // end_turn was never offered, so the gate had nothing to override.
        Assert.Null(decision.LethalGateFrom);
    }

    private static async Task AttackAtEqualLossSuppresses()
    {
        // Strike does not stop the incoming, so it loses the same 18 hp as end_turn -- but it
        // deals damage, so ending the turn is still dominated.
        var decision = await Decide(AttackOnly, "end_turn");

        Assert.Null(decision.Error);
        Assert.Equal("play_card", decision.Action);
        Assert.Equal(LethalGate.EndTurnDominatedReason, decision.LethalGateReason);
    }

    private static async Task WorseSurvivalKeepsEndTurn()
    {
        // The only stated play loses more hp than ending the turn, so the turn still ends.
        var decision = await Decide(BlockTooSmall, "end_turn");

        Assert.Null(decision.Error);
        Assert.Equal("end_turn", decision.Action);
        Assert.Null(decision.LethalGateReason);
    }

    private static async Task UnstatedNeverSuppresses()
    {
        // An unreadable card states nothing, so it cannot be used as a reason to withhold end_turn.
        var decision = await Decide(UnreadableCard, "end_turn");

        Assert.Null(decision.Error);
        Assert.Equal("end_turn", decision.Action);
        Assert.Null(decision.LethalGateReason);
    }

    private static async Task NoEndTurnNothingToDo()
    {
        // A frame that offers no end_turn is left exactly as enumerated.
        var decision = await Decide(NoEndTurnOffered, "play_card:0");

        Assert.Null(decision.Error);
        Assert.Equal("play_card", decision.Action);
        Assert.Null(decision.LethalGateReason);
    }

    private static async Task EveryPlayableCardIsJudged()
    {
        // A card outside any whitelist is judged on its arithmetic like every other card.
        var decision = await Decide(ForeignCard, "end_turn");

        Assert.Null(decision.Error);
        Assert.Equal("play_card", decision.Action);
        Assert.Equal(LethalGate.EndTurnDominatedReason, decision.LethalGateReason);
    }

    private static Task<ExecutionDecision> Decide(string frame, string choice) =>
        new JevExecutionDecider(new FixedChoiceClient(choice), "local")
            .DecideAsync(frame, PlayStrategy.Default, CancellationToken.None);

    private const string TwoAttackers = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"30/87","block":0,"energy":3,"powers":[],"orbs":[],"pets":[]},
            "hand":[
              {"i":0,"line":"防御 [1费]：获得6点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"star_cost":0,"playable":true,"targets":[]}],
            "enemies":[
              {"i":0,"hp":"21/33","block":0,"alive":true,"hittable":true,"powers":["STRENGTH_POWER 3"],
               "intents":[{"intent_type":"Attack","damage":10,"hits":1,"total_damage":10}]},
              {"i":1,"hp":"12/24","block":0,"alive":true,"hittable":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":1,"hits":8,"total_damage":8}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    private const string AttackOnly = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"30/87","block":0,"energy":3,"powers":[],"orbs":[],"pets":[]},
            "hand":[
              {"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"star_cost":0,"playable":true,"targets":[0]}],
            "enemies":[
              {"i":0,"hp":"21/33","block":0,"alive":true,"hittable":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":18,"hits":1,"total_damage":18}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // The card costs 2 and gains 0 block: it takes strictly more hp than ending the turn.
    private const string BlockTooSmall = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"3/87","block":0,"energy":3,"powers":[],"orbs":[],"pets":[]},
            "hand":[
              {"i":0,"line":"挨打 [1费]：获得1点格挡。","card_id":"WHATEVER","energy_cost":1,"star_cost":0,"playable":true,"targets":[]}],
            "enemies":[
              {"i":0,"hp":"21/33","block":0,"alive":true,"hittable":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":18,"hits":1,"total_damage":18}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    private const string UnreadableCard = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"3/87","block":0,"energy":3,"powers":[],"orbs":[],"pets":[]},
            "hand":[
              {"i":0,"line":"Infernal Blade","card_id":"INFERNAL_BLADE","energy_cost":1,"star_cost":0,"playable":true,"targets":[]}],
            "enemies":[
              {"i":0,"hp":"21/33","block":0,"alive":true,"hittable":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":18,"hits":1,"total_damage":18}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    private const string NoEndTurnOffered = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card"],
          "combat":{"player":{"hp":"3/87","block":0,"energy":3,"powers":[],"orbs":[],"pets":[]},
            "hand":[
              {"i":0,"line":"防御 [1费]：获得3点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"star_cost":0,"playable":true,"targets":[]}],
            "enemies":[
              {"i":0,"hp":"21/33","block":0,"alive":true,"hittable":true,"powers":[],
               "intents":[{"intent_type":"Attack","damage":18,"hits":1,"total_damage":18}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true}]}
        """;

    // A card no whitelist has ever named, whose arithmetic is nonetheless fully stated.
    private const string ForeignCard = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"30/87","block":0,"energy":3,"powers":["PLATING_POWER 2","FRAIL_POWER 1 [debuff]"],"orbs":[],"pets":[]},
            "hand":[
              {"i":0,"line":"铁斩波 [1费]：获得5点格挡。","card_id":"IRON_WAVE","energy_cost":1,"star_cost":0,"playable":true,"targets":[]}],
            "enemies":[
              {"i":0,"hp":"21/33","block":0,"alive":true,"hittable":true,"powers":["STRENGTH_POWER 3"],
               "intents":[{"intent_type":"Attack","damage":18,"hits":1,"total_damage":18}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    private sealed class FixedChoiceClient : IJevClient
    {
        private readonly string _choice;

        public FixedChoiceClient(string choice) => _choice = choice;

        public Task<string> PingAsync(CancellationToken token) => Task.FromResult("ok");

        public Task<JevResponse> SystemOneAsync(JevRequest request, CancellationToken token) =>
            Task.FromResult(new JevResponse
            {
                Answers = new()
                {
                    ["action"] = new JevAnswer
                    {
                        Type = "choice", Choice = _choice, Confidence = 0.9,
                        Probabilities = new Dictionary<string, double> { [_choice] = 0.9 }
                    }
                }
            });
    }
}

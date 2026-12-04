using STS2AIAgent.Agent;
using STS2AIAgent.Llm;

namespace STS2AIAgent.Tests;

/// <summary>
/// A model choice whose own arithmetic says the player dies must not stand while another
/// option's arithmetic says the player lives.
/// </summary>
/// <remarks>
/// Adopted from <c>shoemoney/jev-the-spire2@f1f39304</c> <c>spire-demo/learning/lethal-gate.mjs</c>
/// after the live 2026-12-03 measurements showed why the confidence threshold cannot do this job.
/// On one frame at 3 HP facing 10 incoming, the highest-confidence reading (0.68) was
/// <c>end_turn</c>, i.e. certain death, while a low-confidence reading chose the block card. The
/// same options scored 0.135 to 0.616 purely by changing the wording of their descriptions, so a
/// per-id probability measures the shape of the prompt and not whether the move survives.
///
/// Arithmetic is the one signal that does not move with the prompt. The gate reads only the
/// outcome already attached to each option, both sides must be stated, and an unknown outcome is
/// never read as either safety or death.
/// </remarks>
internal static class LethalGateTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("LethalGate.RefusesStatedDeath", () => Task.Run(RefusesStatedDeath));
        yield return ("LethalGate.KeepsChosenSurvivor", () => Task.Run(KeepsChosenSurvivor));
        yield return ("LethalGate.NoStatedSurvivorStands", () => Task.Run(NoStatedSurvivorStands));
        yield return ("LethalGate.UnknownIsNotDeath", () => Task.Run(UnknownIsNotDeath));
        yield return ("LethalGate.UnknownIsNotSurvival", () => Task.Run(UnknownIsNotSurvival));
        yield return ("LethalGate.RanksLeastBadLoss", () => Task.Run(RanksLeastBadLoss));
        yield return ("LethalGate.TinyLossGapDoesNotMove", () => Task.Run(TinyLossGapDoesNotMove));
        yield return ("LethalGate.OnlyOnThisBoard", () => Task.Run(OnlyOnThisBoard));
    }

    private static async Task RefusesStatedDeath()
    {
        // 3 hp, 10 incoming. end_turn is certain death; Defend survives with 1 hp left.
        var decision = await Decide(LethalFrame, "end_turn");

        Assert.Null(decision.Error);
        Assert.Equal("play_card", decision.Action);
        Assert.Equal(1, decision.CardIndex);
        Assert.Equal(LethalGate.RefusedReason, decision.LethalGateReason);
        Assert.Equal("end_turn", decision.LethalGateFrom);
    }

    private static async Task KeepsChosenSurvivor()
    {
        // The chosen card survives, so there is no lethal forecast to refuse.
        var decision = await Decide(LethalFrame, "play_card:1");

        Assert.Equal("play_card", decision.Action);
        Assert.Equal(1, decision.CardIndex);
        Assert.Null(decision.LethalGateReason);
    }

    private static async Task NoStatedSurvivorStands()
    {
        // Every option states death: refusing one for another would be a guess, not a reading.
        var decision = await Decide(AllLethalFrame, "end_turn");

        Assert.Equal("end_turn", decision.Action);
        Assert.Null(decision.LethalGateReason);
    }

    private static async Task UnknownIsNotDeath()
    {
        // The chosen option's outcome cannot be computed, so it is not a stated death.
        var decision = await Decide(UnknownChosenFrame, "play_card:0");

        Assert.Equal("play_card", decision.Action);
        Assert.Null(decision.LethalGateReason);
    }

    private static async Task UnknownIsNotSurvival()
    {
        // The alternative's outcome is unknown, so it must never be treated as a proven survivor.
        var decision = await Decide(UnknownAlternativeFrame, "end_turn");

        Assert.Equal("end_turn", decision.Action);
        Assert.Null(decision.LethalGateReason);
    }

    private static async Task RanksLeastBadLoss()
    {
        // All options die, but end_turn loses 12 while Bash loses 8. Move to the smaller loss.
        var decision = await Decide(RankedLossFrame, "end_turn");

        Assert.Equal("play_card", decision.Action);
        Assert.Equal(0, decision.CardIndex);
        Assert.Equal(LethalGate.LossRankingReason, decision.LethalGateReason);
    }

    private static async Task TinyLossGapDoesNotMove()
    {
        // A 1 hp gap is inside the arithmetic's own noise, so the choice stands.
        var decision = await Decide(TinyLossGapFrame, "end_turn");

        Assert.Equal("end_turn", decision.Action);
        Assert.Null(decision.LethalGateReason);
    }

    private static async Task OnlyOnThisBoard()
    {
        // A choice the frame never offered is not moved anywhere.
        var decision = await Decide(LethalFrame, "play_card:9");

        Assert.Equal("jev chose an unknown option", decision.Error);
    }

    private static Task<ExecutionDecision> Decide(string frame, string choice) =>
        new JevExecutionDecider(new FixedChoiceClient(choice), "local")
            .DecideAsync(frame, PlayStrategy.Default, CancellationToken.None);

    // 3 hp / 0 block, one enemy attacking for 10. Defend gains 5 -> 8 taken -> hp -5? No: block 5
    // against 10 incoming is 5 taken, hp 3 -> -2. Defend is therefore lethal too, so this frame
    // carries two Defends for a real survivor instead.
    private const string LethalFrame = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":3,"max_hp":87,"block":0,"energy":3},
            "hand":[
              {"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[]},
              {"i":1,"line":"防御 [1费]：获得12点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[]}],
            "enemies":[{"i":0,"hp":21,"block":0,"alive":true,
              "intents":[{"intent_type":"Attack","damage":10,"hits":1,"total_damage":10}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    private const string AllLethalFrame = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":3,"max_hp":87,"block":0,"energy":3},
            "hand":[
              {"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[]}],
            "enemies":[{"i":0,"hp":21,"block":0,"alive":true,
              "intents":[{"intent_type":"Attack","damage":12,"hits":1,"total_damage":12}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // An unreadable effect line: no cost bracket, so no arithmetic is produced for the card.
    private const string UnknownChosenFrame = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":3,"max_hp":87,"block":0,"energy":3},
            "hand":[
              {"i":0,"line":"Infernal Blade","card_id":"INFERNAL_BLADE","energy_cost":1,"playable":true,"targets":[]},
              {"i":1,"line":"防御 [1费]：获得12点格挡。","card_id":"DEFEND_IRONCLAD","energy_cost":1,"playable":true,"targets":[]}],
            "enemies":[{"i":0,"hp":21,"block":0,"alive":true,
              "intents":[{"intent_type":"Attack","damage":12,"hits":1,"total_damage":12}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    private const string UnknownAlternativeFrame = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":3,"max_hp":87,"block":0,"energy":3},
            "hand":[
              {"i":0,"line":"Infernal Blade","card_id":"INFERNAL_BLADE","energy_cost":1,"playable":true,"targets":[]}],
            "enemies":[{"i":0,"hp":21,"block":0,"alive":true,
              "intents":[{"intent_type":"Attack","damage":12,"hits":1,"total_damage":12}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // Both stated deaths: end_turn loses 12, Bash gains 4 block so it loses 8.
    private const string RankedLossFrame = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":3,"max_hp":87,"block":0,"energy":3},
            "hand":[
              {"i":0,"line":"痛击 [2费]：获得4点格挡。","card_id":"BASH","energy_cost":2,"playable":true,"targets":[]}],
            "enemies":[{"i":0,"hp":21,"block":0,"alive":true,
              "intents":[{"intent_type":"Attack","damage":12,"hits":1,"total_damage":12}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // A 1 hp difference: the block card saves one more hp than ending the turn, which is inside
    // the planner's own rounding noise and therefore not a reason to move.
    private const string TinyLossGapFrame = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":3,"max_hp":87,"block":0,"energy":3},
            "hand":[
              {"i":0,"line":"痛击 [2费]：获得1点格挡。","card_id":"BASH","energy_cost":2,"playable":true,"targets":[]}],
            "enemies":[{"i":0,"hp":21,"block":0,"alive":true,
              "intents":[{"intent_type":"Attack","damage":12,"hits":1,"total_damage":12}]}]}},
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

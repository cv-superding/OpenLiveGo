using System.Text.Json;
using STS2AIAgent.Agent;
using STS2AIAgent.Llm;

namespace STS2AIAgent.Tests;

/// <summary>
/// Identical options must not split their probability into an artificial low confidence.
/// </summary>
/// <remarks>
/// The live 2026-12-03 run fell back to an 11k-token LLM turn on frames holding three copies of the
/// same card: the enumerator offered <c>play_card:0</c>, <c>play_card:1</c> and <c>play_card:2</c> as
/// separate criteria, the model split its probability across three interchangeable choices, and the
/// per-id peak fell under the acceptance threshold even though the model was certain about the play.
/// Which copy is played does not matter, so the decision is the equivalence class, and its confidence
/// is the class's total. The chosen id stays a real enumerated option, so execution is unchanged.
/// </remarks>
internal static class JevEquivalentOptionTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("JevEquivalent.SplitsAreSummed", () => Task.Run(SplitsAreSummed));
        yield return ("JevEquivalent.DistinctOptionsStaySeparate", () => Task.Run(DistinctOptionsStaySeparate));
    }

    private static async Task SplitsAreSummed()
    {
        // Three copies of one untargeted card plus end_turn, split .30/.30/.30/.10.
        var client = new SplitClient(new Dictionary<string, double>
        {
            ["play_card:0"] = 0.30, ["play_card:1"] = 0.30, ["play_card:2"] = 0.30, ["end_turn"] = 0.10
        }, "play_card:1");

        var decision = await new JevExecutionDecider(client, "jev")
            .DecideAsync(ThreeStrikes, PlayStrategy.Default, CancellationToken.None);

        Assert.Null(decision.Error);
        Assert.Equal("play_card", decision.Action);
        // The class total, not the single id's share: 0.90 rather than 0.30.
        Assert.True(decision.Confidence is { } c && Math.Abs(c - 0.90) < 0.001,
            $"expected the equivalence class total 0.90, got {decision.Confidence}");
        // end_turn keeps its own probability.
        Assert.True(decision.Probabilities is { } p && Math.Abs(p["end_turn"] - 0.10) < 0.001,
            "an option with no equivalent must keep its own probability");
        // The executed id is still one the frame offered.
        Assert.True(decision.CardIndex is 0 or 1 or 2);
    }

    private static async Task DistinctOptionsStaySeparate()
    {
        // A strike and a defend are not interchangeable even at the same cost.
        var client = new SplitClient(new Dictionary<string, double>
        {
            ["play_card:0"] = 0.35, ["play_card:1"] = 0.45, ["end_turn"] = 0.20
        }, "play_card:1");

        var decision = await new JevExecutionDecider(client, "jev")
            .DecideAsync(TwoDifferentCards, PlayStrategy.Default, CancellationToken.None);

        Assert.Null(decision.Error);
        Assert.True(decision.Confidence is { } c && Math.Abs(c - 0.45) < 0.001,
            $"different cards must not be merged, got {decision.Confidence}");
    }

    private const string ThreeStrikes = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"hand":[
            {"i":0,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","energy_cost":1,"star_cost":0,"playable":true,"targets":[]},
            {"i":1,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","energy_cost":1,"star_cost":0,"playable":true,"targets":[]},
            {"i":2,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","energy_cost":1,"star_cost":0,"playable":true,"targets":[]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    private const string TwoDifferentCards = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"hand":[
            {"i":0,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。","energy_cost":1,"star_cost":0,"playable":true,"targets":[]},
            {"i":1,"card_id":"DEFEND_IRONCLAD","line":"防御 [1费]：获得5点格挡。","energy_cost":1,"star_cost":0,"playable":true,"targets":[]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    private sealed class SplitClient : IJevClient
    {
        private readonly Dictionary<string, double> _probabilities;
        private readonly string _choice;

        public SplitClient(Dictionary<string, double> probabilities, string choice)
        {
            _probabilities = probabilities;
            _choice = choice;
        }

        public Task<string> PingAsync(CancellationToken token) => Task.FromResult("ok");

        public Task<JevResponse> SystemOneAsync(JevRequest request, CancellationToken token) =>
            Task.FromResult(new JevResponse
            {
                Answers = new()
                {
                    ["action"] = new JevAnswer
                    {
                        Type = "choice", Choice = _choice,
                        Probabilities = new Dictionary<string, double>(_probabilities),
                        Confidence = _probabilities[_choice]
                    }
                }
            });
    }
}

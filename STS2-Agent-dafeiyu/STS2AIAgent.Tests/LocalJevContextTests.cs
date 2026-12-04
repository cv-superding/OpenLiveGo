using System.Text.Json;
using System.Text.Json.Nodes;
using STS2AIAgent.Agent;
using STS2AIAgent.Llm;

namespace STS2AIAgent.Tests;

internal static class LocalJevContextTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("LocalJev.RealStateReachesModel", RealStateReachesModel);
        yield return ("LocalJev.StateIsBounded", StateIsBounded);
        yield return ("LocalJev.ShortQuestion", ShortQuestion);
        yield return ("LocalJev.ShortWireIdsRoundTrip", ShortWireIdsRoundTrip);
        yield return ("LocalJev.LiveStateSensitivity", LiveStateSensitivity);
        yield return ("LocalJev.CompactPowersAndCriticalFactsSurvive", CompactPowersAndCriticalFactsSurvive);
        yield return ("LocalJev.RawPowersRemainStructured", RawPowersRemainStructured);
        yield return ("LocalJev.CrowdedCombatKeepsCriticalFacts", CrowdedCombatKeepsCriticalFacts);
        yield return ("LocalJev.SceneRowsUseWholeStateBudget", SceneRowsUseWholeStateBudget);
        yield return ("LocalJev.OversizedScalarsCannotOverflow", OversizedScalarsCannotOverflow);
        yield return ("LocalJev.WrongKindsDoNotThrow", WrongKindsDoNotThrow);
    }

    /// <summary>
    /// The projection still carries the combat facts a model would need.
    /// </summary>
    /// <remarks>
    /// This used to drive a decider and read the request it built. Combat now goes to
    /// <see cref="CombatPlanner"/> instead of a model, so the decider no longer issues a request for
    /// these frames -- but the projection is still the thing under test, and it is still used for
    /// every non-combat screen. Asserting on it directly keeps the original intent without depending
    /// on which component happens to consume it.
    /// </remarks>
    private static Task RealStateReachesModel()
    {
        var state = LocalJevContext.Build(Frame).ToJsonString();
        Assert.Contains("7/80", state);
        Assert.Contains("23", state);
        Assert.Contains("6 dmg", state);
        return Task.CompletedTask;
    }

    private static Task StateIsBounded()
    {
        var root = JsonNode.Parse(Frame)!;
        root["state"]!["run"] = new JsonObject { ["deck"] = new string('x', 20000) };
        var state = LocalJevContext.Build(root.ToJsonString()).ToJsonString();
        Assert.True(state.Length <= 1400,
            "local state must fit the bounded embedding batch, not forward the deck catalog");
        Assert.Contains("7/80", state);
        return Task.CompletedTask;
    }

    private static Task ShortQuestion()
    {
        var question = LocalJevContext.Question(
            new PlayStrategy { Goal = "survive", Instructions = new string('x', 5000) });
        Assert.True(question.Length <= 160, "Laya's short head must not be spent on a playbook");
        Assert.Contains("survive", question);
        return Task.CompletedTask;
    }

    private static async Task ShortWireIdsRoundTrip()
    {
        // A non-combat frame still reaches the model, which is where the wire aliases matter.
        var client = new Capture { AnswerWithWireId = true };
        var decision = await new JevExecutionDecider(client, "local", compactLocalState: true)
            .DecideAsync(NonCombatFrame, PlayStrategy.Default, CancellationToken.None);
        var criteria = JsonSerializer.SerializeToElement(client.Request!.Questions["action"].Criteria);
        Assert.True(criteria.EnumerateObject().All(p => p.Name.Length <= 2),
            "long machine action ids consume Laya's option budget before its description");
        Assert.Null(decision.Error);
        Assert.Equal("choose_map_node", decision.Action);
        Assert.True(decision.Probabilities!.Count > 0);
    }

    private static Task CompactPowersAndCriticalFactsSurvive()
    {
        var state = LocalJevContext.Build("""
            {"state":{"screen":"COMBAT","combat":{
              "player":{"hp":"7/80","block":4,"energy":2,"stars":1,"focus":3,
                "powers":["Strength 2","Weak 1"],"orbs":["Lightning 3"],"pets":["Osty 5/10"],
                "pet_missing":false,"cards_played_this_turn":4,"attacks_played_this_turn":2,"skills_played_this_turn":1},
              "enemies":[{"i":0,"hp":"12/12","alive":true,"hittable":false,"powers":["Intangible 1"]}]}}}
            """);
        Assert.Equal("Strength 2", state["player"]!["powers"]![0]!.GetValue<string>());
        Assert.Equal("Intangible 1", state["enemies"]![0]!["powers"]![0]!.GetValue<string>());
        Assert.Equal(3, state["player"]!["focus"]!.GetValue<int>());
        Assert.Equal("Lightning 3", state["player"]!["orbs"]![0]!.GetValue<string>());
        Assert.Equal("Osty 5/10", state["player"]!["pets"]![0]!.GetValue<string>());
        Assert.Equal(false, state["player"]!["pet_missing"]!.GetValue<bool>());
        Assert.Equal(4, state["player"]!["cards_played_this_turn"]!.GetValue<int>());
        Assert.Equal(2, state["player"]!["attacks_played_this_turn"]!.GetValue<int>());
        Assert.Equal(1, state["player"]!["skills_played_this_turn"]!.GetValue<int>());
        Assert.Equal(false, state["enemies"]![0]!["hittable"]!.GetValue<bool>());
        Assert.True(state.ToJsonString().Length <= 1400);
        return Task.CompletedTask;
    }

    private static Task RawPowersRemainStructured()
    {
        var state = LocalJevContext.Build("""
            {"screen":"COMBAT","combat":{"player":{"powers":[{"power_id":"STRENGTH","amount":2,"description":"catalog"}]},
              "enemies":[{"index":0,"powers":[{"id":"INTANGIBLE","amount":1}]}]}}
            """);
        Assert.Equal("STRENGTH", state["player"]!["powers"]![0]!["power_id"]!.GetValue<string>());
        Assert.Equal(2, state["player"]!["powers"]![0]!["amount"]!.GetValue<int>());
        Assert.Equal("INTANGIBLE", state["enemies"]![0]!["powers"]![0]!["id"]!.GetValue<string>());
        Assert.False(state.ToJsonString().Contains("catalog", StringComparison.Ordinal));
        return Task.CompletedTask;
    }

    private static Task CrowdedCombatKeepsCriticalFacts()
    {
        var frame = JsonNode.Parse(Frame)!;
        var combat = frame["state"]!["combat"]!;
        combat["end_turn_will_kill_player"] = true;
        combat["action_readiness"] = new JsonObject { ["can_use_combat_actions"] = true, ["local_ready_to_end_turn"] = false };
        combat["player"]!["powers"] = new JsonArray("Weak 2");
        frame["state"]!["run"] = new JsonObject { ["hp"] = "7/80", ["gold"] = 99 };
        var hand = new JsonArray();
        for (var i = 0; i < 80; i++)
            hand.Add(new JsonObject { ["i"] = i, ["line"] = "Strike 1 energy: " + new string('x', 55), ["playable"] = true });
        combat["hand"] = hand;
        var state = LocalJevContext.Build(frame.ToJsonString());
        Assert.Equal(true, state["end_turn_will_kill_player"]!.GetValue<bool>());
        Assert.Equal(true, state["action_readiness"]!["can_use_combat_actions"]!.GetValue<bool>());
        Assert.Equal("Weak 2", state["player"]!["powers"]![0]!.GetValue<string>());
        Assert.Equal(99, state["run"]!["gold"]!.GetValue<int>());
        Assert.True(state.ToJsonString().Length <= 1400);
        Assert.True(state["hand"] is JsonArray { Count: > 0 });
        return Task.CompletedTask;
    }

    private static Task SceneRowsUseWholeStateBudget()
    {
        var frame = new JsonObject
        {
            ["screen"] = "EVENT",
            ["run"] = new JsonObject { ["hp"] = "7/80", ["gold"] = 99 },
            ["event"] = new JsonObject { ["options"] = new JsonArray(
                new JsonObject { ["i"] = 0, ["line"] = new string('x', 1320) },
                new JsonObject { ["i"] = 1, ["line"] = "Heal 7" }) }
        };
        var state = LocalJevContext.Build(frame.ToJsonString());
        Assert.NotNull(state["event"]);
        Assert.Equal("Heal 7", state["event"]!["options"]![0]!["line"]!.GetValue<string>());
        Assert.Equal(1, state["event"]!["options_omitted"]!.GetValue<int>());
        Assert.Equal(99, state["run"]!["gold"]!.GetValue<int>());
        Assert.True(state.ToJsonString().Length <= 1400);
        return Task.CompletedTask;
    }

    private static Task OversizedScalarsCannotOverflow()
    {
        var frame = JsonNode.Parse(Frame)!;
        frame["state"]!["screen"] = new string('界', 5000);
        frame["state"]!["combat"]!["player"]!["hp"] = new string('x', 5000);
        var state = LocalJevContext.Build(frame.ToJsonString());
        Assert.True(state.ToJsonString().Length <= 1400, "all scalar copies must share the root state budget");
        Assert.Equal(2, state["player"]!["energy"]!.GetValue<int>());
        return Task.CompletedTask;
    }

    private static Task WrongKindsDoNotThrow()
    {
        foreach (var json in new[] { "[]", "42", "null", "\"text\"" })
            Assert.Equal(0, ((JsonObject)LocalJevContext.Build(json)).Count);
        var state = LocalJevContext.Build("""
            {"screen":{"catalog":"bad"},"combat":{"player":{"hp":[],"block":{},"energy":2,"powers":[null,7,{},"Weak 1"]},
              "enemies":[null,7,{"i":0,"intents":[null,7,{}]}]}}
            """);
        Assert.Null(state["screen"]);
        Assert.Null(state["player"]!["hp"]);
        Assert.Equal(2, state["player"]!["energy"]!.GetValue<int>());
        Assert.Equal("Weak 1", state["player"]!["powers"]![0]!.GetValue<string>());
        return Task.CompletedTask;
    }

    private static async Task LiveStateSensitivity()
    {
        var url = Environment.GetEnvironmentVariable("STS2_JEV_CONTEXT_LIVE_URL");
        if (string.IsNullOrWhiteSpace(url)) { Console.WriteLine("SKIP LocalJev live state comparison: opt-in URL unset"); return; }
        var client = new JevClient(url, "", "local", maxRetries: 0, requestTimeout: TimeSpan.FromSeconds(20));
        var decider = new JevExecutionDecider(client, "local", compactLocalState: true);
        var safe = await decider.DecideAsync(Frame.Replace("7/80", "80/80").Replace("\"block\":4", "\"block\":100"), PlayStrategy.Default, CancellationToken.None);
        var lethal = await decider.DecideAsync(Frame.Replace("7/80", "1/80").Replace("\"block\":4", "\"block\":0"), PlayStrategy.Default, CancellationToken.None);
        Assert.Null(safe.Error);
        Assert.Null(lethal.Error);
        Assert.NotNull(safe.DangerScore);
        Assert.NotNull(lethal.DangerScore);
        Console.WriteLine($"LOCAL_CONTEXT_LIVE safe_danger={safe.DangerScore:0.000} lethal_danger={lethal.DangerScore:0.000} safe_ms={safe.JevElapsedMilliseconds} lethal_ms={lethal.JevElapsedMilliseconds} tokens={safe.Usage?.PromptTokens}/{lethal.Usage?.PromptTokens}");
        // Wiring contract: the projected state must reach the model, so the score cannot stay at the
        // empty-state constant. Model accuracy is NOT asserted here -- Laya has been measured to rank a
        // safe frame as more dangerous than a lethal one, and that limitation is recorded in the
        // plugin README rather than hidden behind a green test.
        Assert.True(Math.Abs(lethal.DangerScore!.Value - safe.DangerScore!.Value) > 0.1,
            $"state did not reach the model: safe={safe.DangerScore}, lethal={lethal.DangerScore}");
        if (lethal.DangerScore <= safe.DangerScore)
        {
            Console.WriteLine("LOCAL_CONTEXT_LIVE_QUALITY known limitation: Laya ranked the lethal frame no higher than the safe one.");
        }
    }

    private const string Frame = """
        {"state":{"screen":"COMBAT","turn":2,"combat":{
          "player":{"hp":"7/80","block":4,"energy":2},
          "enemies":[{"i":0,"name":"Louse","hp":"12/12","block":3,"alive":true,
             "intents":[{"type":"Attack","total_damage":23}]}],
          "hand":[{"i":0,"line":"Strike [1] 6 dmg","playable":true,"targets":[0]}]}},
         "available_actions":["play_card","end_turn"]}
        """;

    // A map frame: not combat, so it still reaches the model and exercises the wire aliases.
    private const string NonCombatFrame = """
        {"state":{"screen":"MAP","run":{"hp":"7/80","floor":3},
          "map":{"options":[{"i":0,"line":"Monster"},{"i":1,"line":"Elite"},{"i":2,"line":"Rest"}]}},
         "available_actions":["choose_map_node"]}
        """;

    private sealed class Capture : IJevClient
    {
        public JevRequest? Request { get; private set; }
        public bool AnswerWithWireId { get; init; }
        public Task<string> PingAsync(CancellationToken token) => Task.FromResult("ok");
        public Task<JevResponse> SystemOneAsync(JevRequest request, CancellationToken token)
        {
            Request = request;
            var key = AnswerWithWireId ? "A" : JsonSerializer.SerializeToElement(request.Questions["action"].Criteria).EnumerateObject().First().Name;
            return Task.FromResult(new JevResponse
            {
                Answers = new() { ["action"] = new JevAnswer { Type = "choice", Choice = key, Confidence = 0.9,
                    Probabilities = new() { [key] = 0.9 } } }
            });
        }
    }
}

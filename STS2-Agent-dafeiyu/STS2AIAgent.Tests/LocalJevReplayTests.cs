using System.Text.Json;
using System.Text.Json.Nodes;
using STS2AIAgent.Agent;
using STS2AIAgent.Llm;

namespace STS2AIAgent.Tests;

internal static class LocalJevReplayTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("LocalJev.SavedCombatReplay", Replay);
        yield return ("LocalJev.CandidateBudget", CandidateBudget);
    }

    private static async Task CandidateBudget()
    {
        var targets = string.Join(",", Enumerable.Range(0, 48));
        var frame = "{\"state\":{\"screen\":\"COMBAT\",\"combat\":{\"hand\":[{\"i\":0,\"line\":\"Strike 6 dmg\",\"playable\":true,\"targets\":[" + targets + "]}]}},\"available_actions\":[\"play_card\"]}";
        var localClient = new BudgetClient();
        var local = await new JevExecutionDecider(localClient, "local", compactLocalState: true)
            .DecideAsync(frame, PlayStrategy.Default, CancellationToken.None);
        Assert.Equal(0, localClient.Calls, "oversized local candidate heads must not consume the state/batch budget");
        Assert.Contains("candidate", local.Error);
        Assert.Equal(0, local.RequestsSpent);
        var hostedClient = new BudgetClient();
        var hosted = await new JevExecutionDecider(hostedClient, "hosted")
            .DecideAsync(frame, PlayStrategy.Default, CancellationToken.None);
        Assert.Null(hosted.Error);
        Assert.Equal(48, hostedClient.OptionCount);
    }

    private sealed class BudgetClient : IJevClient
    {
        public int Calls { get; private set; }
        public int OptionCount { get; private set; }
        public Task<string> PingAsync(CancellationToken token) => Task.FromResult("ok");
        public Task<JevResponse> SystemOneAsync(JevRequest request, CancellationToken token)
        {
            Calls++;
            var options = JsonSerializer.SerializeToElement(request.Questions["action"].Criteria).EnumerateObject().ToArray();
            OptionCount = options.Length;
            return Task.FromResult(new JevResponse { Answers = new() { ["action"] = new JevAnswer { Type = "choice", Choice = options[0].Name, Confidence = 0.9 } } });
        }
    }

    private static async Task Replay()
    {
        var folder = Environment.GetEnvironmentVariable("STS2_JEV_REPLAY_DIR");
        var url = Environment.GetEnvironmentVariable("STS2_JEV_CONTEXT_LIVE_URL");
        if (string.IsNullOrWhiteSpace(folder) || string.IsNullOrWhiteSpace(url))
        {
            Console.WriteLine("SKIP saved replay: local inference URL/replay directory unset");
            return;
        }
        var client = new JevClient(url, "", "local", maxRetries: 0, requestTimeout: TimeSpan.FromSeconds(20));
        var decider = new JevExecutionDecider(client, "local", compactLocalState: true);
        var seen = new HashSet<string>(StringComparer.Ordinal);
        var tested = 0;
        foreach (var path in Directory.EnumerateFiles(folder, "*.json").OrderBy(p => p, StringComparer.Ordinal))
        {
            if (tested >= 12) break;
            JsonNode? data;
            try { data = JsonNode.Parse(await File.ReadAllTextAsync(path)); }
            catch (JsonException) { continue; }
            if (data is not JsonObject envelope) continue;
            data = envelope["data"] ?? envelope;
            if (data is not JsonObject obj) continue;
            var state = (obj["state"] ?? obj["agent_view"] ?? obj).DeepClone();
            if (state?["screen"]?.GetValue<string>() != "COMBAT" || state["combat"] is not JsonObject combat
                || combat["action_readiness"]?["can_use_combat_actions"]?.GetValue<bool>() == false) continue;
            var actions = (obj["available_actions"] ?? state["available_actions"])?.DeepClone();
            var frame = new JsonObject { ["state"] = state, ["available_actions"] = actions }.ToJsonString();
            if (JevOptionEnumerator.Enumerate(frame).Count == 0 || !seen.Add(frame)) continue;
            tested++;
            var choice = await decider.DecideAsync(frame, PlayStrategy.Default, CancellationToken.None);
            Console.WriteLine($"LOCAL_REPLAY fixture={Path.GetFileName(path)} action={choice.Action} card={choice.CardIndex} target={choice.TargetIndex} confidence={choice.Confidence:0.000} ms={choice.JevElapsedMilliseconds} tokens={choice.Usage?.PromptTokens} options={choice.OfferedOptionIds?.Count} error={choice.Error ?? "none"}");
            Assert.Null(choice.Error);
            Assert.True(choice.OfferedOptionIds is { Count: > 0 });
        }
        Assert.True(tested > 0, "replay directory must contain an actionable recorded combat frame");
    }
}

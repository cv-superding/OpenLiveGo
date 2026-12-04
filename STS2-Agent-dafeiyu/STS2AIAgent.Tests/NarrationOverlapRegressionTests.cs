using System.Text.Json;
using STS2AIAgent.Agent;
using STS2AIAgent.Config;
using STS2AIAgent.Llm;

namespace STS2AIAgent.Tests;

internal static class NarrationOverlapRegressionTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("NarrationOverlap.ExplicitModeSurvivesClone", () => Task.Run(ExplicitModeSurvivesClone));
        yield return ("NarrationOverlap.StartBudgetSurvivesClone", () => Task.Run(StartBudgetSurvivesClone));
        yield return ("NarrationOverlap.WaitsForStartNotSpeechFinish", WaitsForStartNotSpeechFinish);
        yield return ("NarrationOverlap.FailOpenDoesNotReplay", FailOpenDoesNotReplay);
        yield return ("NarrationOverlap.CallerCancellationPreventsAction", CallerCancellationPreventsAction);
        yield return ("NarrationOverlap.ScopeCancelsOldAndKeepsLatestPending", ScopeCancelsOldAndKeepsLatestPending);
        yield return ("NarrationOverlap.CapturedSnapshotIdentity", CapturedSnapshotIdentity);
        yield return ("NarrationOverlap.LowValueSkipsTransport", LowValueSkipsTransport);
    }

    // Unknown JSON fields intentionally compile on the pre-fix model. Red must be behavioral,
    // not a reference to a new setting/type that has not been implemented yet.
    private static AgentSettings Settings(bool fluid = true, int budget = 60)
    {
        var settings = JsonSerializer.Deserialize<AgentSettings>("{\"NarrationOverlapEnabled\":true,\"NarrationStartBudgetMs\":" + budget
            + ",\"FluidPlayEnabled\":" + (fluid ? "true" : "false") + "}")!;
        settings.EnsureValidShape();
        return settings;
    }

    private static void ExplicitModeSurvivesClone()
    {
        Assert.Equal("before", new AgentSettings().ResolveNarrationMode());
        Assert.Equal("fluidafter", new AgentSettings { FluidPlayEnabled = true }.ResolveNarrationMode());
        Assert.Equal("overlap", SettingsClone.Clone(Settings()).ResolveNarrationMode());
    }

    private static void StartBudgetSurvivesClone()
    {
        using var clone = JsonDocument.Parse(JsonSerializer.Serialize(SettingsClone.Clone(Settings(budget: 87))));
        Assert.True(clone.RootElement.TryGetProperty("NarrationStartBudgetMs", out var budget),
            "The editor clone must retain the explicit overlap start deadline.");
        Assert.Equal(87, budget.GetInt32());
    }

    private static TaskCompletionSource Signal() => new(TaskCreationOptions.RunContinuationsAsynchronously);
    private static async Task WaitsForStartNotSpeechFinish()
    {
        var requested = Signal();
        var audioStarted = Signal();
        var speechFinished = Signal();
        await using var dispatcher = new NarrationDispatcher(async (_, token) =>
        {
            requested.TrySetResult();
            await audioStarted.Task.WaitAsync(token);
            // HTTP overlap ACK is released at the first audio event, not speech completion.
        });
        var bridge = new Bridge();
        var turn = Loop(bridge, dispatcher, Settings(budget: 500)).PlayOnceAsync(CancellationToken.None);
        try
        {
            await requested.Task.WaitAsync(TimeSpan.FromSeconds(3));
            Assert.Equal(0, bridge.Acts);
            audioStarted.TrySetResult();
            var result = await turn.WaitAsync(TimeSpan.FromSeconds(3));
            Assert.Equal(1, bridge.Acts);
            Assert.Equal("play_card", result.Acted);
            Assert.False(speechFinished.Task.IsCompleted, "Action should overlap the remaining speech.");
        }
        finally
        {
            audioStarted.TrySetResult();
            await turn.WaitAsync(TimeSpan.FromSeconds(3));
        }
    }

    private static async Task FailOpenDoesNotReplay()
    {
        var requested = Signal();
        var unresponsiveNarrator = Signal();
        await using var dispatcher = new NarrationDispatcher(async (_, _) =>
        {
            requested.TrySetResult();
            // A transport that ignores cancellation must not hold or replay the game action.
            await unresponsiveNarrator.Task;
        });
        var bridge = new Bridge();
        var turn = Loop(bridge, dispatcher, Settings(fluid: false)).PlayOnceAsync(CancellationToken.None);
        try
        {
            await requested.Task.WaitAsync(TimeSpan.FromSeconds(3));
            await Task.WhenAny(turn, Task.Delay(350));
            Assert.True(turn.IsCompleted, "The 60ms audio-start budget must fail open even if transport ignores cancellation.");
            var result = await turn;
            Assert.Equal("play_card", result.Acted);
            Assert.Equal(1, bridge.Acts);
            unresponsiveNarrator.TrySetResult();
            await dispatcher.Completion.WaitAsync(TimeSpan.FromSeconds(3));
            Assert.Equal(1, bridge.Acts);
        }
        finally
        {
            unresponsiveNarrator.TrySetResult();
            await turn.WaitAsync(TimeSpan.FromSeconds(3));
        }
    }

    private static async Task CallerCancellationPreventsAction()
    {
        var requested = Signal();
        await using var dispatcher = new NarrationDispatcher(async (_, token) =>
        {
            requested.TrySetResult();
            await Task.Delay(Timeout.InfiniteTimeSpan, token);
        });
        using var cancellation = new CancellationTokenSource();
        var bridge = new Bridge();
        var turn = Loop(bridge, dispatcher, Settings(fluid: false, budget: 500)).PlayOnceAsync(cancellation.Token);
        await requested.Task.WaitAsync(TimeSpan.FromSeconds(3));
        cancellation.Cancel();
        try { await turn; throw new Exception("Expected caller cancellation before action"); }
        catch (OperationCanceledException) when (cancellation.IsCancellationRequested) { }
        Assert.Equal(0, bridge.Acts);
    }

    private static async Task ScopeCancelsOldAndKeepsLatestPending()
    {
        var entered = Signal();
        var cancelled = Signal();
        var release = Signal();
        var seen = new List<string>();
        await using var dispatcher = new NarrationDispatcher(async (message, token) =>
        {
            lock (seen) seen.Add(message.Action);
            if (message.Action == "old")
            {
                entered.TrySetResult();
                using var registration = token.Register(() => cancelled.TrySetResult());
                await release.Task;
            }
        });
        dispatcher.ObserveScope("run-a", true);
        dispatcher.Enqueue(new NarrationMessage("old", null, null, null, "public reason"));
        await entered.Task.WaitAsync(TimeSpan.FromSeconds(3));
        dispatcher.Enqueue(new NarrationMessage("stale", null, null, null, null));
        dispatcher.ObserveScope("run-b", true);
        await cancelled.Task.WaitAsync(TimeSpan.FromSeconds(3));
        dispatcher.Enqueue(new NarrationMessage("superseded", null, null, null, null));
        dispatcher.Enqueue(new NarrationMessage("latest", null, null, null, null));
        release.TrySetResult();
        await dispatcher.Completion.WaitAsync(TimeSpan.FromSeconds(3));
        lock (seen) Assert.Equal("old,latest", string.Join(',', seen));
    }

    private static async Task CapturedSnapshotIdentity()
    {
        NarrationMessage? captured = null;
        await using var dispatcher = new NarrationDispatcher((message, _) =>
        {
            captured = message;
            return Task.CompletedTask;
        });
        var bridge = new Bridge();
        await Loop(bridge, dispatcher, Settings(fluid: false)).PlayOnceAsync(CancellationToken.None);
        Assert.NotNull(captured);
        var payload = JsonSerializer.SerializeToElement(captured);
        Assert.True(payload.TryGetProperty("ActionId", out var id), "Overlap requires an opaque action identity.");
        Assert.True(!string.IsNullOrWhiteSpace(id.GetString()));
        Assert.Equal("overlap-run", payload.GetProperty("RunId").GetString());
        Assert.Equal("STRIKE", payload.GetProperty("CardId").GetString());
        Assert.Equal("Strike", payload.GetProperty("CardName").GetString());
        Assert.Equal("JAW_2", payload.GetProperty("TargetId").GetString());
        Assert.Equal("Jaw", payload.GetProperty("TargetName").GetString());
        Assert.Equal("COMBAT", payload.GetProperty("Screen").GetString());
        Assert.Equal(1, payload.GetProperty("Turn").GetInt32());
        Assert.True(!string.IsNullOrWhiteSpace(payload.GetProperty("StateFingerprint").GetString()));
        Assert.Equal(1, bridge.Acts);
    }

    private static async Task LowValueSkipsTransport()
    {
        var sends = 0;
        await using var dispatcher = new NarrationDispatcher((_, _) =>
        {
            Interlocked.Increment(ref sends);
            return Task.CompletedTask;
        });
        var bridge = new Bridge();
        var loop = Loop(bridge, dispatcher, Settings(fluid: false));
        await loop.PlayOnceAsync(CancellationToken.None);
        await loop.PlayOnceAsync(CancellationToken.None);
        Assert.Equal(2, bridge.Acts);
        Assert.Equal(1, sends, "A second ordinary card in the same captured turn must skip narration entirely.");
    }

    private static AgentLoop Loop(Bridge bridge, NarrationDispatcher dispatcher, AgentSettings settings) =>
        new(bridge, new Client(), () => settings, narration: dispatcher)
        {
            GuidanceSource = _ => Task.FromResult<ViewerGuidance?>(null)
        };

    private sealed class Client : ILlmClientFactory, ILlmClient
    {
        public ILlmClient Create(LlmEndpoint endpoint, TimeSpan? requestTimeout = null) => this;
        public Task<LlmCompletion> CompleteAsync(LlmRequest request, CancellationToken token) => Task.FromResult(new LlmCompletion
        {
            ToolCalls = new[] { new LlmToolCall { Id = "narrated-act", Name = "act", ArgumentsJson = """{"action":"play_card","card_index":4,"target_index":2,"reason":"First turn attack"}""" } }
        });
        public Task<string> PingAsync(string model, CancellationToken token) => throw new InvalidOperationException("Offline fixture");
        public Task<bool> ProbeToolCallingAsync(string model, LlmTool tool, string prompt, CancellationToken token) => throw new InvalidOperationException("Offline fixture");
    }

    private sealed class Bridge : IGameBridge
    {
        public int Acts { get; private set; }
        private const string State = """{"screen":"COMBAT","run_id":"overlap-run","turn":1,"available_actions":["play_card"],"combat":{"hand":[{"i":4,"card_id":"STRIKE","name":"Strike","line":"Strike","playable":true,"target":"enemy","targets":[2]}],"enemies":[{"i":2,"enemy_id":"JAW_2","name":"Jaw","alive":true,"hittable":true}]}}""";
        private const string Actions = """[{"name":"play_card","requires_index":true}]""";
        public Task<string> GetCompactStateJsonAsync(CancellationToken token) => Task.FromResult(State);
        public Task<string> GetRawStateJsonAsync(CancellationToken token) => Task.FromResult(State);
        public Task<string> GetAvailableActionsJsonAsync(CancellationToken token) => Task.FromResult(Actions);
        public Task<string> GetActionSnapshotJsonAsync(CancellationToken token) => Task.FromResult("{\"state\":" + State + ",\"available_actions\":" + Actions + "}");
        public Task<string> GetScreenAsync(CancellationToken token) => Task.FromResult("COMBAT");
        public Task<string> ActAsync(string action, int? cardIndex, int? targetIndex, int? optionIndex, int? x, int? y, string? tool, CancellationToken token, bool rawState = false)
        {
            token.ThrowIfCancellationRequested();
            Acts++;
            return Task.FromResult("""{"status":"completed","stable":true}""");
        }
        public Task<bool> WaitUntilActionableAsync(TimeSpan timeout, CancellationToken token) => Task.FromResult(true);
        public Task<string> GetGameDataItemJsonAsync(string collection, string itemId, CancellationToken token) => Task.FromResult("null");
        public Task<string> GetGameDataItemsJsonAsync(string collection, IReadOnlyList<string> itemIds, CancellationToken token) => Task.FromResult("{}");
        public Task<string> GetRelevantGameDataJsonAsync(string collection, IReadOnlyList<string> itemIds, CancellationToken token) => Task.FromResult("{}");
        public Task<byte[]?> CaptureScreenshotJpegAsync(CancellationToken token) => throw new InvalidOperationException("Offline fixture");
    }
}

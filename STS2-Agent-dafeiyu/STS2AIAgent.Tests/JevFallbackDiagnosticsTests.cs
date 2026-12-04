using System.Reflection;
using System.Text.Json;
using STS2AIAgent.Agent;
using STS2AIAgent.Config;
using STS2AIAgent.Llm;

namespace STS2AIAgent.Tests;

internal static class JevFallbackDiagnosticsTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("JevDiagnostics.LowConfidence", LowConfidenceSurvivesModelFallback);
        yield return ("JevDiagnostics.ProviderErrorRedacted", ProviderErrorIsSanitizedBeforeFallback);
        yield return ("JevDiagnostics.ActionRejected", RejectedActionKeepsItsOwnIdentity);
        yield return ("JevDiagnostics.PrecompletionFailure", PrecompletionFailureRetainsAttempt);
        yield return ("JevDiagnostics.CanceledFallback", CanceledFallbackRetainsAttempt);
        yield return ("JevDiagnostics.AcceptedPending", AcceptedPendingCancellationStaysAccepted);
        yield return ("JevDiagnostics.ExecutionException", ExecutionExceptionKeepsExistingStopSemantics);
        yield return ("JevDiagnostics.LogPersistence", LogPersistsBoundedDiagnosticsAndMeasuredTimings);
        yield return ("JevDiagnostics.LogInvalidAndLegacy", LogOmitsInvalidAndAbsentDiagnostics);
        yield return ("JevDiagnostics.RacedCombatReadinessWaits", RacedCombatReadinessWaitsBeforeBothModels);
        yield return ("JevDiagnostics.EmptyOrMalformedSnapshotNotWaiting", EmptyOrMalformedSnapshotIsNotWaiting);
        yield return ("JevDiagnostics.GuidanceBypassesReadinessGuard", QueuedPlayerGuidanceKeepsItsModelPath);
        yield return ("JevDiagnostics.IllegalActionWaits", IllegalActionWaitsForTheNextFrame);
    }

#if JEVDIAGNOSTICS_STANDALONE
    public static int Main() => TestRunner.Run(All()) == 0 ? 0 : 1;
#endif

    /// <summary>
    /// A Jev choice the loop must hand to the slow model.
    /// </summary>
    /// <remarks>
    /// Low confidence stopped being a fallback reason -- it measured the wording of the prompt, and
    /// every such turn bought a 14k-32k-token model call. These diagnostics still need a fallback to
    /// exercise, so they ask for one the way the product now does: a stated death.
    /// </remarks>
    private static ExecutionDecision Choice(double confidence = 0.1) => new()
    {
        // Only the default fixture asks for a fallback, and the trigger is now a real provider
        // failure rather than a small number: a low score no longer sends a legal Jev choice to the
        // slow model, because that fallback cost 30-54 seconds and bought nothing.
        Action = "play_card", CardIndex = 0, Confidence = confidence,
        Error = confidence < 0.5 ? "jev provider request timed out" : null,
        RequestsSpent = 1, Usage = new LlmUsage { PromptTokens = 2, CompletionTokens = 1, TotalTokens = 3 },
        JevElapsedMilliseconds = 17, OfferedOptionIds = new[] { "play_card:0", "end_turn" },
        Reason = "Jev reason", DangerScore = 1
    };

    private static AgentLoop Loop(Bridge bridge, Model model, ExecutionDecision decision,
        out StrategyStore store, Action? onDecide = null,
        Func<string, (string Id, string Text)?>? peekPlayInstruction = null)
    {
        var settings = AgentSettings.CreateDefault();
        settings.DualLayerSoloEnabled = true;
        settings.JevApiKey = "opaque-diagnostics-secret";
        store = new StrategyStore();
        return new AgentLoop(bridge, model, () => settings,
            decider: new Decider(decision, onDecide), strategyStore: store, confidenceThreshold: () => 0.35,
            peekPlayInstruction: peekPlayInstruction,
            narration: new NarrationDispatcher((_, _) => Task.CompletedTask));
    }

    private static JsonElement Json(AgentTurnResult receipt) => JsonSerializer.SerializeToElement(receipt);
    private static JsonElement Field(JsonElement json, string name)
    {
        Assert.True(json.TryGetProperty(name, out var value), "Missing diagnostic field: " + name);
        return value;
    }
    private static void Attempt(AgentTurnResult receipt, string reason, string action = "play_card", double confidence = 0.1)
    {
        var json = Json(receipt);
        Assert.Contains(reason, Field(json, "JevFallbackReason").GetString());
        Assert.Equal(action, Field(json, "JevAttemptedAction").GetString());
        Assert.Equal(confidence, Field(json, "JevAttemptedConfidence").GetDouble());
        Assert.Null(receipt.Confidence);
        Assert.Equal<long?>(17, receipt.JevElapsedMilliseconds);
        Assert.Equal(2, receipt.OfferedOptionIds!.Count);
    }

    private static async Task LowConfidenceSurvivesModelFallback()
    {
        var bridge = new Bridge();
        var model = new Model();
        var loop = Loop(bridge, model, Choice(), out var store);
        store.Update(new PlayStrategy { UpdatedAt = "used-strategy", Source = "llm" });
        model.OnCreate = () => store.Update(new PlayStrategy { UpdatedAt = "later-strategy", Source = "llm" });
        var result = await loop.PlayOnceAsync(CancellationToken.None);
        Assert.Equal("end_turn", result.Acted);
        Assert.Equal(2, result.RequestsSpent);
        Assert.Equal(8, result.Usage!.TotalTokens);
        Assert.Null(result.Error);
        Assert.Equal("used-strategy", result.StrategyUpdatedAt);
        Assert.Equal("model", result.DecisionSource);
        Assert.NotNull(result.Timings);
        Attempt(result, "jev provider request timed out");
    }

    private static async Task ProviderErrorIsSanitizedBeforeFallback()
    {
        var decision = new ExecutionDecision
        {
            Error = "jev Config: opaque-diagnostics-secret Authorization: Bearer bearer-hidden\n" + new string('x', 700),
            RequestsSpent = 1, JevElapsedMilliseconds = 17
        };
        var result = await Loop(new Bridge(), new Model(), decision, out _).PlayOnceAsync(CancellationToken.None);
        Assert.Equal("end_turn", result.Acted);
        Assert.Null(result.Error);
        var reason = Field(Json(result), "JevFallbackReason").GetString()!;
        Assert.Contains("jev Config", reason);
        Assert.False(reason.Contains("opaque-diagnostics-secret", StringComparison.Ordinal));
        Assert.False(reason.Contains("bearer-hidden", StringComparison.Ordinal));
        Assert.False(reason.Contains('\n'));
        Assert.True(reason.Length <= 500);
    }

    private static async Task RejectedActionKeepsItsOwnIdentity()
    {
        var bridge = new Bridge { RejectFirstAct = true };
        var result = await Loop(bridge, new Model(), Choice(0.9), out _).PlayOnceAsync(CancellationToken.None);
        Assert.Equal("end_turn", result.Acted);
        Assert.Null(result.Error);
        Attempt(result, "stale card", confidence: 0.9);
        Assert.Equal(2, bridge.ActCalls);
        Assert.False(Field(Json(result), "JevFallbackReason").GetString()!.Contains("opaque-diagnostics-secret"));
    }

    private static async Task PrecompletionFailureRetainsAttempt()
    {
        var bridge = new Bridge { FailFallbackState = true };
        var model = new Model();
        var result = await Loop(bridge, model, Choice(), out _).PlayOnceAsync(CancellationToken.None);
        Assert.Null(result.Acted);
        Assert.Equal(1, result.RequestsSpent);
        Assert.Contains("state unavailable", result.Error);
        Assert.Equal(0, model.Calls);
        Attempt(result, "jev provider request timed out");
    }

    private static async Task CanceledFallbackRetainsAttempt()
    {
        using var stop = new CancellationTokenSource();
        var model = new Model { OnComplete = () => stop.Cancel() };
        try
        {
            await Loop(new Bridge(), model, Choice(), out _).PlayOnceAsync(stop.Token);
            throw new Exception("Expected cancellation");
        }
        catch (AgentTurnCanceledException ex)
        {
            Assert.Equal(2, ex.Receipt.RequestsSpent);
            Assert.Null(ex.Receipt.Acted);
            Assert.NotNull(ex.Receipt.Timings);
            Attempt(ex.Receipt, "jev provider request timed out");
        }
    }

    private static async Task AcceptedPendingCancellationStaysAccepted()
    {
        using var stop = new CancellationTokenSource();
        var bridge = new Bridge { PendingThenCancel = stop };
        try
        {
            await Loop(bridge, new Model(), Choice(0.9), out _).PlayOnceAsync(stop.Token);
            throw new Exception("Expected cancellation");
        }
        catch (AgentTurnCanceledException ex)
        {
            Assert.Equal("play_card", ex.Receipt.Acted);
            Assert.True(ex.Receipt.ExecutedUnsettled);
            Assert.Equal<double?>(0.9, ex.Receipt.Confidence);
            Assert.Equal(1, ex.Receipt.RequestsSpent);
            Assert.Equal(1, bridge.ActCalls);
            Assert.Null(Field(Json(ex.Receipt), "JevFallbackReason").ValueKind == JsonValueKind.Null ? null : "unexpected fallback");
        }
    }

    private static async Task ExecutionExceptionKeepsExistingStopSemantics()
    {
        var model = new Model();
        var loop = Loop(new Bridge(), model, Choice(0.9), out _);
        var result = await loop.PlayOnceAsync(CancellationToken.None, reportPhase: phase =>
        {
            if (phase == PlayPhases.ExecutingAction) throw new InvalidOperationException("phase failed opaque-diagnostics-secret");
        });
        Assert.Null(result.Acted);
        Assert.Contains("InvalidOperationException", result.Error);
        Assert.Equal(0, model.Calls);
        Attempt(result, "phase failed", confidence: 0.9);
        Assert.False(Field(Json(result), "JevFallbackReason").GetString()!.Contains("opaque-diagnostics-secret"));
    }

    private static async Task RacedCombatReadinessWaitsBeforeBothModels()
    {
        var bridge = new Bridge
        {
            DecisionSnapshotJson = "{\"state\":{\"screen\":\"COMBAT\",\"combat\":{\"action_readiness\":{\"can_use_combat_actions\":false}}},\"available_actions\":[]}"
        };
        var model = new Model();
        var deciderCalls = 0;
        var loop = Loop(bridge, model, Choice(), out _, onDecide: () => deciderCalls++);
        var result = await loop.PlayOnceAsync(CancellationToken.None);

        Assert.True(result.WaitingForGame);
        Assert.Equal(0, result.RequestsSpent);
        Assert.Null(result.Error);
        Assert.Equal(0, deciderCalls);
        Assert.Equal(0, model.Calls);
        Assert.Equal(0, bridge.ActCalls);
        Assert.Equal(1, bridge.WaitCalls);
    }

    /// <summary>
    /// An action the game rejects as no longer offered is a moved frame, not a bad decision.
    /// </summary>
    /// <remarks>
    /// The pre-execution re-check rebuilds the state and can find the action gone because the
    /// previous action's animation started. The 2026-12-03 run treated that as a decision failure
    /// and bought a 20,818-token model call that took 15 seconds, while the next Jev pass picked a
    /// card on the fresh frame in 317 ms. Waiting costs one step and no model call.
    /// </remarks>
    private static async Task IllegalActionWaitsForTheNextFrame()
    {
        var bridge = new Bridge { RejectFirstActAsIllegal = true };
        var model = new Model();
        var result = await Loop(bridge, model, Choice(0.9), out _).PlayOnceAsync(CancellationToken.None);

        Assert.True(result.WaitingForGame, "an illegal action must wait for the game, not fall back");
        Assert.Null(result.Error);
        Assert.Equal(1, result.RequestsSpent);
        Assert.Equal(0, model.Calls);
    }

    private static async Task EmptyOrMalformedSnapshotIsNotWaiting()
    {
        foreach (var snapshot in new[]
        {
            "{\"state\":{\"screen\":\"COMBAT\",\"combat\":{}},\"available_actions\":[]}",
            "not-json"
        })
        {
            var bridge = new Bridge { DecisionSnapshotJson = snapshot };
            var model = new Model();
            var deciderCalls = 0;
            var noOptions = new ExecutionDecision { Error = "no legal options on this frame" };
            var loop = Loop(bridge, model, noOptions, out _, onDecide: () => deciderCalls++);
            var result = await loop.PlayOnceAsync(CancellationToken.None);

            Assert.False(result.WaitingForGame);
            Assert.Equal("end_turn", result.Acted);
            Assert.Equal(1, deciderCalls);
            Assert.Equal(1, model.Calls);
        }
    }

    private static async Task QueuedPlayerGuidanceKeepsItsModelPath()
    {
        var bridge = new Bridge
        {
            DecisionSnapshotJson = "{\"state\":{\"screen\":\"COMBAT\",\"available_actions\":[\"end_turn\"],\"combat\":{\"action_readiness\":{\"can_use_combat_actions\":false}}},\"available_actions\":[{\"name\":\"end_turn\"}]}"
        };
        var model = new Model();
        var deciderCalls = 0;
        var loop = Loop(bridge, model, Choice(), out _, onDecide: () => deciderCalls++,
            peekPlayInstruction: _ => ("guidance-1", "play the strongest card"));
        var result = await loop.PlayOnceAsync(CancellationToken.None);

        Assert.Equal("end_turn", result.Acted);
        Assert.Equal(0, deciderCalls);
        Assert.Equal(1, model.Calls);
    }

    // Reflection lets the same executable demonstrate RED before the optional Record parameters exist.
    private static DecisionLogEntry Record(DecisionLog log, Dictionary<string, object?> fields)
    {
        var method = typeof(DecisionLog).GetMethod(nameof(DecisionLog.Record))!;
        foreach (var key in fields.Keys)
            Assert.True(method.GetParameters().Any(p => p.Name == key), "Missing diagnostic Record parameter: " + key);
        return (DecisionLogEntry)method.Invoke(log, method.GetParameters().Select(p =>
            fields.TryGetValue(p.Name!, out var value) ? value : p.DefaultValue).ToArray())!;
    }

    private static Task LogPersistsBoundedDiagnosticsAndMeasuredTimings()
    {
        var path = Path.Combine(Path.GetTempPath(), "sts2-jev-diagnostics-" + Guid.NewGuid().ToString("N") + ".jsonl");
        try
        {
            var log = new DecisionLog(path);
            var stages = new Dictionary<string, double> { ["wait"] = 12.5, ["decision"] = 40, ["action"] = 50 };
            Record(log, new()
            {
                ["source"] = "agent_loop", ["action"] = "end_turn", ["jevAttempt"] = true,
                ["jevFallbackReason"] = "stale card Authorization: Bearer hidden-diagnostic-token\n" + new string('r', 600),
                ["jevAttemptedAction"] = "play_card " + new string('a', 150), ["jevAttemptedConfidence"] = 0.9,
                ["jevElapsedMilliseconds"] = 17L, ["decisionSource"] = "model",
                ["timings"] = new AgentTurnTimings { TotalMilliseconds = 102.5, Stages = stages }
            });
            stages["wait"] = 9999;
            using var json = JsonDocument.Parse(log.RenderJson());
            var row = json.RootElement.GetProperty("decisions")[0];
            Assert.True(Field(row, "jev_fallback_reason").GetString()!.Length <= 500);
            Assert.False(row.GetRawText().Contains("hidden-diagnostic-token", StringComparison.Ordinal));
            Assert.True(Field(row, "jev_attempted_action").GetString()!.Length <= 96);
            Assert.Equal(0.9, Field(row, "jev_attempted_confidence").GetDouble());
            Assert.Equal(17L, Field(row, "jev_elapsed_milliseconds").GetInt64());
            Assert.Equal("model", Field(row, "decision_source").GetString());
            Assert.Equal(102.5, Field(row, "timings").GetProperty("totalMilliseconds").GetDouble());
            Assert.Equal(12.5, row.GetProperty("timings").GetProperty("stages").GetProperty("wait").GetDouble());
            Assert.True(File.ReadAllText(path).Contains("jev_fallback_reason", StringComparison.Ordinal));
            Assert.False(File.ReadAllText(path).Contains("hidden-diagnostic-token", StringComparison.Ordinal));
        }
        finally { if (File.Exists(path)) File.Delete(path); }
        return Task.CompletedTask;
    }

    private static Task LogOmitsInvalidAndAbsentDiagnostics()
    {
        var log = new DecisionLog();
        log.Record("agent_loop", "end_turn");
        using (var json = JsonDocument.Parse(log.RenderJson()))
        {
            var row = json.RootElement.GetProperty("decisions")[0];
            Assert.False(row.TryGetProperty("jev_fallback_reason", out _));
            Assert.False(row.TryGetProperty("timings", out _));
        }
        Record(log, new()
        {
            ["source"] = "agent_loop", ["action"] = "end_turn", ["jevAttemptedConfidence"] = double.NaN,
            ["jevElapsedMilliseconds"] = -1L, ["decisionSource"] = "Authorization: Bearer hidden-source",
            ["timings"] = new AgentTurnTimings { TotalMilliseconds = double.PositiveInfinity, Stages = new Dictionary<string, double>() }
        });
        using var invalid = JsonDocument.Parse(log.RenderJson());
        var last = invalid.RootElement.GetProperty("decisions")[1];
        foreach (var name in new[] { "jev_attempted_confidence", "jev_elapsed_milliseconds", "decision_source", "timings" })
            Assert.False(last.TryGetProperty(name, out _), "invalid diagnostic must be omitted: " + name);
        return Task.CompletedTask;
    }

    private sealed class Decider(ExecutionDecision decision, Action? onCall = null) : IActionDecider
    {
        public Task<ExecutionDecision> DecideAsync(string snapshotJson, PlayStrategy strategy, CancellationToken token)
        {
            onCall?.Invoke();
            return Task.FromResult(decision);
        }
    }

    private sealed class Model : ILlmClientFactory, ILlmClient
    {
        public int Calls { get; private set; }
        public Action? OnCreate { get; set; }
        public Action? OnComplete { get; init; }
        public ILlmClient Create(LlmEndpoint endpoint, TimeSpan? requestTimeout = null) { OnCreate?.Invoke(); return this; }
        public Task<LlmCompletion> CompleteAsync(LlmRequest request, CancellationToken token)
        {
            Calls++;
            OnComplete?.Invoke();
            token.ThrowIfCancellationRequested();
            return Task.FromResult(new LlmCompletion
            {
                ToolCalls = new[] { new LlmToolCall { Id = "fallback", Name = "act", ArgumentsJson = "{\"action\":\"end_turn\"}" } },
                Usage = new LlmUsage { PromptTokens = 4, CompletionTokens = 1, TotalTokens = 5 }
            });
        }
        public Task<string> PingAsync(string model, CancellationToken token) => Task.FromResult("ok");
        public Task<bool> ProbeToolCallingAsync(string model, LlmTool tool, string prompt, CancellationToken token) => Task.FromResult(true);
    }

    private sealed class Bridge : IGameBridge
    {
        private const string State = "{\"screen\":\"COMBAT\",\"available_actions\":[\"play_card\",\"end_turn\"],\"combat\":{\"hand\":[{\"i\":0,\"targets\":[]}]}}";
        private const string Actions = "[{\"name\":\"play_card\",\"requires_index\":true},{\"name\":\"end_turn\"}]";
        private int _stateReads;
        private int _snapshotReads;
        public int ActCalls { get; private set; }
        public int WaitCalls { get; private set; }
        public string? DecisionSnapshotJson { get; init; }
        public bool RejectFirstAct { get; init; }
        public bool RejectFirstActAsIllegal { get; init; }
        public bool FailFallbackState { get; init; }
        public CancellationTokenSource? PendingThenCancel { get; init; }
        public Task<string> GetCompactStateJsonAsync(CancellationToken token)
        {
            if (FailFallbackState && ++_stateReads == 2) throw new InvalidOperationException("state unavailable");
            return Task.FromResult(State);
        }
        public Task<string> GetRawStateJsonAsync(CancellationToken token) => Task.FromResult(State);
        public Task<string> GetAvailableActionsJsonAsync(CancellationToken token) => Task.FromResult(Actions);
        public Task<string> GetActionSnapshotJsonAsync(CancellationToken token)
        {
            _snapshotReads++;
            return Task.FromResult(_snapshotReads == 1 && DecisionSnapshotJson != null
                ? DecisionSnapshotJson
                : "{\"state\":" + State + ",\"available_actions\":" + Actions + "}");
        }
        public Task<string> GetScreenAsync(CancellationToken token) => Task.FromResult("COMBAT");
        public Task<string> ActAsync(string action, int? cardIndex, int? targetIndex, int? optionIndex, int? x, int? y, string? tool, CancellationToken token, bool rawState = false)
        {
            ActCalls++;
            if (RejectFirstActAsIllegal && ActCalls == 1) return Task.FromResult("{\"error\":\"illegal action\"}");
            if (RejectFirstAct && ActCalls == 1) return Task.FromResult("{\"error\":{\"message\":\"stale card opaque-diagnostics-secret\"}}");
            return Task.FromResult(PendingThenCancel != null ? "{\"status\":\"pending\",\"stable\":false}" : "{\"status\":\"completed\",\"stable\":true}");
        }
        public Task<bool> WaitUntilActionableAsync(TimeSpan timeout, CancellationToken token)
        {
            WaitCalls++;
            if (ActCalls > 0) PendingThenCancel?.Cancel();
            token.ThrowIfCancellationRequested();
            return Task.FromResult(true);
        }
        public Task<string> GetGameDataItemJsonAsync(string collection, string itemId, CancellationToken token) => Task.FromResult("null");
        public Task<string> GetGameDataItemsJsonAsync(string collection, IReadOnlyList<string> ids, CancellationToken token) => Task.FromResult("{}");
        public Task<string> GetRelevantGameDataJsonAsync(string collection, IReadOnlyList<string> ids, CancellationToken token) => Task.FromResult("{}");
        public Task<byte[]?> CaptureScreenshotJpegAsync(CancellationToken token) => Task.FromResult<byte[]?>(null);
    }
}

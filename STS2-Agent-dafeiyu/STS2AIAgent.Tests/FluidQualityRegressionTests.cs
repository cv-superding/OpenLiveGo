using System.Diagnostics;
using System.Text.Json;
using System.Text.Json.Nodes;
using STS2AIAgent.Agent;
using STS2AIAgent.Config;
using STS2AIAgent.Llm;

namespace STS2AIAgent.Tests;

/// <summary>
/// Scripted provider replies exercise the production loop, not model intelligence or win rate.
/// Both presets must execute the same legal fixture actions and re-plan at the same boundaries.
/// </summary>
internal static class FluidQualityRegressionTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("FluidQuality.FatalEndTurnReplans", FatalEndTurnReplans);
        yield return ("FluidQuality.LethalToRewardReplans", LethalToRewardReplans);
        yield return ("FluidQuality.DrawnDuplicateReplans", DrawnDuplicateReplans);
        yield return ("FluidQuality.ReplacedTargetReplans", ReplacedTargetReplans);
        yield return ("FluidQuality.UpgradedSameNameIdentity", UpgradedSameNameIdentity);
        yield return ("FluidQuality.PotionStartsPlanWithoutRemovingCard", PotionStartsPlanWithoutRemovingCard);
        yield return ("FluidQuality.SelectionInterruptsPlan", SelectionInterruptsPlan);
        yield return ("FluidQuality.SparseRewardOptionsValidate", () => Task.Run(SparseRewardOptionsValidate));
        yield return ("FluidQuality.RouteUsesOnlyLiveOptions", () => Task.Run(RouteUsesOnlyLiveOptions));
        yield return ("FluidQuality.CachedPlanHonorsCancellation", CachedPlanHonorsCancellation);
        yield return ("FluidQuality.PendingPlanWaitsForSettlement", PendingPlanWaitsForSettlement);
        yield return ("FluidQuality.BudgetStopsBeforeCachedAction", BudgetStopsBeforeCachedAction);
    }

    private static async Task ForBoth(Func<AgentSettings, Task> test)
    {
        foreach (var fluid in new[] { false, true })
        {
            var settings = AgentSettings.CreateDefault();
            settings.FluidPlayEnabled = fluid;
            await test(settings);
        }
    }

    private static JsonObject Card(int index, string id, bool upgraded = false, bool targeted = false) => new()
    {
        ["i"] = index, ["card_id"] = id, ["upgraded"] = upgraded,
        ["line"] = id + (upgraded ? "+" : ""), ["playable"] = true,
        ["target"] = targeted ? "enemy" : null,
        ["targets"] = targeted ? new JsonArray(0) : new JsonArray()
    };

    private static string Combat(params JsonObject[] hand) => new JsonObject
    {
        ["screen"] = "COMBAT", ["run_id"] = "quality-fixed-run", ["turn"] = 3,
        ["available_actions"] = new JsonArray("play_card", "use_potion", "end_turn"),
        ["run"] = new JsonObject
        {
            ["hp"] = "8/80", ["potions"] = new JsonArray(new JsonObject
            {
                ["i"] = 2, ["line"] = "Block Potion", ["usable"] = true, ["targets"] = new JsonArray()
            })
        },
        ["combat"] = new JsonObject
        {
            ["hand"] = new JsonArray(hand.Select(card => (JsonNode)card.DeepClone()).ToArray()),
            ["action_readiness"] = new JsonObject { ["hand_mode"] = "Play", ["hand_in_card_selection"] = false },
            ["end_turn_will_kill_player"] = false,
            ["enemies"] = new JsonArray(new JsonObject
            {
                ["i"] = 0, ["enemy_id"] = "JAW_A", ["name"] = "Jaw", ["alive"] = true, ["hittable"] = true
            })
        }
    }.ToJsonString();

    private static string Change(string state, Action<JsonObject> mutate)
    {
        var root = JsonNode.Parse(state)!.AsObject();
        mutate(root);
        return root.ToJsonString();
    }

    private const string CombatActions = """[{"name":"play_card","requires_index":true},{"name":"use_potion","requires_index":true},{"name":"end_turn"}]""";
    private static LlmCompletion Act(string arguments) => new()
    {
        ToolCalls = new[] { new LlmToolCall { Id = "quality-act", Name = "act", ArgumentsJson = arguments } },
        Usage = new LlmUsage { PromptTokens = 7, CompletionTokens = 3, TotalTokens = 10 }
    };
    private const string StrikeThenEnd = """{"action":"play_card","card_index":0,"target_index":0,"then":[{"action":"end_turn"}]}""";
    private const string StrikeThenDefend = """{"action":"play_card","card_index":0,"target_index":0,"reason":"fixed attack then block","then":[{"action":"play_card","card_id":"DEFEND"},{"action":"end_turn"}]}""";

    private static (FixtureBridge Bridge, FixtureModel Model, AgentLoop Loop) Arrange(
        AgentSettings settings, string state, string first, string after, string? second = null)
    {
        var bridge = new FixtureBridge { State = state };
        bridge.AfterActs.Enqueue(after);
        var model = new FixtureModel();
        model.Replies.Enqueue(Act(first));
        model.Replies.Enqueue(second == null ? new LlmCompletion { Content = "replan without executing" } : Act(second));
        return (bridge, model, CreateLoop(bridge, model, settings));
    }

    private static AgentLoop CreateLoop(FixtureBridge bridge, FixtureModel model, AgentSettings settings, SessionBudgetGuard? guard = null) =>
        new(bridge, model, () => settings, budgetGuard: () => guard,
            narration: new NarrationDispatcher((_, _) => Task.CompletedTask))
        {
            // Never consult a configured sidecar, its narrator file, or live viewer HTTP in this fixture.
            GuidanceSource = _ => Task.FromResult<ViewerGuidance?>(null)
        };

    private static Task FatalEndTurnReplans() => ForBoth(async settings =>
    {
        var state = Combat(Card(0, "STRIKE", targeted: true), Card(1, "DEFEND"));
        var threatened = Change(Combat(Card(0, "DEFEND")), root =>
        {
            root["combat"]!["end_turn_will_kill_player"] = true;
            root["combat"]!["lethal_risks"] = new JsonArray(new JsonObject
            {
                ["risk_id"] = "incoming_damage", ["incoming_damage"] = 12,
                ["damage_after_block"] = 9, ["current_hp"] = 8
            });
        });
        var (bridge, model, loop) = Arrange(settings, state, StrikeThenEnd, threatened,
            """{"action":"play_card","card_index":0,"reason":"Block the verified threat"}""");
        await loop.PlayOnceAsync(CancellationToken.None);
        var result = await loop.PlayOnceAsync(CancellationToken.None);
        Assert.Equal(2, model.Calls);
        Assert.Equal("play_card", result.Acted);
        Assert.False(bridge.Acts.Any(act => act.Action == "end_turn"));
        Assert.Contains("end_turn_will_kill_player", model.Prompts[1]);
        Assert.Contains("incoming_damage", model.Prompts[1]);
        Assert.Contains("Steps you had not played yet: end_turn", model.Prompts[1]);
        Assert.Contains("do not end the turn", model.Prompts[1]);
    });

    private static Task LethalToRewardReplans() => ForBoth(async settings =>
    {
        // The fake bridge asserts only the screen transition, not a fabricated damage calculation.
        const string reward = """{"screen":"REWARD","run_id":"quality-fixed-run","available_actions":["resolve_rewards"],"reward":{"cards":[{"i":4,"line":"Useful card"}]}}""";
        var (bridge, model, loop) = Arrange(settings, Combat(Card(0, "STRIKE", targeted: true)),
            StrikeThenEnd, reward, """{"action":"resolve_rewards","option_index":4}""");
        await loop.PlayOnceAsync(CancellationToken.None);
        bridge.Actions = """[{"name":"resolve_rewards","requires_index":true}]""";
        var result = await loop.PlayOnceAsync(CancellationToken.None);
        Assert.Equal(2, model.Calls);
        Assert.Equal("resolve_rewards", result.Acted);
        Assert.Equal(4, bridge.Acts[^1].Option);
        Assert.False(bridge.Acts.Any(act => act.Action == "end_turn"));
        Assert.Contains(PlayPrompt.PlaybookGuidance("REWARD"), model.Prompts[1]);
        Assert.False(model.Prompts[1].Contains("Your plan for this turn was interrupted", StringComparison.Ordinal));
    });

    private static Task DrawnDuplicateReplans() => ForBoth(async settings =>
    {
        var (bridge, model, loop) = Arrange(settings,
            Combat(Card(0, "STRIKE", targeted: true), Card(1, "DEFEND")), StrikeThenDefend,
            Combat(Card(0, "DEFEND"), Card(1, "DEFEND")));
        await loop.PlayOnceAsync(CancellationToken.None);
        await loop.PlayOnceAsync(CancellationToken.None);
        Assert.True(model.Calls >= 2, "A duplicate draw must dispatch a new decision; the no-action fixture reply may be retried.");
        Assert.Equal(1, bridge.Acts.Count);
        Assert.Contains("new cards are in your hand", model.Prompts[1]);
        Assert.Contains("play DEFEND; end_turn", model.Prompts[1]);
    });

    private static Task ReplacedTargetReplans() => ForBoth(async settings =>
    {
        var after = Change(Combat(Card(0, "BASH", targeted: true)), root =>
            root["combat"]!["enemies"]![0]!["enemy_id"] = "JAW_B");
        var (bridge, model, loop) = Arrange(settings,
            Combat(Card(0, "STRIKE", targeted: true), Card(1, "BASH", targeted: true)),
            """{"action":"play_card","card_index":0,"target_index":0,"then":[{"action":"play_card","card_id":"BASH","target_index":0}]}""", after);
        await loop.PlayOnceAsync(CancellationToken.None);
        await loop.PlayOnceAsync(CancellationToken.None);
        Assert.True(model.Calls >= 2, "A replaced target must dispatch a new decision; the no-action fixture reply may be retried.");
        Assert.Equal(1, bridge.Acts.Count);
        Assert.Contains("play BASH -> enemy 0", model.Prompts[1]);
    });

    private static Task UpgradedSameNameIdentity() => ForBoth(async settings =>
    {
        var after = Combat(Card(7, "DEFEND"), Card(3, "DEFEND", upgraded: true));
        var (bridge, model, loop) = Arrange(settings,
            Combat(Card(0, "STRIKE", targeted: true), Card(1, "DEFEND"), Card(2, "DEFEND", upgraded: true)),
            """{"action":"play_card","card_index":0,"target_index":0,"then":[{"action":"play_card","card_id":"DEFEND","upgraded":true},{"action":"play_card","card_id":"DEFEND"}]}""", after);
        bridge.AfterActs.Enqueue(Combat(Card(9, "DEFEND")));
        bridge.AfterActs.Enqueue(Combat());
        await loop.PlayOnceAsync(CancellationToken.None);
        var upgraded = await loop.PlayOnceAsync(CancellationToken.None);
        var ordinary = await loop.PlayOnceAsync(CancellationToken.None);
        Assert.Equal(1, model.Calls);
        Assert.Equal(3, bridge.Acts[1].Card);
        Assert.Equal(9, bridge.Acts[2].Card);
        Assert.Equal(0, upgraded.RequestsSpent);
        Assert.Equal(0, ordinary.RequestsSpent);
    });

    private static Task PotionStartsPlanWithoutRemovingCard() => ForBoth(async settings =>
    {
        var state = Combat(Card(0, "DEFEND"));
        var afterPotion = Change(state, root => root["run"]!["potions"] = new JsonArray());
        var (bridge, model, loop) = Arrange(settings, state,
            """{"action":"use_potion","option_index":2,"reason":"Preserve HP","then":[{"action":"play_card","card_id":"DEFEND"},{"action":"end_turn"}]}""", afterPotion);
        bridge.AfterActs.Enqueue(Change(Combat(), root => root["run"]!["potions"] = new JsonArray()));
        bridge.AfterActs.Enqueue(Combat());
        await loop.PlayOnceAsync(CancellationToken.None);
        var block = await loop.PlayOnceAsync(CancellationToken.None);
        await loop.PlayOnceAsync(CancellationToken.None);
        Assert.Equal(1, model.Calls);
        Assert.Equal("use_potion,play_card,end_turn", string.Join(',', bridge.Acts.Select(act => act.Action)));
        Assert.Equal(2, bridge.Acts[0].Option);
        Assert.Equal(0, bridge.Acts[1].Card);
        Assert.Equal(0, block.RequestsSpent);
    });

    private static Task SelectionInterruptsPlan() => ForBoth(async settings =>
    {
        var after = Change(Combat(Card(0, "DEFEND")), root =>
            root["selection"] = new JsonObject { ["cards"] = new JsonArray(), ["prompt"] = "pick one" });
        var (bridge, model, loop) = Arrange(settings,
            Combat(Card(0, "STRIKE", targeted: true), Card(1, "DEFEND")), StrikeThenDefend, after);
        await loop.PlayOnceAsync(CancellationToken.None);
        await loop.PlayOnceAsync(CancellationToken.None);
        Assert.Equal(1, bridge.Acts.Count);
        Assert.True(model.Calls >= 2, "A selection must dispatch a new decision; the no-action fixture reply may be retried.");
    });

    private static void SparseRewardOptionsValidate()
    {
        const string state = """{"screen":"REWARD","reward":{"cards":[{"i":4,"line":"A"},{"i":9,"line":"B"}]}}""";
        const string actions = """[{"name":"resolve_rewards"}]""";
        var options = JevOptionEnumerator.Enumerate("{\"state\":" + state + ",\"available_actions\":" + actions + "}");
        Assert.Equal("resolve_rewards:4,resolve_rewards:9,resolve_rewards:skip", string.Join(',', options.Select(option => option.Id)));
        foreach (var option in options)
            Assert.Null(ActIndexValidator.Validate(option.Action, option.CardIndex, option.TargetIndex, option.OptionIndex, actions, state));
        Assert.NotNull(ActIndexValidator.Validate("resolve_rewards", null, null, 0, actions, state));
        Assert.Equal(-1, options[^1].OptionIndex);
    }

    private static void RouteUsesOnlyLiveOptions()
    {
        const string state = """{"screen":"MAP","run":{"hp":"20/80"},"map":{"options":[{"i":2,"line":"Rest"},{"i":8,"line":"Elite","locked":true}],"nodes":[{"i":99,"line":"Future boss"}]}}""";
        const string actions = """[{"name":"choose_map_node","requires_index":true}]""";
        var options = JevOptionEnumerator.Enumerate("{\"state\":" + state + ",\"available_actions\":" + actions + "}");
        Assert.Single(options);
        Assert.Equal("choose_map_node:2", options[0].Id);
        Assert.Null(ActIndexValidator.Validate("choose_map_node", null, null, options[0].OptionIndex, actions, state));
        Assert.NotNull(ActIndexValidator.Validate("choose_map_node", null, null, 77, actions, state));
    }

    private static Task CachedPlanHonorsCancellation() => ForBoth(async settings =>
    {
        var (bridge, model, loop) = Arrange(settings,
            Combat(Card(0, "STRIKE", targeted: true), Card(1, "DEFEND")), StrikeThenDefend, Combat(Card(0, "DEFEND")));
        await loop.PlayOnceAsync(CancellationToken.None);
        using var cancel = new CancellationTokenSource();
        cancel.Cancel();
        try { await loop.PlayOnceAsync(cancel.Token); throw new Exception("Canceled plan executed"); }
        catch (OperationCanceledException) when (cancel.IsCancellationRequested) { }
        Assert.Equal(1, bridge.Acts.Count);
        Assert.Equal(1, model.Calls);
    });

    private static Task PendingPlanWaitsForSettlement() => ForBoth(async settings =>
    {
        var (bridge, model, loop) = Arrange(settings,
            Combat(Card(0, "STRIKE", targeted: true), Card(1, "DEFEND")), StrikeThenDefend, Combat(Card(0, "DEFEND")));
        await loop.PlayOnceAsync(CancellationToken.None);
        bridge.Pending = true;
        bridge.SettleGate = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        var pending = loop.PlayOnceAsync(CancellationToken.None);
        await bridge.SettlementEntered.Task.WaitAsync(TimeSpan.FromSeconds(5));
        Assert.False(pending.IsCompleted, "A cached action must await the same settle barrier as a model action.");
        Assert.Equal(2, bridge.Acts.Count);
        bridge.SettleGate.SetResult(true);
        var result = await pending.WaitAsync(TimeSpan.FromSeconds(5));
        Assert.False(result.ExecutedUnsettled);
        Assert.Equal(0, result.RequestsSpent);
        Assert.Equal(1, model.Calls);
    });

    private static Task BudgetStopsBeforeCachedAction() => ForBoth(async settings =>
    {
        var (bridge, model, loop) = Arrange(settings,
            Combat(Card(0, "STRIKE", targeted: true), Card(1, "DEFEND")), StrikeThenDefend, Combat(Card(0, "DEFEND")));
        var guard = new SessionBudgetGuard(maxRequests: 1);
        try
        {
            await AutoPlayRecovery.RunAsync(token => loop.PlayOnceAsync(token), _ => { }, CancellationToken.None,
                budgetGuard: guard, settledActionSpacing: (result, elapsed) => settings.ResolveAutoPlayStepDelay(result.RequestsSpent, elapsed));
            throw new Exception("Expected budget stop");
        }
        catch (AutoPlayStoppedException ex) { Assert.Equal(StopKindPolicy.Budget, ex.Kind); }
        Assert.Equal(1, bridge.Acts.Count);
        Assert.Equal(1, model.Calls);
        Assert.Equal(1, guard.RequestCount);
    });

    // Benchmark is opt-in through the case runner, never part of All() and never a live provider call.
    internal static async Task<object> BenchmarkAsync(int samples)
    {
        var measured = new List<object>();
        foreach (var planned in new[] { false, true })
        foreach (var fluid in new[] { false, true })
        {
            // Warm JIT and prompt initialization without pacing waits; exclude it from samples.
            await MeasureTurn(fluid, planned, 0, applyWait: false);
            var rows = new List<BenchmarkRow>();
            for (var i = 0; i < samples; i++) rows.Add(await MeasureTurn(fluid, planned, new[] { 10, 40, 90 }[i % 3], applyWait: true));
            var durations = rows.Select(row => row.ElapsedMs).OrderBy(value => value).ToArray();
            measured.Add(new
            {
                mode = (fluid ? "fluid" : "legacy") + (planned ? "_planned" : "_unplanned"), samples, calls = rows.Sum(row => row.Calls),
                requests_spent = rows.Sum(row => row.RequestsSpent), actions = rows.Sum(row => row.Actions), settlement_waits = rows.Sum(row => row.SettlementCalls),
                errors = rows.Sum(row => row.Errors), requested_extra_wait_ms = rows.Sum(row => row.RequestedWaitMs),
                observed_fake_model_ms = rows.Sum(row => row.ModelElapsedMs),
                p50_ms = durations[(int)Math.Ceiling(samples * 0.50) - 1],
                p95_ms = durations[(int)Math.Ceiling(samples * 0.95) - 1], rows
            });
        }
        // Fixed elapsed values feed the real resolver; these are deterministic arithmetic, not timings.
        var deterministic = new[] { 10, 40, 90, 400 }.Select(modelMs =>
        {
            var settings = AgentSettings.CreateDefault();
            var legacyPlan = Enumerable.Range(0, 4).Sum(i => settings.ResolveAutoPlayStepDelay(i == 0 ? 1 : 0, TimeSpan.FromMilliseconds(i == 0 ? modelMs + 4 : 4)).TotalMilliseconds);
            var legacyUnplanned = Enumerable.Range(0, 4).Sum(_ => settings.ResolveAutoPlayStepDelay(1, TimeSpan.FromMilliseconds(modelMs + 4)).TotalMilliseconds);
            settings.FluidPlayEnabled = true;
            var fluidPlan = Enumerable.Range(0, 4).Sum(i => settings.ResolveAutoPlayStepDelay(i == 0 ? 1 : 0, TimeSpan.FromMilliseconds(i == 0 ? modelMs + 4 : 4)).TotalMilliseconds);
            var fluidUnplanned = Enumerable.Range(0, 4).Sum(_ => settings.ResolveAutoPlayStepDelay(1, TimeSpan.FromMilliseconds(modelMs + 4)).TotalMilliseconds);
            return new { fake_model_delay_ms = modelMs, actions = 4, planned_calls = 1, unplanned_calls = 4,
                legacy_plan_extra_wait_ms = legacyPlan, fluid_plan_extra_wait_ms = fluidPlan,
                legacy_unplanned_extra_wait_ms = legacyUnplanned, fluid_unplanned_extra_wait_ms = fluidUnplanned,
                note = "All four post-action gaps included in calculation; measured run cancels at fourth report and therefore has three gaps." };
        }).ToArray();
        return new
        {
            scope = "Offline scripted fixture; Task.Delay is controlled fake model/settlement latency, not real API or game latency. Stopwatch includes real scheduled pacing delays. Plans are supplied by the fake provider in both presets; the fluid setting alone does not reduce request count. No win rate measured.",
            percentile_method = "Nearest-rank per group across measured four-action turns; final action included, post-final spacing excluded by cancellation after its receipt.",
            measured, deterministic
        };
    }

    private sealed record BenchmarkRow(int FakeModelDelayMs, double ElapsedMs, int Calls, int RequestsSpent, int Actions, int SettlementCalls, int Errors, double RequestedWaitMs, double ModelElapsedMs);

    private static async Task<BenchmarkRow> MeasureTurn(bool fluid, bool planned, int fakeModelMs, bool applyWait)
    {
        var settings = AgentSettings.CreateDefault();
        settings.FluidPlayEnabled = fluid;
        var bridge = new FixtureBridge { State = Combat(Card(0, "STRIKE", targeted: true), Card(1, "DEFEND"), Card(2, "BASH", targeted: true)), Pending = true, SettleDelayMs = 4 };
        bridge.AfterActs.Enqueue(Combat(Card(0, "DEFEND"), Card(1, "BASH", targeted: true)));
        bridge.AfterActs.Enqueue(Combat(Card(0, "BASH", targeted: true)));
        bridge.AfterActs.Enqueue(Combat());
        bridge.AfterActs.Enqueue(Change(Combat(), root => root["turn"] = 4));
        var model = new FixtureModel { DelayMs = fakeModelMs };
        if (planned)
        {
            model.Replies.Enqueue(Act("""{"action":"play_card","card_index":0,"target_index":0,"then":[{"action":"play_card","card_id":"DEFEND"},{"action":"play_card","card_id":"BASH","target_index":0},{"action":"end_turn"}]}"""));
        }
        else
        {
            model.Replies.Enqueue(Act("""{"action":"play_card","card_index":0,"target_index":0}"""));
            model.Replies.Enqueue(Act("""{"action":"play_card","card_index":0}"""));
            model.Replies.Enqueue(Act("""{"action":"play_card","card_index":0,"target_index":0}"""));
            model.Replies.Enqueue(Act("""{"action":"end_turn"}"""));
        }
        var guard = new SessionBudgetGuard(maxRequests: 8);
        var loop = CreateLoop(bridge, model, settings, guard);
        using var cancel = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        var receipts = new List<AgentTurnResult>();
        double requestedWait = 0;
        var timer = Stopwatch.StartNew();
        try
        {
            await AutoPlayRecovery.RunAsync(token => loop.PlayOnceAsync(token), result =>
            {
                receipts.Add(result);
                if (receipts.Count == 4) cancel.Cancel();
            }, cancel.Token, delay: async (wait, token) =>
            {
                requestedWait += wait.TotalMilliseconds;
                if (applyWait) await Task.Delay(wait, token);
                else token.ThrowIfCancellationRequested();
            }, budgetGuard: guard, stepInterval: () => TimeSpan.FromMilliseconds(1200),
                settledActionSpacing: (result, elapsed) => settings.ResolveAutoPlayStepDelay(result.RequestsSpent, elapsed));
        }
        catch (OperationCanceledException) when (cancel.IsCancellationRequested && receipts.Count == 4) { }
        timer.Stop();
        Assert.Equal(4, bridge.Acts.Count);
        Assert.Equal(planned ? 1 : 4, model.Calls);
        Assert.Equal(planned ? 1 : 4, guard.RequestCount);
        Assert.Equal(planned ? 10 : 40, guard.ConsumedTokens);
        Assert.False(receipts.Any(result => result.ExecutedUnsettled));
        return new BenchmarkRow(fakeModelMs, timer.Elapsed.TotalMilliseconds, model.Calls, guard.RequestCount, bridge.Acts.Count, bridge.SettlementCalls,
            receipts.Count(result => result.Error != null), requestedWait, model.ElapsedMs);
    }

    private sealed class FixtureModel : ILlmClientFactory, ILlmClient
    {
        public readonly Queue<LlmCompletion> Replies = new();
        public readonly List<string> Prompts = new();
        public int Calls { get; private set; }
        public int DelayMs { get; init; }
        public double ElapsedMs { get; private set; }
        public ILlmClient Create(LlmEndpoint endpoint, TimeSpan? requestTimeout = null) => this;
        public async Task<LlmCompletion> CompleteAsync(LlmRequest request, CancellationToken cancellationToken)
        {
            cancellationToken.ThrowIfCancellationRequested();
            Calls++;
            Prompts.Add(string.Join('\n', request.Messages.Select(message => message.Content)));
            var timer = Stopwatch.StartNew();
            if (DelayMs > 0) await Task.Delay(DelayMs, cancellationToken);
            ElapsedMs += timer.Elapsed.TotalMilliseconds;
            return Replies.Count > 0 ? Replies.Dequeue() : new LlmCompletion { Content = "replan without executing" };
        }
        public Task<string> PingAsync(string model, CancellationToken cancellationToken) => throw new InvalidOperationException("Offline fixture must not ping");
        public Task<bool> ProbeToolCallingAsync(string model, LlmTool tool, string prompt, CancellationToken cancellationToken) => throw new InvalidOperationException("Offline fixture must not probe");
    }

    private sealed record FixtureAct(string Action, int? Card, int? Target, int? Option);
    private sealed class FixtureBridge : IGameBridge
    {
        public string State { get; set; } = "{}";
        public string Actions { get; set; } = CombatActions;
        public readonly Queue<string> AfterActs = new();
        public readonly List<FixtureAct> Acts = new();
        public bool Pending { get; set; }
        public int SettleDelayMs { get; init; }
        public int SettlementCalls { get; private set; }
        private bool _settling;
        public TaskCompletionSource<bool>? SettleGate { get; set; }
        public TaskCompletionSource<bool> SettlementEntered { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public Task<string> GetCompactStateJsonAsync(CancellationToken token) { token.ThrowIfCancellationRequested(); return Task.FromResult(State); }
        public Task<string> GetRawStateJsonAsync(CancellationToken token) => GetCompactStateJsonAsync(token);
        public Task<string> GetAvailableActionsJsonAsync(CancellationToken token) { token.ThrowIfCancellationRequested(); return Task.FromResult(Actions); }
        public Task<string> GetActionSnapshotJsonAsync(CancellationToken token)
        {
            token.ThrowIfCancellationRequested();
            return Task.FromResult("{\"state\":" + State + ",\"available_actions\":" + Actions + "}");
        }
        public Task<string> GetScreenAsync(CancellationToken token) => Task.FromResult(JsonNode.Parse(State)!["screen"]!.GetValue<string>());
        public Task<string> ActAsync(string action, int? cardIndex, int? targetIndex, int? optionIndex, int? x, int? y, string? tool, CancellationToken token, bool rawState = false)
        {
            token.ThrowIfCancellationRequested();
            Acts.Add(new FixtureAct(action, cardIndex, targetIndex, optionIndex));
            if (AfterActs.Count > 0) State = AfterActs.Dequeue();
            _settling = Pending;
            return Task.FromResult(Pending ? """{"status":"pending","stable":false}""" : """{"status":"completed","stable":true}""");
        }
        public async Task<bool> WaitUntilActionableAsync(TimeSpan timeout, CancellationToken token)
        {
            token.ThrowIfCancellationRequested();
            if (_settling)
            {
                SettlementCalls++;
                SettlementEntered.TrySetResult(true);
                if (SettleGate != null) await SettleGate.Task.WaitAsync(token);
                if (SettleDelayMs > 0) await Task.Delay(SettleDelayMs, token);
                _settling = false;
            }
            return true;
        }
        public Task<string> GetGameDataItemJsonAsync(string collection, string itemId, CancellationToken token) => Task.FromResult("null");
        public Task<string> GetGameDataItemsJsonAsync(string collection, IReadOnlyList<string> itemIds, CancellationToken token) => Task.FromResult("{}");
        public Task<string> GetRelevantGameDataJsonAsync(string collection, IReadOnlyList<string> itemIds, CancellationToken token) => Task.FromResult("{}");
        public Task<byte[]?> CaptureScreenshotJpegAsync(CancellationToken token) => throw new InvalidOperationException("Offline fixture must not capture");
    }
}

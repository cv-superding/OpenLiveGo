using STS2AIAgent.Agent;
using STS2AIAgent.Config;
using STS2AIAgent.Llm;

namespace STS2AIAgent.Tests;

internal static class AutoPlayRecoveryTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> AllFluid()
    {
        yield return ("Fluid.Pacing.CachedActionGetsShortGap", FluidCachedActionGetsShortGap);
        yield return ("Fluid.Pacing.ModelLatencyIsNotStacked", FluidModelLatencyIsNotStacked);
        yield return ("Fluid.Pacing.OnlySettledSuccessUsesPreset", FluidOnlySettledSuccessUsesPreset);
        yield return ("Fluid.Pacing.CancellationStopsNextAction", FluidCancellationStopsNextAction);
        yield return ("Fluid.Pacing.BudgetStopsBeforePreset", FluidBudgetStopsBeforePreset);
    }

    // Invoke the real recovery loop against both the old and new optional-argument shape. The old
    // loop still runs, exposing its unconditional 1200ms spacing as a behavioral red light.
    private static Task RunFluidLoop(
        Func<CancellationToken, Task<AgentTurnResult>> turn,
        CancellationToken token,
        Func<TimeSpan, CancellationToken, Task> delay,
        Func<AgentTurnResult, TimeSpan, TimeSpan> spacing,
        SessionBudgetGuard? budget = null)
    {
        var method = typeof(AutoPlayRecovery).GetMethod(nameof(AutoPlayRecovery.RunAsync))!;
        var args = method.GetParameters().Select(parameter => parameter.Name switch
        {
            "turn" => (object)turn,
            "report" => new Action<AgentTurnResult>(_ => { }),
            "cancellationToken" => token,
            "delay" => delay,
            "budgetGuard" => budget,
            "stepInterval" => new Func<TimeSpan>(() => TimeSpan.FromMilliseconds(1200)),
            "settledActionSpacing" => spacing,
            _ => parameter.DefaultValue
        }).ToArray();
        return (Task)method.Invoke(null, args)!;
    }

    private static async Task<List<TimeSpan>> FluidDelays(AgentTurnResult result, int modelLatencyMs = 0)
    {
        var delays = new List<TimeSpan>();
        var turns = 0;
        var settings = System.Text.Json.JsonSerializer.Deserialize<AgentSettings>("{\"FluidPlayEnabled\":true}")!;
        try
        {
            await RunFluidLoop(async _ =>
            {
                if (++turns > 1) throw new AutoPlayStoppedException("fixture complete");
                if (modelLatencyMs > 0) await Task.Delay(modelLatencyMs);
                return result;
            }, CancellationToken.None, (duration, _) =>
            {
                delays.Add(duration);
                return Task.CompletedTask;
            }, (receipt, elapsed) =>
            {
                var resolver = typeof(AgentSettings).GetMethod("ResolveAutoPlayStepDelay");
                Assert.NotNull(resolver);
                return (TimeSpan)resolver!.Invoke(settings, new object[] { receipt.RequestsSpent, elapsed })!;
            });
        }
        catch (AutoPlayStoppedException ex) when (ex.Message == "fixture complete") { }
        Assert.Equal(2, turns);
        return delays;
    }

    private static async Task FluidCachedActionGetsShortGap()
    {
        var delays = await FluidDelays(new AgentTurnResult { Acted = "play_card", RequestsSpent = 0 });
        Assert.Equal("250", string.Join(",", delays.Select(delay => delay.TotalMilliseconds)));
    }

    private static async Task FluidModelLatencyIsNotStacked()
    {
        var delays = await FluidDelays(new AgentTurnResult { Acted = "play_card", RequestsSpent = 1 }, modelLatencyMs: 300);
        Assert.Equal(0, delays.Count, "A settled model turn already slower than the fluid gap must not add 1200ms.");
    }

    private static async Task FluidOnlySettledSuccessUsesPreset()
    {
        var cases = new (AgentTurnResult Result, string Expected)[]
        {
            (new() { Error = "network" }, "2000,1200"),
            (new() { WaitingForGame = true }, "1000,1200"),
            (new() { WaitingForGame = true, WaitingForPlayer = true }, "1000,1200"),
            (new() { Acted = "play_card", WaitingForGame = true }, "1000,1200"),
            (new() { Acted = "play_card", WaitingForPlayer = true }, "1200"),
            (new() { Acted = " " }, "1200"),
            (new() { Acted = "play_card", ExecutedUnsettled = true }, "2000,1200"),
            (new() { ReasoningBudgetExhausted = true, Error = "reasoning" }, "2000,1200"),
            (new() { Acted = "play_card", Error = "rejected" }, "2000,1200"),
            (new(), "2000,1200")
        };
        foreach (var (result, expected) in cases)
        {
            var delays = await FluidDelays(result);
            Assert.Equal(expected, string.Join(",", delays.Select(delay => delay.TotalMilliseconds)));
        }
    }

    private static async Task FluidCancellationStopsNextAction()
    {
        using var cancellation = new CancellationTokenSource();
        var turns = 0;
        try
        {
            await RunFluidLoop(_ =>
            {
                turns++;
                return Task.FromResult(new AgentTurnResult { Acted = "play_card", RequestsSpent = 0 });
            }, cancellation.Token, (duration, token) =>
            {
                Assert.Equal(TimeSpan.FromMilliseconds(250), duration);
                cancellation.Cancel();
                return Task.FromCanceled(token);
            }, (_, _) => TimeSpan.FromMilliseconds(250));
            throw new Exception("Expected cancellation");
        }
        catch (OperationCanceledException) when (cancellation.IsCancellationRequested) { }
        Assert.Equal(1, turns);
    }

    private static async Task FluidBudgetStopsBeforePreset()
    {
        var turns = 0;
        try
        {
            await RunFluidLoop(_ =>
            {
                turns++;
                return Task.FromResult(new AgentTurnResult { Acted = "play_card", RequestsSpent = 1 });
            }, CancellationToken.None,
                (_, _) => throw new Exception("Budget stop must happen before pacing"),
                (_, _) => throw new Exception("Budget stop must happen before spacing resolution"),
                new SessionBudgetGuard(null, 1));
            throw new Exception("Expected budget stop");
        }
        catch (AutoPlayStoppedException ex) { Assert.Equal(StopKindPolicy.Budget, ex.Kind); }
        Assert.Equal(1, turns);
    }

    public static async Task HttpFailuresKeepStatusWithoutStreamReplay()
    {
        foreach (var status in new[] { 401, 403, 404, 408, 429, 500, 503 })
        {
            var handler = new FailureHandler(status);
            using var http = new HttpClient(handler);
            var client = new OpenAiCompatibleClient(new LlmEndpoint { BaseUrl = "https://example.test/v1" }, httpClient: http);
            try
            {
                await client.CompleteAsync(new LlmRequest
                {
                    Model = "test", Messages = new[] { LlmMessage.User("test") }, Stream = true
                }, CancellationToken.None);
                throw new Exception("Expected HTTP failure");
            }
            catch (LlmException ex) { Assert.Equal<int?>(status, ex.StatusCode); }
            Assert.Equal(1, handler.Calls);
        }
    }

    private sealed class FailureHandler(int status) : HttpMessageHandler
    {
        public int Calls { get; private set; }
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            Calls++;
            return Task.FromResult(new HttpResponseMessage((System.Net.HttpStatusCode)status)
            {
                Content = new StringContent("stream request failed")
            });
        }
    }

    public static async Task RepeatedNoActionStops()
    {
        var calls = 0;
        var delays = new List<double>();
        try
        {
            await AutoPlayRecovery.RunAsync(_ =>
            {
                calls++;
                return Task.FromResult(new AgentTurnResult());
            }, _ => { }, CancellationToken.None, (duration, _) =>
            {
                delays.Add(duration.TotalSeconds);
                return Task.CompletedTask;
            });
            throw new Exception("Expected recovery stop");
        }
        catch (AutoPlayStoppedException) { }
        Assert.Equal(3, calls);
        Assert.Equal("2,4", string.Join(",", delays));
    }

    public static Task WaitingDoesNotHideFailures()
    {
        var policy = new AutoPlayRecovery();
        var failed = new AgentTurnResult { Error = "network" };
        Assert.Null(policy.Observe(failed).StopReason);
        for (var i = 0; i < 100; i++)
            Assert.Null(policy.Observe(new AgentTurnResult { WaitingForGame = true }).StopReason);
        Assert.Null(policy.Observe(failed).StopReason);
        Assert.NotNull(policy.Observe(failed).StopReason);
        return Task.CompletedTask;
    }

    public static Task CompanionMapWaitDoesNotStopAutoPlay()
    {
        var policy = new AutoPlayRecovery();
        var wait = new AgentTurnResult
        {
            Reasoning = "等待你选择地图节点，随后投同一格。",
            WaitingForGame = true,
            ToolRounds = 0,
            RequestsSpent = 0
        };
        for (var i = 0; i < 8; i++)
        {
            Assert.Null(policy.Observe(wait).StopReason);
        }

        return Task.CompletedTask;
    }

    /// <summary>
    /// The companion's map wait is on the human host, who may deliberate for minutes. It must not run
    /// the 150-second "game may be stuck" clock that stops auto-play; a game-driven wait still does.
    /// </summary>
    public static Task PlayerDrivenWaitNeverRunsTheStuckClock()
    {
        var clock = typeof(AutoPlayRecovery).GetField("_waitingForGameSince",
            System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic)!;
        var policy = new AutoPlayRecovery();
        var hostWait = new AgentTurnResult { WaitingForGame = true, WaitingForPlayer = true };
        Assert.Null(policy.Observe(hostWait).StopReason);
        // Pretend the host has been deciding far past the limit.
        clock.SetValue(policy, DateTimeOffset.UtcNow - NoProgressPolicy.WaitingForGameLimit - TimeSpan.FromMinutes(5));
        Assert.Null(policy.Observe(hostWait).StopReason);

        var gameWait = new AgentTurnResult { WaitingForGame = true };
        Assert.Null(policy.Observe(gameWait).StopReason);
        clock.SetValue(policy, DateTimeOffset.UtcNow - NoProgressPolicy.WaitingForGameLimit - TimeSpan.FromSeconds(1));
        Assert.NotNull(policy.Observe(gameWait).StopReason);
        return Task.CompletedTask;
    }

    public static Task SuccessfulActionResetsFailures()
    {
        var policy = new AutoPlayRecovery();
        policy.Observe(new AgentTurnResult());
        policy.Observe(new AgentTurnResult());
        policy.Observe(new AgentTurnResult { Acted = "play_card" });
        Assert.Null(policy.Observe(new AgentTurnResult()).StopReason);
        Assert.NotNull(policy.Observe(new AgentTurnResult { RequiresConfiguration = true, Error = "HTTP 401" }).StopReason);
        return Task.CompletedTask;
    }

    public static async Task CancelDuringBackoffPreventsNextTurn()
    {
        using var cancellation = new CancellationTokenSource();
        var calls = 0;
        try
        {
            await AutoPlayRecovery.RunAsync(_ =>
            {
                calls++;
                throw new HttpRequestException("offline");
            }, _ => { }, cancellation.Token, (_, token) =>
            {
                cancellation.Cancel();
                return Task.FromCanceled(token);
            });
        }
        catch (OperationCanceledException) when (cancellation.IsCancellationRequested) { }
        Assert.Equal(1, calls);
    }

    public static async Task TimeoutFailureDoesNotLookLikeUserCancel()
    {
        using var lifetime = new CancellationTokenSource();
        var calls = 0;
        try
        {
            await AutoPlayRecovery.RunAsync(token =>
            {
                Assert.False(token.IsCancellationRequested);
                calls++;
                if (calls >= 2)
                {
                    lifetime.Cancel();
                }

                throw new LlmException("LLM request timed out.", 408);
            }, _ => { }, lifetime.Token, (_, _) => Task.CompletedTask);
        }
        catch (OperationCanceledException) when (lifetime.IsCancellationRequested)
        {
        }
        catch (AutoPlayStoppedException)
        {
        }

        Assert.True(calls >= 2, "timeout LlmException must be retryable, not treated as user cancel");
    }

    public static Task ThinkingBudgetExhaustionDoesNotSpendGenericFailureBudget()
    {
        var policy = new AutoPlayRecovery();
        var exhausted = new AgentTurnResult
        {
            Error = "The model returned an empty assistant message.",
            ReasoningBudgetExhausted = true
        };

        Assert.Null(policy.Observe(new AgentTurnResult { Error = "network" }).StopReason);
        Assert.Null(policy.Observe(new AgentTurnResult { Error = "network" }).StopReason);
        Assert.Null(policy.Observe(exhausted).StopReason);
        Assert.NotNull(policy.Observe(new AgentTurnResult { Error = "network" }).StopReason);
        return Task.CompletedTask;
    }

    public static Task ThinkingBudgetExhaustionStopsAtItsOwnLimit()
    {
        var policy = new AutoPlayRecovery();
        var exhausted = new AgentTurnResult
        {
            Error = "The model returned an empty assistant message.",
            ReasoningBudgetExhausted = true
        };

        for (var turn = 1; turn < NoProgressPolicy.ReasoningBudgetLimit; turn++)
        {
            var next = policy.Observe(exhausted);
            Assert.Null(next.StopReason);
            Assert.True(next.Delay > TimeSpan.Zero, "a provider-limited thinking turn should back off before retrying");
        }

        var stop = policy.Observe(exhausted);
        Assert.NotNull(stop.StopReason);
        Assert.Equal(StopKindPolicy.Failed, stop.StopKind);
        Assert.Contains("输出预算", stop.StopReason!, StringComparison.Ordinal);
        return Task.CompletedTask;
    }

    public static Task SuccessfulActionClearsThinkingBudgetExhaustion()
    {
        var policy = new AutoPlayRecovery();
        var exhausted = new AgentTurnResult
        {
            Error = "The model returned an empty assistant message.",
            ReasoningBudgetExhausted = true
        };

        for (var turn = 1; turn < NoProgressPolicy.ReasoningBudgetLimit; turn++)
        {
            Assert.Null(policy.Observe(exhausted).StopReason);
        }

        Assert.Null(policy.Observe(new AgentTurnResult { Acted = "end_turn", StateFingerprint = "progress" }).StopReason);
        for (var turn = 1; turn < NoProgressPolicy.ReasoningBudgetLimit; turn++)
        {
            Assert.Null(policy.Observe(exhausted).StopReason);
        }

        Assert.NotNull(policy.Observe(exhausted).StopReason);
        return Task.CompletedTask;
    }

    // --- No-progress guard -----------------------------------------------------------------------

    /// <summary>
    /// A legal action that changes nothing is the spin the old success branch reset away: every turn
    /// looked successful, so the failure budget never grew. The same (action, state) pair has to be
    /// treated as no progress and stop the session.
    /// </summary>
    public static Task UnchangedActionStopsTheLoop()
    {
        var policy = new AutoPlayRecovery();
        var same = new AgentTurnResult
        {
            Acted = "play_card",
            StateFingerprint = "same-state",
            ActResultJson = """{"action":"play_card","status":"completed","stable":true}"""
        };

        // The first occurrence records the pair; the run reaches the threshold on the third turn.
        for (var turn = 1; turn < NoProgressPolicy.RepeatThreshold; turn++)
        {
            Assert.Null(policy.Observe(same).StopReason);
        }

        var stop = policy.Observe(same);
        Assert.NotNull(stop.StopReason);
        Assert.Equal(StopKindPolicy.Failed, stop.StopKind);
        Assert.Equal(TimeSpan.Zero, stop.Delay);
        Assert.Contains("play_card", stop.StopReason!, StringComparison.Ordinal);
        return Task.CompletedTask;
    }

    /// <summary>
    /// The other half of the truth table: the guard must not fire on real progress, or it would stop
    /// healthy sessions. A changed action, a changed state, or a turn with no fingerprint at all is
    /// not a repeat.
    /// </summary>
    public static Task ProgressResetsTheRepeatRun()
    {
        // Alternating actions on a frozen state is not "the same action repeated".
        var alternating = new AutoPlayRecovery();
        for (var turn = 0; turn < 10; turn++)
        {
            var action = turn % 2 == 0 ? "play_card" : "end_turn";
            Assert.Null(alternating.Observe(new AgentTurnResult { Acted = action, StateFingerprint = "frozen" }).StopReason);
        }

        // The same action that keeps moving the state forward is progress, not a spin.
        var moving = new AutoPlayRecovery();
        for (var turn = 0; turn < 10; turn++)
        {
            Assert.Null(moving.Observe(new AgentTurnResult { Acted = "play_card", StateFingerprint = "state-" + turn }).StopReason);
        }

        // Two identical turns, then real progress, then two more: the run never reaches the threshold.
        var mixed = new AutoPlayRecovery();
        for (var cycle = 0; cycle < 5; cycle++)
        {
            Assert.Null(mixed.Observe(new AgentTurnResult { Acted = "play_card", StateFingerprint = "a" }).StopReason);
            Assert.Null(mixed.Observe(new AgentTurnResult { Acted = "play_card", StateFingerprint = "a" }).StopReason);
            Assert.Null(mixed.Observe(new AgentTurnResult { Acted = "play_card", StateFingerprint = "b" }).StopReason);
        }

        // A turn that read no state cannot prove a stall, so it must never stop by itself.
        var fingerprintless = new AutoPlayRecovery();
        for (var turn = 0; turn < 10; turn++)
        {
            Assert.Null(fingerprintless.Observe(new AgentTurnResult { Acted = "play_card" }).StopReason);
        }

        return Task.CompletedTask;
    }

    /// <summary>
    /// A pending act is not a failure, so it must not spend the retry budget: three hard failures are
    /// still required to stop, even with four executed-but-unsettled turns in between.
    /// </summary>
    public static Task UnsettledTurnsDoNotSpendTheRetryBudget()
    {
        var policy = new AutoPlayRecovery();
        Assert.Null(policy.Observe(new AgentTurnResult { Error = "network" }).StopReason);
        Assert.Null(policy.Observe(new AgentTurnResult { Error = "network" }).StopReason);

        for (var turn = 1; turn < NoProgressPolicy.UnsettledLimit; turn++)
        {
            Assert.Null(policy.Observe(new AgentTurnResult
            {
                Acted = "play_card",
                ExecutedUnsettled = true,
                StateFingerprint = "pending-" + turn
            }).StopReason);
        }

        // The hard failures still need a third one to stop; none of the pending turns counted.
        Assert.NotNull(policy.Observe(new AgentTurnResult { Error = "network" }).StopReason);
        return Task.CompletedTask;
    }

    /// <summary>
    /// "Not a failure" must not mean "wait forever": a run of pending turns has its own upper bound.
    /// </summary>
    public static Task UnsettledRunStopsAtItsLimit()
    {
        var policy = new AutoPlayRecovery();
        for (var turn = 1; turn < NoProgressPolicy.UnsettledLimit; turn++)
        {
            var pending = policy.Observe(new AgentTurnResult
            {
                Acted = "play_card",
                ExecutedUnsettled = true,
                StateFingerprint = "pending"
            });
            Assert.Null(pending.StopReason);
            Assert.True(pending.Delay > TimeSpan.Zero, "an unsettled turn should back off before asking again");
        }

        var stop = policy.Observe(new AgentTurnResult
        {
            Acted = "play_card",
            ExecutedUnsettled = true,
            StateFingerprint = "pending"
        });
        Assert.NotNull(stop.StopReason);
        Assert.Equal(StopKindPolicy.Failed, stop.StopKind);
        Assert.Equal(TimeSpan.Zero, stop.Delay);
        return Task.CompletedTask;
    }

    /// <summary>
    /// The limit counts a run, not a total: one settled turn in the middle restarts the count, so a
    /// session that is slow but still making progress is never stopped.
    /// </summary>
    public static Task SettledTurnClearsTheUnsettledRun()
    {
        var policy = new AutoPlayRecovery();
        for (var turn = 1; turn < NoProgressPolicy.UnsettledLimit; turn++)
        {
            Assert.Null(policy.Observe(new AgentTurnResult
            {
                Acted = "play_card",
                ExecutedUnsettled = true,
                StateFingerprint = "first-" + turn
            }).StopReason);
        }

        Assert.Null(policy.Observe(new AgentTurnResult { Acted = "end_turn", StateFingerprint = "settled" }).StopReason);

        for (var turn = 1; turn < NoProgressPolicy.UnsettledLimit; turn++)
        {
            Assert.Null(policy.Observe(new AgentTurnResult
            {
                Acted = "play_card",
                ExecutedUnsettled = true,
                StateFingerprint = "second-" + turn
            }).StopReason);
        }

        Assert.NotNull(policy.Observe(new AgentTurnResult
        {
            Acted = "play_card",
            ExecutedUnsettled = true,
            StateFingerprint = "second-final"
        }).StopReason);
        return Task.CompletedTask;
    }

    /// <summary>
    /// The waiting branch already refuses to erase earlier failures; a pending turn has the same
    /// duty, or a slow animation would heal a dying endpoint.
    /// </summary>
    public static Task UnsettledTurnsDoNotEraseEarlierFailures()
    {
        var policy = new AutoPlayRecovery();
        Assert.Null(policy.Observe(new AgentTurnResult { Error = "network" }).StopReason);
        Assert.Null(policy.Observe(new AgentTurnResult { Error = "network" }).StopReason);
        Assert.Null(policy.Observe(new AgentTurnResult
        {
            Acted = "play_card",
            ExecutedUnsettled = true,
            StateFingerprint = "pending"
        }).StopReason);

        Assert.NotNull(policy.Observe(new AgentTurnResult { Error = "network" }).StopReason);
        return Task.CompletedTask;
    }

    /// <summary>
    /// The AgentLoop half of the fix. Its pending branch needs a bridge that never settles to reach,
    /// so the return shape is pinned here: the act stays an act, the turn carries the unsettled flag,
    /// and no error is reported for it.
    /// </summary>
    public static void PendingActReturnsWithoutAnError()
    {
        var body = AgentSourceFixture.WithoutWhitespace(
            AgentSourceFixture.DeclarationBody(
                AgentSourceFixture.Read("STS2AIAgent/Agent/AgentLoop.Act.cs"),
                "private async Task<(string? Action, string ResultJson, string? Fingerprint, bool Unsettled, string? Error)> ExecuteActAsync("));

        Assert.Contains(
            "return(action,result,NoProgressPolicy.Fingerprint(latest),!settled,null);",
            body,
            StringComparison.Ordinal);
    }
}

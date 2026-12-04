using System.Text.Json;
using STS2AIAgent.Config;
using STS2AIAgent.Llm;
using STS2AIAgent.Localization;
using STS2AIAgent.Server;

namespace STS2AIAgent.Agent;

internal sealed partial class AgentLoop
{
    private const int MaxToolRounds = 8;
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = null,
        WriteIndented = false
    };

    private readonly IGameBridge _bridge;
    private readonly ILlmClientFactory _factory;
    private readonly Func<AgentSettings> _settings;
    private readonly Func<string?>? _teamContext;
    private readonly Func<SessionBudgetGuard?>? _budgetGuard;
    private readonly Func<IReadOnlyList<DecisionLogEntry>>? _recentDecisions;
    private readonly Func<int>? _lastPromptTokens;
    private readonly IActionDecider? _decider;
    private readonly Func<IActionDecider?>? _deciderProvider;
    private readonly StrategyStore? _strategyStore;
    private readonly Func<double>? _confidenceThreshold;
    private readonly Func<string, (string Id, string Text)?>? _peekPlayInstruction;
    private readonly Action<string>? _acknowledgePlayInstruction;
    private readonly Action<string>? _onReasoningDelta;
    private readonly NarrationDispatcher _narration;

    public AgentLoop(
        IGameBridge bridge,
        ILlmClientFactory factory,
        Func<AgentSettings> settings,
        Func<string?>? teamContext = null,
        Func<SessionBudgetGuard?>? budgetGuard = null,
        Func<IReadOnlyList<DecisionLogEntry>>? recentDecisions = null,
        Func<int>? lastPromptTokens = null,
        IActionDecider? decider = null,
        StrategyStore? strategyStore = null,
        Func<double>? confidenceThreshold = null,
        Func<IActionDecider?>? deciderProvider = null,
        Func<string, (string Id, string Text)?>? peekPlayInstruction = null,
        Action<string>? acknowledgePlayInstruction = null,
        Action<string>? onReasoningDelta = null,
        NarrationDispatcher? narration = null)
    {
        _bridge = bridge;
        _factory = factory;
        _settings = settings;
        _teamContext = teamContext;
        _budgetGuard = budgetGuard;
        _recentDecisions = recentDecisions;
        _lastPromptTokens = lastPromptTokens;
        _decider = decider;
        _strategyStore = strategyStore;
        _confidenceThreshold = confidenceThreshold;
        _peekPlayInstruction = peekPlayInstruction;
        _acknowledgePlayInstruction = acknowledgePlayInstruction;
        _narration = narration ?? new NarrationDispatcher();
        // The streaming partial the caller wants to show while a reply is still arriving. It stays a
        // callback rather than a field on the result because a partial is only meaningful in flight.
        _onReasoningDelta = onReasoningDelta;
        // A live provider wins over the captured instance: the runtime constructs once, but the
        // Jev configuration can appear after that, and a decider frozen at construction is the
        // dual-layer toggle that never turns on.
        _deciderProvider = deciderProvider;
    }

    /// <summary>The decider for this turn: the live provider's answer when wired, else the captured one.</summary>
    private IActionDecider? ResolveDecider()
    {
        return _deciderProvider?.Invoke() ?? _decider;
    }

    public async Task<AgentTurnResult> ChatAsync(
        string userText,
        IReadOnlyList<ChatTurn> history,
        ChatOptions options,
        CancellationToken cancellationToken,
        Action<string>? checkState = null)
    {
        var settings = _settings();
        var resolved = options.TeammateConversation ? settings.ResolvePlayModel() : settings.ResolveConversationModel();
        var system = options.TeammateConversation ? PlayPrompt.TeammateChatSystem : PlayPrompt.ChatSystem;
        var languageInstruction = PlayPrompt.ReplyLanguageInstruction(settings.ReplyLanguage);
        if (languageInstruction.Length > 0)
        {
            system += Environment.NewLine + languageInstruction;
        }

        if (!string.IsNullOrWhiteSpace(options.ExtraSystemInstruction))
        {
            system += Environment.NewLine + options.ExtraSystemInstruction.Trim();
        }

        var messages = new List<LlmMessage>
        {
            LlmMessage.System(system, ContextPart.Static)
        };

        // The conversation stream carries display-only turns as well -- the reasoning and the action a
        // turn took, drawn as their own bubbles. They have roles no provider accepts, so only the two
        // conversational roles are replayed; the rest exist for the page that renders them.
        // Tagged History so the budget pass is the only thing allowed to drop them.
        foreach (var turn in history.Where(turn => turn.Role is "user" or "assistant").TakeLast(12))
        {
            messages.Add(new LlmMessage { Role = turn.Role, Content = turn.Text, ContextPart = ContextPart.History });
        }

        if (options.AttachState)
        {
            var state = await _bridge.GetCompactStateJsonAsync(cancellationToken);
            checkState?.Invoke(state);
            messages.Add(LlmMessage.User("Current compact game state:\n" + state, part: ContextPart.State));
        }

        byte[]? screenshot = null;
        var visionNote = await TryDescribeOrAttachVisionAsync(
            resolved,
            settings,
            options.AttachScreenshot,
            cancellationToken);
        if (visionNote.Caption != null)
        {
            messages.Add(LlmMessage.User(visionNote.Caption, part: ContextPart.State));
        }

        screenshot = visionNote.AttachToPrimary ? visionNote.Jpeg : null;
        messages.Add(LlmMessage.User(userText, screenshot));

        // There is no "act" switch in the overlay: the conversation is read-only unless the player's
        // own words ask it to play. The explicit phrase is the whole opt-in, so a message that is not
        // asking for a move never moves one.
        var allowAct = !options.TeammateConversation &&
            !options.ReadOnly &&
            PlayIntent.Detect(userText);
        AppendJsonActFallbackIfNeeded(messages, resolved, allowAct);
        var tools = allowAct ? AgentTools.Play : AgentTools.ReadOnly;
        return await CompleteWithToolsAsync(
            resolved,
            messages,
            tools,
            allowAct,
            stopAfterAct: false,
            cancellationToken,
            checkState,
            initialUsage: visionNote.Usage,
            initialRequests: visionNote.RequestsSpent);
    }

    public async Task<AgentTurnResult> PlayOnceAsync(CancellationToken cancellationToken, Action<string>? checkState = null, Action<string>? reportPhase = null, Action<double?>? observeDecider = null)
    {
        var clock = new TurnClock();
        void Phase(string phase)
        {
            clock.Next(phase == PlayPhases.ReadingState ? "state"
                : phase == PlayPhases.WaitingForGame ? "wait"
                : phase == PlayPhases.ExecutingAction ? "action" : "decision");
            reportPhase?.Invoke(phase);
        }
        try
        {
            return clock.Attach(await PlayOnceCoreAsync(cancellationToken, checkState, Phase, observeDecider, clock));
        }
        catch (AgentTurnCanceledException ex)
        {
            _narration.Invalidate();
            throw new AgentTurnCanceledException(clock.Attach(ex.Receipt), ex, cancellationToken);
        }
        catch (OperationCanceledException ex) when (cancellationToken.IsCancellationRequested)
        {
            _narration.Invalidate();
            throw new AgentTurnCanceledException(clock.Attach(new AgentTurnResult()), ex, cancellationToken);
        }
        catch (AutoPlayStoppedException ex)
        {
            _narration.Invalidate();
            ex.Receipt = clock.Attach(ex.Receipt ?? new AgentTurnResult());
            throw;
        }
    }

    private async Task<AgentTurnResult> PlayOnceCoreAsync(CancellationToken cancellationToken, Action<string>? checkState, Action<string>? reportPhase, Action<double?>? observeDecider, TurnClock clock)
    {
        reportPhase?.Invoke(PlayPhases.ReadingState);
        if (checkState != null) checkState(await _bridge.GetCompactStateJsonAsync(cancellationToken));
        var settings = _settings();
        var resolved = settings.ResolvePlayModel();
        reportPhase?.Invoke(PlayPhases.WaitingForGame);
        var actionable = await _bridge.WaitUntilActionableAsync(TimeSpan.FromSeconds(20), cancellationToken);
        if (!actionable)
        {
            checkState?.Invoke(await _bridge.GetCompactStateJsonAsync(cancellationToken));
            return new AgentTurnResult
            {
                Error = "Timed out waiting for an actionable state.",
                WaitingForGame = true,
                ToolRounds = 0,
                RequestsSpent = 0
            };
        }

        clock.Next("state");
        var stateJson = await _bridge.GetCompactStateJsonAsync(cancellationToken);
        _narration.ObserveScope(ReadRunId(stateJson), settings.FluidPlayEnabled);
        checkState?.Invoke(stateJson);

        // Dual-layer mode: when a decider is wired in, Jev picks the concrete action and the LLM only
        // plans. A confident-enough Jev answer is executed here and the LLM prompt below never runs;
        // a low-confidence or failed answer falls through to it, so an unsure fast model can never
        // strand the turn -- the slow path is always there to take over. The per-role toggle is read
        // live from settings, so switching the mode off stops Jev on the very next turn without
        // rebuilding the loop. The companion instance reads the co-op toggle; the host reads solo.
        var dualLayerOn = _teamContext != null
            ? settings.DualLayerCoopEnabled
            : settings.DualLayerSoloEnabled;
        // A player's one-shot instruction must reach the very next decision, not be skipped by a
        // confident Jev action. This turn uses the regular model when guidance is queued.
        var playInstruction = _peekPlayInstruction?.Invoke(stateJson);

        // Combat belongs to the external solver when one is installed and armed. Checked before every
        // planner so the two controllers never issue a play_card on the same frame; a queued player
        // instruction still outranks it, because the player asked for that move.
        //
        // The stall check is what keeps this from becoming a deadlock. The solver's own settings can
        // tell it to stop mid-fight (a worsening recalculation is the common one), and yielding on
        // "installed and armed" alone left both controllers idle on a fully playable board -- see
        // ExternalSolverStall. A fight this build takes back is played by the normal planners below.
        if (playInstruction == null && ExternalCombatSolverPolicy.ShouldYieldNow(stateJson)
            && !SolverHasStalled(stateJson))
        {
            // The solver plays, so this loop has no card to narrate -- but a silent fight is the one
            // thing a viewer notices. Say one line about the board at the top of each turn instead:
            // what is coming, how much health is left, who is still standing. It deliberately names
            // no card, because the solver's route is not readable from here.
            await NarrateCombatSituationAsync(stateJson, cancellationToken);
            reportPhase?.Invoke(PlayPhases.WaitingForGame);
            return new AgentTurnResult
            {
                DelegatedToExternalSolver = true,
                Reasoning = Loc.T("战斗已交给外部求解器，本模组负责地图、奖励、商店和篝火。"),
                ToolRounds = 0,
                RequestsSpent = 0
            };
        }

        if (playInstruction == null && await TryForcedMoveAsync(stateJson, cancellationToken, checkState, reportPhase) is { } forced) return forced;

        // Local patch: the rest of a planned combat turn plays without a model call while it still
        // holds. Queued player guidance outranks the plan; a new viewer suggestion steers it -- the
        // model gets the unplayed steps and the suggestion and edits the plan.
        clock.Next("guidance");
        _guidance = await ReadGuidanceAsync(cancellationToken);
        clock.Next("decision");
        var steered = _guidance is { Items.Count: > 0 } board && board.Version != _guidanceSeen;
        if (playInstruction != null)
        {
            _turnPlan = null;
            _steer = null;
        }
        else if (steered && _turnPlan != null)
        {
            DropTurnPlan(stateJson, "a viewer just made a suggestion (see the live viewer suggestions).");
        }
        else if ((!dualLayerOn || _turnPlan?.JevFallbackOwned == true)
                 && await TryPlannedStepAsync(stateJson, cancellationToken, checkState, reportPhase) is { } planned)
        {
            // A turn plan is the slow model's own output, so it only plays when the slow model owns
            // the turn. In dual-layer mode the execution model decides every action; letting the
            // LLM's plan play first meant Jev was never called at all. The live 2026-12-02 run showed
            // "按本回合计划 (2/2), requests_spent: 0" on every combat action -- the fast layer was
            // configured, wired and completely idle while each card cost a full model round trip.
            //
            // The one exception is a plan this turn's own Jev fallback wrote: Jev already answered
            // and refused this frame, so replaying the slow model's remaining legal steps costs no
            // extra round trip. Measured on the 2026-12-02 run, re-asking per card was where the
            // 20-30 s gaps between plays came from.
            planned.DecisionSource = "plan";
            return planned;
        }

        var pending = new AgentTurnResult { RequestsSpent = 0 };
        if (playInstruction == null && !steered && _steer == null && dualLayerOn && ResolveDecider() is { } decider && _strategyStore is { } store)
        {
            clock.Source = "jev";
            reportPhase?.Invoke(PlayPhases.AskingJev);
            pending = await TryDecideWithJevAsync(decider, store, cancellationToken, checkState, reportPhase, observeDecider);
            if (pending.Acted != null || pending.Error != null || pending.WaitingForGame)
            {
                return pending;
            }
        }

        // The fallback half of the same dual-layer engine: when Jev could not commit, the slow model
        // still works from the planner's standing strategy instead of re-deriving one from the frame.
        return await PlayFallbackWithModelAsync(
            settings, resolved, stateJson, pending, dualLayerOn, cancellationToken, checkState, reportPhase,
            playInstruction, clock);
    }

    public async Task<string> TestConnectionAsync(CancellationToken cancellationToken)
    {
        var results = await TestConfiguredRolesAsync(force: true, cancellationToken);
        var play = results.FirstOrDefault(item => item.Role == ModelRoleNames.Play);
        return play.Record.Status == "verified" ? "ok" : play.Record.Error ?? "failed";
    }

    public async Task<IReadOnlyList<ModelRoleProbeResult>> TestConfiguredRolesAsync(bool force, CancellationToken cancellationToken)
    {
        var settings = _settings();
        var results = new List<ModelRoleProbeResult>();
        var cache = new Dictionary<string, ModelRoleTestRecord>(StringComparer.Ordinal);
        foreach (var role in new[] { ModelRoleNames.Conversation, ModelRoleNames.Play, ModelRoleNames.Vision })
        {
            cancellationToken.ThrowIfCancellationRequested();
            var resolved = ModelRoleProbe.Resolve(settings, role);
            if (role == ModelRoleNames.Vision && resolved == null)
            {
                results.Add(new ModelRoleProbeResult(role, ModelRoleProbe.Unused(role), false));
                continue;
            }

            if (resolved == null)
            {
                results.Add(new ModelRoleProbeResult(role, ModelRoleProbe.Unverified(role, null), false));
                continue;
            }

            var current = ModelRoleProbe.Current(settings, role);
            var fingerprint = ModelRoleProbe.Fingerprint(resolved);
            if (!force && current.Status == "verified" && current.Fingerprint == fingerprint)
            {
                results.Add(new ModelRoleProbeResult(role, current, true));
                continue;
            }

            if (cache.TryGetValue(fingerprint, out var cached))
            {
                results.Add(new ModelRoleProbeResult(role, CopyForRole(cached, role), false));
                continue;
            }

            try
            {
                var client = CreateClient(resolved.Endpoint);
                await client.PingAsync(resolved.Model.Model, cancellationToken);
                cancellationToken.ThrowIfCancellationRequested();
                var record = ModelRoleProbe.FromSuccess(role, resolved);
                cache[fingerprint] = record;
                results.Add(new ModelRoleProbeResult(role, record, false));
            }
            catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
            {
                throw;
            }
            catch (Exception ex)
            {
                var record = ModelRoleProbe.FromException(role, resolved, ex);
                cache[fingerprint] = record;
                results.Add(new ModelRoleProbeResult(role, record, false));
            }
        }

        return results;
    }

    private static ModelRoleTestRecord CopyForRole(ModelRoleTestRecord source, string role)
    {
        return new ModelRoleTestRecord
        {
            Role = role,
            Status = source.Status,
            CapabilityStatus = source.CapabilityStatus,
            EndpointId = source.EndpointId,
            EndpointName = source.EndpointName,
            ModelId = source.ModelId,
            ModelName = source.ModelName,
            Fingerprint = source.Fingerprint,
            StatusCode = source.StatusCode,
            Error = source.Error,
            NextStep = source.NextStep,
            TestedAt = source.TestedAt
        };
    }

    private async Task<AgentTurnResult> CompleteWithToolsAsync(
        ResolvedModel resolved,
        List<LlmMessage> messages,
        IReadOnlyList<LlmTool> tools,
        bool allowAct,
        bool stopAfterAct,
        CancellationToken cancellationToken,
        Action<string>? checkState = null,
        LlmUsage? initialUsage = null,
        int initialRequests = 0,
        Action<string>? reportPhase = null,
        Action? onFirstPrimaryRequest = null)
    {
        string? lastText = null;
        string? lastReasoning = null;
        string? acted = null;
        string? actResult = null;
        string? actPreState = null;
        string? actArguments = null;
        string? lastActError = null;
        string? actFingerprint = null;
        var actUnsettled = false;
        var rounds = 0;
        var accumulatedUsage = initialUsage;
        var requestsSpent = initialRequests;
        var toolStreamFallbackTried = false;

        void RememberAccepted(string action, string response, string? reason)
        {
            acted = action;
            actResult = response;
            // The frame the act was chosen from and the arguments as executed: the two facts the
            // evidence reference needs, captured at acceptance so a later state cannot rewrite them.
            actPreState = _actStateJson;
            actArguments = _lastActArguments;
            actUnsettled = true;
            // The one-line reason the model put in the act arguments is a fallback, not an override:
            // the provider's real reasoning_content is the thinking the player asked to see, and it
            // must survive the act that followed it.
            lastReasoning ??= reason;
        }

        AgentTurnResult Receipt() => new()
        {
            AssistantText = lastText, Reasoning = lastReasoning,
            Acted = acted, ActResultJson = actResult, StateFingerprint = actFingerprint,
            PreStateJson = actPreState, ActionJson = actArguments,
            ExecutedUnsettled = actUnsettled, ToolRounds = rounds,
            Usage = accumulatedUsage, RequestsSpent = requestsSpent
        };

        try
        {
            var client = CreateClient(resolved.Endpoint);
            for (var round = 0; round < MaxToolRounds; round++)
            {
                cancellationToken.ThrowIfCancellationRequested();
                rounds = round + 1;
                if (round > 0 && allowAct && stopAfterAct && acted == null)
                {
                    await SteerWithNewGuidanceAsync(messages, cancellationToken);
                }

                if (OverWindowReason(messages, resolved, tools, round) is { } overWindow)
                {
                    return new AgentTurnResult
                    {
                        AssistantText = lastText,
                        Reasoning = lastReasoning,
                        Acted = acted,
                        ActResultJson = actResult,
                        PreStateJson = actPreState,
                        ActionJson = actArguments,
                        Error = overWindow,
                        StateFingerprint = actFingerprint,
                        ExecutedUnsettled = actUnsettled,
                        ToolRounds = rounds,
                        Usage = accumulatedUsage,
                        RequestsSpent = requestsSpent
                    };
                }

                var request = new LlmRequest
                {
                    Model = resolved.Model.Model,
                    Messages = messages.ToArray(),
                    Tools = resolved.Model.SupportsTools ? tools : null,
                    Thinking = resolved.Model.GetThinkingIntensity(),
                    ThinkingMode = resolved.Model.ThinkingMode,
                    Stream = !(allowAct && resolved.Model.SupportsTools && toolStreamFallbackTried),
                    // The only request a player watches think: the turn's own completion. Vision
                    // captions and role probes run without a callback, so their reasoning is not shown.
                    OnReasoningDelta = _onReasoningDelta
                };

                var budgetReason = _budgetGuard?.Invoke()?.CheckBudget(requestsSpent, accumulatedUsage?.TotalTokens ?? 0);
                if (budgetReason != null)
                {
                    return new AgentTurnResult
                    {
                        AssistantText = lastText,
                        Reasoning = lastReasoning,
                        Acted = acted,
                        ActResultJson = actResult,
                        PreStateJson = actPreState,
                        ActionJson = actArguments,
                        Error = budgetReason,
                        StateFingerprint = actFingerprint,
                        ExecutedUnsettled = actUnsettled,
                        ToolRounds = rounds,
                        Usage = accumulatedUsage,
                        RequestsSpent = requestsSpent
                    };
                }

                LlmCompletion completion;
                try
                {
                    cancellationToken.ThrowIfCancellationRequested();
                    // Acknowledge queued guidance only at the first primary provider dispatch.
                    // Vision/canceled preparation did not consume it; later rounds must not consume
                    // another instruction. The runtime callback is an in-memory, nonthrowing dequeue.
                    if (round == 0) onFirstPrimaryRequest?.Invoke();
                    requestsSpent++;
                    completion = await client.CompleteAsync(request, cancellationToken);
                    if (completion.Usage != null)
                    {
                        accumulatedUsage = LlmUsage.Combine(accumulatedUsage, completion.Usage);
                    }
                }
                catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
                {
                    throw;
                }
                catch (Exception ex)
                {
                    return new AgentTurnResult
                    {
                        AssistantText = lastText,
                        Reasoning = lastReasoning,
                        Acted = acted,
                        ActResultJson = actResult,
                        PreStateJson = actPreState,
                        ActionJson = actArguments,
                        StateFingerprint = actFingerprint,
                        ExecutedUnsettled = actUnsettled,
                        Error = ex.Message,
                        RequiresConfiguration = ex is LlmException { StatusCode: >= 400 and < 500 and not 408 and not 429 },
                        ToolRounds = rounds,
                        Usage = accumulatedUsage,
                        RequestsSpent = requestsSpent
                    };
                }

                lastText = completion.Content;
                lastReasoning = completion.Reasoning ?? lastReasoning;
                if (completion.ToolCalls.Count == 0)
                {
                    // A few OpenAI-compatible providers serialize tools correctly only for their
                    // non-streaming response path. No action has been accepted at this point, so
                    // one request demotion is safe; do not loop forever if the provider is simply
                    // refusing to call a tool.
                    if (allowAct &&
                        acted == null &&
                        stopAfterAct &&
                        resolved.Model.SupportsTools &&
                        request.Stream &&
                        !toolStreamFallbackTried)
                    {
                        toolStreamFallbackTried = true;
                        continue;
                    }

                    if (allowAct &&
                        acted == null &&
                        !resolved.Model.SupportsTools &&
                        ActJsonParser.TryParse(completion.Content, out var actJson))
                    {
                        var fallbackReason = TryReadActReason(actJson);
                        reportPhase?.Invoke(PlayPhases.ExecutingAction);
                        var parsedAct = await ExecuteActAsync(actJson, cancellationToken, checkState,
                            (action, response) => RememberAccepted(action, response, fallbackReason));
                        if (parsedAct.Error == null)
                        {
                            RememberTurnPlan(stopAfterAct ? actJson : "{}");
                            // The provider's reasoning_content (already in lastReasoning from this
                            // completion) is the thinking; the act-args reason only fills the gap
                            // when the provider sent none.
                            lastReasoning ??= fallbackReason;
                            acted = parsedAct.Action;
                            actResult = parsedAct.ResultJson;
                            actFingerprint = parsedAct.Fingerprint;
                            actUnsettled = parsedAct.Unsettled;
                            lastActError = null;
                            if (stopAfterAct)
                            {
                                return new AgentTurnResult
                                {
                                    AssistantText = completion.Content,
                                    Reasoning = lastReasoning,
                                    Acted = acted,
                                    ActResultJson = actResult,
                                    PreStateJson = actPreState,
                                    ActionJson = actArguments,
                                    StateFingerprint = actFingerprint,
                                    ExecutedUnsettled = actUnsettled,
                                    ToolRounds = rounds,
                                    Usage = accumulatedUsage,
                                    RequestsSpent = requestsSpent
                                };
                            }
                        }
                        else
                        {
                            lastActError = parsedAct.Error;
                        }

                        messages.Add(LlmMessage.Assistant(completion.Content));
                        messages.Add(LlmMessage.User("Act result:\n" + parsedAct.ResultJson));
                        continue;
                    }

                    return new AgentTurnResult
                    {
                        AssistantText = completion.Content,
                        Reasoning = lastReasoning,
                        Acted = acted,
                        ActResultJson = actResult,
                        PreStateJson = actPreState,
                        ActionJson = actArguments,
                        Error = acted == null
                            ? (lastActError ?? CompletionErrors.Empty(completion, completion.Reasoning, rounds))
                            : null,
                        ReasoningBudgetExhausted = acted == null && CompletionErrors.IsReasoningBudgetExhausted(completion),
                        StateFingerprint = actFingerprint,
                        ExecutedUnsettled = actUnsettled,
                        ToolRounds = rounds,
                        Usage = accumulatedUsage,
                        RequestsSpent = requestsSpent
                    };
                }

                // Carry the provider's reasoning back with the tool-call turn: DeepSeek/Kimi thinking
                // modes reject the next tool round with HTTP 400 when it is missing.
                messages.Add(LlmMessage.Assistant(completion.Content, completion.ToolCalls, completion.Reasoning));
                foreach (var call in completion.ToolCalls)
                {
                    cancellationToken.ThrowIfCancellationRequested();
                    if (string.Equals(call.Name, "act", StringComparison.OrdinalIgnoreCase))
                    {
                        if (!allowAct)
                        {
                            messages.Add(LlmMessage.Tool(call.Id, """{"error":"act is disabled in chat mode"}"""));
                            continue;
                        }

                        if (acted != null)
                        {
                            messages.Add(LlmMessage.Tool(call.Id, """{"error":"only one act is allowed per decision"}"""));
                            continue;
                        }

                        var actReason = TryReadActReason(call.ArgumentsJson);
                        reportPhase?.Invoke(PlayPhases.ExecutingAction);
                        var actOutcome = await ExecuteActAsync(call.ArgumentsJson, cancellationToken, checkState,
                            (action, response) => RememberAccepted(action, response, actReason));
                        messages.Add(LlmMessage.Tool(call.Id, actOutcome.ResultJson));
                        if (actOutcome.Error == null)
                        {
                            RememberTurnPlan(stopAfterAct ? call.ArgumentsJson : "{}");
                            // Real reasoning_content wins; the act-args reason is the fallback.
                            lastReasoning ??= actReason;
                            acted = actOutcome.Action;
                            actResult = actOutcome.ResultJson;
                            actFingerprint = actOutcome.Fingerprint;
                            actUnsettled = actOutcome.Unsettled;
                            lastActError = null;
                            if (stopAfterAct)
                            {
                                return new AgentTurnResult
                                {
                                    AssistantText = completion.Content,
                                    Reasoning = lastReasoning,
                                    Acted = acted,
                                    ActResultJson = actResult,
                                    PreStateJson = actPreState,
                                    ActionJson = actArguments,
                                    StateFingerprint = actFingerprint,
                                    ExecutedUnsettled = actUnsettled,
                                    ToolRounds = rounds,
                                    Usage = accumulatedUsage,
                                    RequestsSpent = requestsSpent
                                };
                            }
                        }
                        else
                        {
                            lastActError = actOutcome.Error;
                        }

                        continue;
                    }

                    var toolJson = await ExecuteReadToolAsync(call.Name, call.ArgumentsJson, cancellationToken, checkState);
                    messages.Add(LlmMessage.Tool(call.Id, toolJson));
                }
            }

            return new AgentTurnResult
            {
                AssistantText = lastText,
                Reasoning = lastReasoning,
                Acted = acted,
                ActResultJson = actResult,
                PreStateJson = actPreState,
                ActionJson = actArguments,
                Error = acted == null && lastActError != null
                    ? lastActError
                    : "Reached the tool-call round limit without a final answer.",
                StateFingerprint = actFingerprint,
                ExecutedUnsettled = actUnsettled,
                ToolRounds = rounds,
                Usage = accumulatedUsage,
                RequestsSpent = requestsSpent
            };
        }
        catch (OperationCanceledException ex) when (cancellationToken.IsCancellationRequested)
        {
            throw new AgentTurnCanceledException(Receipt(), ex, cancellationToken);
        }
        catch (AutoPlayStoppedException ex)
        {
            ex.Receipt = Receipt();
            throw;
        }
    }

    private async Task<(string? Caption, byte[]? Jpeg, bool AttachToPrimary, LlmUsage? Usage, int RequestsSpent)> TryDescribeOrAttachVisionAsync(
        ResolvedModel primary,
        AgentSettings settings,
        bool attachRequested,
        CancellationToken cancellationToken,
        int pendingRequests = 0,
        int pendingTokens = 0)
    {
        if (!attachRequested)
        {
            return (null, null, false, null, 0);
        }

        var vision = settings.TryResolveVisionModel();
        if (!primary.Model.SupportsVision && vision == null)
        {
            return (null, null, false, null, 0);
        }

        byte[]? jpeg;
        try
        {
            jpeg = await _bridge.CaptureScreenshotJpegAsync(cancellationToken);
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            throw;
        }
        catch
        {
            jpeg = null;
        }

        if (jpeg == null || jpeg.Length == 0)
        {
            return (null, null, false, null, 0);
        }

        if (primary.Model.SupportsVision)
        {
            return (null, jpeg, true, null, 0);
        }

        if (vision == null)
        {
            return (null, null, false, null, 0);
        }

        var visionBudget = _budgetGuard?.Invoke()?.CheckBudget(pendingRequests, pendingTokens);
        if (visionBudget != null)
        {
            return (visionBudget, jpeg, false, null, 0);
        }

        var visionRequests = 0;
        try
        {
            cancellationToken.ThrowIfCancellationRequested();
            var client = CreateClient(vision.Endpoint);
            visionRequests = 1;
            var completion = await client.CompleteAsync(new LlmRequest
            {
                Model = vision.Model.Model,
                Messages = new[]
                {
                    LlmMessage.System("Describe this Slay the Spire 2 screenshot for a non-vision gameplay model. Focus on screen type, visible cards, enemies, rewards, and UI prompts. Be concise."),
                    LlmMessage.User("Describe the current game view.", jpeg)
                },
                Thinking = vision.Model.GetThinkingIntensity(),
                ThinkingMode = vision.Model.ThinkingMode
            }, cancellationToken);

            var caption = string.IsNullOrWhiteSpace(completion.Content)
                ? "Vision model returned an empty description."
                : "Vision observation:\n" + completion.Content;
            return (caption, jpeg, false, completion.Usage, 1);
        }
        catch (OperationCanceledException ex) when (cancellationToken.IsCancellationRequested)
        {
            throw new AgentTurnCanceledException(new AgentTurnResult { RequestsSpent = visionRequests }, ex, cancellationToken);
        }
        catch (Exception ex)
        {
            return ("Vision model failed: " + ex.Message, jpeg, false, null, visionRequests);
        }
    }

    private async Task<string> ExecuteReadToolAsync(
        string name,
        string argumentsJson,
        CancellationToken cancellationToken,
        Action<string>? checkState = null)
    {
        try
        {
            using var args = ParseArgs(argumentsJson);
            return name switch
            {
                "get_game_state" => InvokeCheckState(await _bridge.GetCompactStateJsonAsync(cancellationToken), checkState),
                "get_raw_game_state" => await _bridge.GetRawStateJsonAsync(cancellationToken),
                "get_available_actions" => await _bridge.GetAvailableActionsJsonAsync(cancellationToken),
                "wait_until_actionable" => await WaitUntilActionableJsonAsync(args, cancellationToken, checkState),
                "get_game_data_item" => await _bridge.GetGameDataItemJsonAsync(
                    ReadString(args, "collection") ?? string.Empty,
                    ReadString(args, "item_id") ?? string.Empty,
                    cancellationToken),
                "get_game_data_items" => await _bridge.GetGameDataItemsJsonAsync(
                    ReadString(args, "collection") ?? string.Empty,
                    GameDataFilter.ParseItemIds(ReadString(args, "item_ids")),
                    cancellationToken),
                "get_relevant_game_data" => await _bridge.GetRelevantGameDataJsonAsync(
                    ReadString(args, "collection") ?? string.Empty,
                    GameDataFilter.ParseItemIds(ReadString(args, "item_ids")),
                    cancellationToken),
                _ => JsonSerializer.Serialize(new { error = $"Unknown tool '{name}'" }, JsonOptions)
            };
        }
        catch (AutoPlayStoppedException)
        {
            throw;
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            throw;
        }
        catch (Exception ex)
        {
            return AgentErrorEnvelope.Serialize(ex, JsonOptions);
        }
    }

    private async Task<string> WaitUntilActionableJsonAsync(
        JsonDocument args,
        CancellationToken cancellationToken,
        Action<string>? checkState = null)
    {
        var timeout = TimeSpan.FromSeconds(ReadTimeoutSeconds(args));
        var actionable = await _bridge.WaitUntilActionableAsync(timeout, cancellationToken);
        var stateJson = await _bridge.GetCompactStateJsonAsync(cancellationToken);
        checkState?.Invoke(stateJson);
        // The wait schema is shared with the MCP surface, so `raw_state` is honored here too rather
        // than advertised and ignored. `checkState` keeps the compact view either way: it feeds the
        // runtime's own state, not this answer.
        if (ReadBool(args, "raw_state"))
        {
            stateJson = await _bridge.GetRawStateJsonAsync(cancellationToken);
        }
        var actionsJson = await _bridge.GetAvailableActionsJsonAsync(cancellationToken);
        return JsonSerializer.Serialize(new
        {
            actionable,
            timeout_seconds = timeout.TotalSeconds,
            state = JsonSerializer.Deserialize<JsonElement>(string.IsNullOrWhiteSpace(stateJson) ? "{}" : stateJson),
            actions = JsonSerializer.Deserialize<JsonElement>(string.IsNullOrWhiteSpace(actionsJson) ? "[]" : actionsJson)
        }, JsonOptions);
    }


}

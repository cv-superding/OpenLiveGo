using System.Text.Json;
using STS2AIAgent.Config;
using STS2AIAgent.Server;

namespace STS2AIAgent.Agent;

/// <summary>
/// The act half of the loop: one legal, index-checked, narrated action dispatched to the game.
/// </summary>
internal sealed partial class AgentLoop
{
    private async Task<(string? Action, string ResultJson, string? Fingerprint, bool Unsettled, string? Error)> ExecuteActAsync(
        string argumentsJson,
        CancellationToken cancellationToken,
        Action<string>? checkState = null,
        Action<string, string>? onAccepted = null)
    {
        string? acceptedAction = null;
        string? acceptedResponse = null;
        _actStateJson = null;
        try
        {
            using var args = ParseArgs(argumentsJson);
            var action = ReadString(args, "action")?.Trim().ToLowerInvariant();
            if (string.IsNullOrWhiteSpace(action))
            {
                return (null, """{"error":"action is required"}""", null, false, "action is required");
            }

            // One snapshot for the legality check and the index validator. They used to be three
            // reads, each rebuilding the whole state on the game thread, and the game can advance
            // between two of them -- which is how the validator could judge an index against a
            // payload the legality check never saw.
            var snapshotJson = await _bridge.GetActionSnapshotJsonAsync(cancellationToken);
            using var snapshot = ParseArgs(snapshotJson);
            var state = ReadSnapshotPart(snapshot, "state", JsonValueKind.Object);
            var descriptors = ReadSnapshotPart(snapshot, "available_actions", JsonValueKind.Array);
            var compactJson = state.GetRawText();
            checkState?.Invoke(compactJson);
            var actionsJson = descriptors.GetRawText();
            var legal = ReadActionNames(state);
            if (!legal.Contains(action, StringComparer.OrdinalIgnoreCase))
            {
                var json = JsonSerializer.Serialize(new
                {
                    error = "Action is not in available_actions.",
                    action,
                    available_actions = legal
                }, JsonOptions);
                return (null, json, null, false, "illegal action");
            }

            var cardIndex = ReadInt(args, "card_index");
            var targetIndex = ReadInt(args, "target_index");
            var optionIndex = ReadInt(args, "option_index");
            var x = ReadInt(args, "x");
            var y = ReadInt(args, "y");
            var tool = ReadString(args, "tool");
            // The tool schema is shared with the MCP surface, so this one is honored here too rather
            // than advertised and ignored.
            var rawState = ReadBool(args, "raw_state");
            var indexError = ActIndexValidator.Validate(
                action,
                cardIndex,
                targetIndex,
                optionIndex,
                actionsJson,
                compactJson);
            if (indexError != null)
            {
                // The rejection carries the offending field, what was submitted, and the indices the
                // payload actually offers; the envelope and the echo around it are unchanged.
                var json = JsonSerializer.Serialize(new
                {
                    error = AgentErrorEnvelope.ToPayload(indexError.ToApiException(action, legal)),
                    action,
                    card_index = cardIndex,
                    target_index = targetIndex,
                    option_index = optionIndex,
                    x,
                    y,
                    tool
                }, JsonOptions);
                return (null, json, null, false, indexError.Message);
            }

            _actStateJson = compactJson;
            // Default stays speak-before-act. Fluid play retains only a public projection and queues
            // it after acceptance; private provider reasoning and credentials never enter it.
            var narrationSettings = _settings();
            var fluidNarration = narrationSettings.FluidPlayEnabled;
            // Overlap is its own mode: start the line and act as soon as audio begins, rather than
            // speaking the whole line first or queueing it afterwards. It is additive -- when the
            // setting is off nothing below changes.
            var overlapNarration = narrationSettings.NarrationOverlapEnabled;
            _narration.ObserveScope(Text(state, "run_id"),
                overlapNarration ? "overlap" : fluidNarration ? "fluidafter" : "before");
            var publicReason = ReadString(args, "reason");
            if (publicReason != null)
            {
                foreach (var endpoint in narrationSettings.Endpoints)
                    if (!string.IsNullOrEmpty(endpoint.ApiKey)) publicReason = publicReason.Replace(endpoint.ApiKey, "***", StringComparison.Ordinal);
                publicReason = DiagnosticExport.Redact(publicReason);
                if (publicReason.Length > 600) publicReason = publicReason[..600];
            }
            var narration = new NarrationMessage(action, cardIndex, targetIndex, optionIndex, publicReason);
            if (overlapNarration)
            {
                await StartOverlapWithinBudgetAsync(narration, narrationSettings, cancellationToken);
            }
            else if (!fluidNarration)
            {
                await _narration.BeforeActAsync(narration, cancellationToken);
            }
            // A viewer-followable beat between choosing and playing. Skipped whenever the narrator is
            // speaking, because that already paces the turn; this is the no-narrator fallback.
            if (narrationSettings.ResolveSpectatorHighlightMs() is > 0 and var dwellMs
                && !_narration.IsSpeaking
                && action is "play_card" or "use_potion")
            {
                await Task.Delay(dwellMs, cancellationToken);
            }
            cancellationToken.ThrowIfCancellationRequested();
            var result = await _bridge.ActAsync(
                action,
                cardIndex,
                targetIndex,
                optionIndex,
                x,
                y,
                tool,
                cancellationToken,
                rawState);
            if (AgentErrorEnvelope.TryReadError(result, out var bridgeError))
            {
                return (null, result, null, false, bridgeError ?? "act failed");
            }

            acceptedAction = action;
            acceptedResponse = result;
            _lastActArguments = argumentsJson;
            onAccepted?.Invoke(action, result);
            // Remember acceptance before optional speech; no narrator failure can replay this move.
            if (fluidNarration) _narration.Enqueue(narration, cancellationToken);

            if (ActIndexValidator.IsUnsettled(result))
            {
                var settled = await _bridge.WaitUntilActionableAsync(TimeSpan.FromSeconds(20), cancellationToken);
                var latest = await _bridge.GetCompactStateJsonAsync(cancellationToken);
                checkState?.Invoke(latest);
                result = JsonSerializer.Serialize(new
                {
                    action,
                    status = settled ? "completed" : "pending",
                    stable = settled,
                    previous = JsonSerializer.Deserialize<JsonElement>(result),
                    state = JsonSerializer.Deserialize<JsonElement>(latest)
                }, JsonOptions);
                // A pending response tells the agent to stay inside this screen flow, not that the
                // act failed: the game accepted it. Return it without an error so the retry policy
                // does not spend the failure budget, and carry the unsettled flag so a long run of
                // them can still be stopped.
                return (action, result, NoProgressPolicy.Fingerprint(latest), !settled, null);
            }

            var settledState = await _bridge.GetCompactStateJsonAsync(cancellationToken);
            checkState?.Invoke(settledState);
            return (action, result, NoProgressPolicy.Fingerprint(settledState), false, null);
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
            if (acceptedAction != null)
            {
                var pending = JsonSerializer.Serialize(new
                {
                    action = acceptedAction, status = "pending", stable = false,
                    message = "Action accepted; follow-up state is unavailable. Refresh state before the next decision.",
                    accepted_response = acceptedResponse,
                    observation_error = DiagnosticExport.Redact(ex.Message)
                }, JsonOptions);
                return (acceptedAction, pending, null, true, null);
            }
            var failure = ex is JsonException
                ? new ApiException(400, "invalid_request", ex.Message) : ex;
            return (null, AgentErrorEnvelope.Serialize(failure, JsonOptions), null, false, failure.Message);
        }
    }


}

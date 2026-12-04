using System.Text.Json;
using STS2AIAgent.Localization;

namespace STS2AIAgent.Agent;

/// <summary>
/// Forced moves without a model request (W2): the executor half of <see cref="AutopilotPolicy"/>.
/// </summary>
/// <remarks>
/// The chosen action runs through <see cref="ExecuteActAsync"/> -- the same legality check, index
/// validation, Sandpit and non-combat checks, and dispatch-time validation inside the execution lease
/// that a model's act gets -- so the policy only decides *that* a step is forced, never bypasses a
/// rail. A forced move the game refuses is remembered by state fingerprint and that frame goes to the
/// model instead, so a misjudged frame cannot loop. The no-progress guard still sees every forced move
/// (same action on the same frame three times stops the session).
/// </remarks>
internal sealed partial class AgentLoop
{
    private string? _autopilotRefusedFingerprint;

    /// <summary>
    /// Reward rows already claimed on the reward screen currently showing, keyed by
    /// <see cref="AutopilotPolicy.RewardRowKey"/>.
    /// </summary>
    /// <remarks>
    /// This exists because the frame cannot answer "was this row already claimed". On this build a
    /// claimed card row keeps <c>claimable: true</c>, so an unguarded claim fires again on the next
    /// frame: measured on the 2026-12-03 run, <c>claim_reward</c> and <c>skip_reward_cards</c> alternated
    /// eighteen times across two state fingerprints, and the loop only ended when the session was
    /// stopped by hand. The set is cleared whenever the screen changes, so a new reward screen starts
    /// clean.
    /// </remarks>
    private readonly HashSet<string> _claimedRewardRows = new(StringComparer.Ordinal);
    private string? _claimedRewardScreen;

    /// <summary>
    /// Takes a forced move without a model request, or null when this frame needs a decision.
    /// </summary>
    /// <remarks>
    /// The largest avoidable cost in the loop. Measured on the 2026-12-03 run: 140 decisions spent 60
    /// model requests and 247k tokens, and the biggest single line was 12 requests on
    /// "collect the rewards and continue" -- a step with no judgement in it. Combat was already free
    /// (83 plays and 26 end-turns at zero requests); the money went to the non-combat screens. This
    /// runs BEFORE every model path, so a frame it can answer never reaches one.
    ///
    /// A queued player instruction outranks it: guidance must reach the next decision, not be
    /// satisfied by an automatic click.
    /// </remarks>
    private Task<AgentTurnResult?> TryForcedMoveAsync(
        string stateJson,
        CancellationToken cancellationToken,
        Action<string>? checkState,
        Action<string>? reportPhase) =>
        TryAutopilotAsync(stateJson, playerInstructionQueued: false, cancellationToken, checkState, reportPhase);

    private async Task<AgentTurnResult?> TryAutopilotAsync(
        string stateJson,
        bool playerInstructionQueued,
        CancellationToken token,
        Action<string>? checkState,
        Action<string>? reportPhase)
    {
        var fingerprint = NoProgressPolicy.Fingerprint(stateJson);
        if (fingerprint != null && fingerprint == _autopilotRefusedFingerprint)
        {
            return null;
        }

        // A different screen is a different reward list; keeping the old keys would suppress a claim
        // on the next screen whose row happens to share an index and a line.
        var screen = ScreenOf(stateJson);
        if (!string.Equals(screen, _claimedRewardScreen, StringComparison.Ordinal))
        {
            _claimedRewardRows.Clear();
            _claimedRewardScreen = screen;
        }

        var settings = _settings();
        var decision = AutopilotPolicy.Decide(
            stateJson, nonCombatOnlyEnabled: false, playerInstructionQueued, _claimedRewardRows,
            autoStartNextRun: settings.AutoStartNextRun,
            autoStartCharacterId: settings.AutoStartCharacterId);
        if (!decision.ShouldAct)
        {
            return null;
        }

        token.ThrowIfCancellationRequested();
        reportPhase?.Invoke(PlayPhases.ExecutingAction);
        var reason = ReasonFor(decision);
        var args = JsonSerializer.Serialize(new { action = decision.Action, option_index = decision.OptionIndex, reason });
        string? accepted = null;
        string? response = null;
        AgentTurnResult Receipt() => new()
        {
            Acted = accepted, ActResultJson = response, Reasoning = reason,
            ExecutedUnsettled = accepted != null, RequestsSpent = 0, DecisionSource = "autopilot"
        };

        (string? Action, string ResultJson, string? Fingerprint, bool Unsettled, string? Error) outcome;
        try
        {
            outcome = await ExecuteActAsync(args, token, checkState, (action, result) => { accepted = action; response = result; });
        }
        catch (OperationCanceledException ex) when (token.IsCancellationRequested)
        {
            throw new AgentTurnCanceledException(Receipt(), ex, token);
        }
        catch (AutoPlayStoppedException ex)
        {
            ex.Receipt = Receipt();
            throw;
        }

        if (outcome.Error != null && accepted == null)
        {
            // Not dispatched: let the model have this frame rather than retrying the same guess.
            _autopilotRefusedFingerprint = fingerprint;
            return null;
        }

        // A claim that was dispatched is remembered, so the same row is not claimed again on the frame
        // that still reports it as claimable.
        if (string.Equals(decision.Action, "claim_reward", StringComparison.Ordinal)
            && decision.OptionIndex is { } claimedRow)
        {
            _claimedRewardRows.Add(AutopilotPolicy.RewardRowKey(claimedRow, RewardRowLine(stateJson, claimedRow)));
        }

        _autopilotRefusedFingerprint = null;
        return new AgentTurnResult
        {
            Acted = outcome.Action ?? accepted, ActResultJson = outcome.ResultJson, Error = outcome.Error,
            Reasoning = reason, StateFingerprint = outcome.Fingerprint, ExecutedUnsettled = outcome.Unsettled,
            RequestsSpent = 0, DecisionSource = "autopilot"
        };
    }

    /// <summary>The one-line reason the decision log and the status show for a forced move.</summary>
    internal static string ReasonFor(AutopilotDecision decision) => decision.RuleId switch
    {
        "modal_ftue" => Loc.T("确认只有「确定」按钮的提示弹窗。"),
        "game_over_continue" => Loc.T("本局已结束，继续到结算。"),
        "combat_no_moves" => Loc.T("没有能打出的牌，也没有能用的药水，结束回合。"),
        "map_single_path" => Loc.T("地图上只有一条路可走。"),
        "reward_collect_all" => Loc.T("奖励里没有需要取舍的项目，全部领取并继续。"),
        "reward_claim_card_row" => Loc.T("先领取卡牌奖励，让可选牌出现。"),
        "reward_claim_safe" => decision.Detail == "potion"
            ? Loc.T("先领取空槽可装下的药水；其余奖励留给模型。")
            : Loc.T("先领取金币或遗物；选卡留给模型。"),
        "event_single_option" => Loc.T("事件只剩一个可选项。"),
        "capstone_single_option" => Loc.T("只有一个可选项。"),
        "rest_single_option" => Loc.T("休息点只有一个可用选项。"),
        "chest_single_relic" => Loc.T("宝箱里只有一件遗物。"),
        "chest_open" => Loc.T("打开宝箱。"),
        "patch_notes_close" => Loc.T("关闭更新日志。"),
        "timeline_confirm" => Loc.T("确认并关闭时间线。"),
        "timeline_close" => Loc.T("关闭时间线菜单。"),
        "combat_card_selection_single" => Loc.T("战斗中只剩一张可选牌，直接选择。"),
        _ => Loc.T("当前只有一个可执行的操作。")
    };

    /// <summary>The frame's screen name, or null when it states none.</summary>
    private static string? ScreenOf(string stateJson)
    {
        try
        {
            using var document = JsonDocument.Parse(stateJson);
            var root = document.RootElement;
            var state = root.TryGetProperty("state", out var nested) && nested.ValueKind == JsonValueKind.Object
                ? nested : root;
            return state.ValueKind == JsonValueKind.Object
                && state.TryGetProperty("screen", out var screen)
                && screen.ValueKind == JsonValueKind.String
                    ? screen.GetString()
                    : null;
        }
        catch (JsonException)
        {
            return null;
        }
    }

    /// <summary>
    /// The line of the reward row at <paramref name="index"/>, so the claimed-row key matches the one
    /// <see cref="AutopilotPolicy"/> builds when it checks. A row that is gone by the time this runs
    /// keys on an empty line, which can only fail to match -- it can never suppress a different row.
    /// </summary>
    private static string? RewardRowLine(string stateJson, int index)
    {
        try
        {
            using var document = JsonDocument.Parse(stateJson);
            var root = document.RootElement;
            var state = root.TryGetProperty("state", out var nested) && nested.ValueKind == JsonValueKind.Object
                ? nested : root;
            if (state.ValueKind != JsonValueKind.Object
                || !state.TryGetProperty("reward", out var reward)
                || reward.ValueKind != JsonValueKind.Object
                || !reward.TryGetProperty("rewards", out var rows)
                || rows.ValueKind != JsonValueKind.Array)
            {
                return null;
            }

            foreach (var row in rows.EnumerateArray())
            {
                if (row.ValueKind == JsonValueKind.Object
                    && row.TryGetProperty("i", out var i)
                    && i.ValueKind == JsonValueKind.Number
                    && i.ValueKind == JsonValueKind.Number
                    && i.TryGetInt32(out var rowIndex)
                    && rowIndex == index
                    && row.TryGetProperty("line", out var line)
                    && line.ValueKind == JsonValueKind.String)
                {
                    return line.GetString();
                }
            }

            return null;
        }
        catch (JsonException)
        {
            return null;
        }
    }

    /// <summary>Reports the frame to the caller's state watcher and returns it unchanged.</summary>
    private static string InvokeCheckState(string json, Action<string>? checkState)
    {
        checkState?.Invoke(json);
        return json;
    }
}

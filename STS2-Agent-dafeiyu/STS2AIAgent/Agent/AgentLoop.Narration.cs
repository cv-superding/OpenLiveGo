using System.Globalization;
using System.Text.Json;
using STS2AIAgent.Config;

namespace STS2AIAgent.Agent;

/// <summary>Builds narration only from the same captured, validated action snapshot used by ExecuteActAsync.</summary>
internal sealed partial class AgentLoop
{
    private readonly HashSet<string> _overlapAnnounced = new(StringComparer.Ordinal);
    private string? _overlapRunId;

    /// <summary>
    /// Which actions are worth a line at all in overlap mode. This is the cheap filter only: the
    /// snapshot-backed <see cref="CreateOverlapNarration"/> still decides turn plan / lethal / node.
    /// Ordinary cards must not create a per-card queue, so they never reach the transport here.
    /// </summary>
    private static bool ShouldNarrateOverlap(string action) =>
        action is "play_card" or "use_potion" or "choose_map_node";

    /// <summary>
    /// Overlap handshake for one validated act: build the projection from the same captured snapshot,
    /// then wait at most the configured budget for real audio onset. The action proceeds either way.
    /// </summary>
    /// <remarks>
    /// Fail-open is the whole contract: a narrator that is slow, down or ignoring cancellation costs
    /// this move the budget and nothing more. The line that never started is cancelled by the
    /// dispatcher, and no path here can replay the move -- the dispatcher holds text, not a delegate.
    /// </remarks>
    private async Task StartOverlapWithinBudgetAsync(
        NarrationMessage narration, AgentSettings settings, CancellationToken token)
    {
        // Cheap gate first: a normal card is not a beat, so it never even builds a projection.
        if (!ShouldNarrateOverlap(narration.Action)) return;
        // The captured snapshot from this act, not a fresh read: the hand may have moved since.
        if (_actStateJson == null) return;
        using var snapshot = JsonDocument.Parse(_actStateJson);
        var move = CreateOverlapNarration(snapshot.RootElement, narration.Action, narration.CardIndex,
            narration.TargetIndex, narration.OptionIndex, narration.Reason, settings.ResolveNarrationStartBudgetMs());
        if (move == null) return;
        await _narration.StartOverlapAsync(move, token).ConfigureAwait(false);
    }

    // Snapshot lookups used by the act path's public projection. Both read the captured JSON only.
    private static JsonElement FindHandCard(JsonElement state, int cardIndex) =>
        FindIndexed(state, "combat", "hand", cardIndex);

    private static JsonElement FindEnemy(JsonElement state, int enemyIndex) =>
        FindIndexed(state, "combat", "enemies", enemyIndex);

    /// <summary>
    /// Returns a detached public projection for high-value actions, or null before doing any transport work.
    /// Card/target names and stable identities are resolved from the validated snapshot only.
    /// </summary>
    private NarrationMessage? CreateOverlapNarration(
        JsonElement state, string action, int? cardIndex, int? targetIndex, int? optionIndex,
        string? publicReason, int startBudgetMs)
    {
        var screen = ReadText(state, "screen");
        if (screen == null) return null;
        var runId = ReadText(state, "run_id");
        // A new run must be able to announce the same opening move again; a turn key is only
        // meaningful inside the run that produced it.
        if (!string.Equals(_overlapRunId, runId, StringComparison.Ordinal))
        {
            _overlapAnnounced.Clear();
            _overlapRunId = runId;
        }
        var turn = ReadInt(state, "turn");
        var isCombat = string.Equals(screen, "COMBAT", StringComparison.OrdinalIgnoreCase);
        var lethal = IsLethalAction(state, action, cardIndex, targetIndex);
        var key = string.Empty;
        if (isCombat && lethal)
        {
            key = string.Join('|', "lethal", runId ?? string.Empty, turn?.ToString(CultureInfo.InvariantCulture) ?? "?",
                action, cardIndex?.ToString(CultureInfo.InvariantCulture) ?? "-", targetIndex?.ToString(CultureInfo.InvariantCulture) ?? "-");
        }
        else if (isCombat && turn == 1 && action.Equals("play_card", StringComparison.OrdinalIgnoreCase))
        {
            key = string.Join('|', "first-turn", runId ?? string.Empty, ReadText(state, "act_id") ?? ReadText(state, "floor") ?? "?", screen, turn.Value);
        }
        else if (action.Equals("choose_map_node", StringComparison.OrdinalIgnoreCase))
        {
            key = string.Join('|', "node", runId ?? string.Empty, ReadText(state, "act_id") ?? ReadText(state, "floor") ?? "?", cardIndex ?? -1, optionIndex ?? -1);
        }
        else
        {
            return null;
        }

        if (_overlapAnnounced.Contains(key)) return null;

        var card = FindIndexed(state, "combat", "hand", cardIndex);
        var target = FindIndexed(state, "combat", "enemies", targetIndex);
        // The compact card view does not guarantee a separate name property. `line` is the
        // validated snapshot's display name fallback, not a second live game read.
        var cardId = ReadText(card, "card_id");
        var cardName = ReadText(card, "name") ?? ReadText(card, "line");
        var targetId = ReadText(target, "enemy_id");
        var targetName = ReadText(target, "name");
        var now = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
        var budget = Math.Clamp(startBudgetMs, 1, 2000);
        _overlapAnnounced.Add(key);
        return new NarrationMessage(action, cardIndex, targetIndex, optionIndex, publicReason)
        {
            Mode = "overlap",
            ActionId = Guid.NewGuid().ToString("N"),
            RunId = runId,
            StateFingerprint = NoProgressPolicy.Fingerprint(state.GetRawText()),
            CardId = cardId,
            CardName = cardName,
            TargetId = targetId,
            TargetName = targetName,
            Screen = screen,
            Turn = turn,
            StartBudgetMs = budget,
            ExpiresAtUtcMs = now + budget
        };
    }

    private static bool IsLethalAction(JsonElement state, string action, int? cardIndex, int? targetIndex)
    {
        if (ReadBool(state, "end_turn_will_kill_player")
            && (action.Equals("end_turn", StringComparison.OrdinalIgnoreCase)
                || action.Equals("use_potion", StringComparison.OrdinalIgnoreCase)
                || action.Equals("play_card", StringComparison.OrdinalIgnoreCase))) return true;
        if (!action.Equals("play_card", StringComparison.OrdinalIgnoreCase) || cardIndex is not { } cardId
            || targetIndex is not { } enemyId) return false;
        var card = FindIndexed(state, "combat", "hand", cardId);
        if (card.ValueKind != JsonValueKind.Object || !card.TryGetProperty("damage_preview", out var previews)
            || previews.ValueKind != JsonValueKind.Array) return false;
        var enemy = FindIndexed(state, "combat", "enemies", enemyId);
        if (enemy.ValueKind != JsonValueKind.Object || !TryReadHp(enemy, out var hp, out var block)) return false;
        foreach (var preview in previews.EnumerateArray())
        {
            if (ReadInt(preview, "enemy_index") != enemyId || !preview.TryGetProperty("total_damage", out var damage)
                || damage.ValueKind != JsonValueKind.Number || !damage.TryGetInt32(out var total)) continue;
            var ignoresBlock = ReadBool(preview, "ignores_block");
            return total >= hp + (ignoresBlock ? 0 : block);
        }
        return false;
    }

    private static bool TryReadHp(JsonElement enemy, out int hp, out int block)
    {
        hp = 0;
        block = 0;
        if (enemy.TryGetProperty("hp", out var hpValue) && hpValue.ValueKind == JsonValueKind.String)
        {
            var parts = hpValue.GetString()?.Split('/', 2);
            if (parts is { Length: > 0 } && int.TryParse(parts[0], NumberStyles.Integer, CultureInfo.InvariantCulture, out hp))
            {
                block = ReadInt(enemy, "block") ?? 0;
                return true;
            }
        }
        return false;
    }

    private static JsonElement FindIndexed(JsonElement root, string parent, string list, int? index)
    {
        if (index is not { } wanted || !root.TryGetProperty(parent, out var p) || p.ValueKind != JsonValueKind.Object
            || !p.TryGetProperty(list, out var items) || items.ValueKind != JsonValueKind.Array) return default;
        foreach (var item in items.EnumerateArray())
            if (ReadInt(item, "i") == wanted) return item;
        return default;
    }

    private static string? ReadText(JsonElement value, string name) =>
        value.ValueKind == JsonValueKind.Object && value.TryGetProperty(name, out var item) && item.ValueKind == JsonValueKind.String
            ? item.GetString() : null;

    /// <summary>
    /// A number from a captured snapshot, or null.
    /// </summary>
    /// <remarks>
    /// The ValueKind check is load-bearing, not belt-and-braces: `TryGetInt32` on a JSON `null`
    /// throws "The requested operation requires an element of type 'Number', but the target element
    /// has type 'Null'" instead of returning false, and a map frame carries `"turn": null`. That
    /// exception escaped the act path, was recorded as a rejected action, and the autopilot then
    /// remembered the frame's fingerprint and skipped the policy for it -- so auto-play stopped on a
    /// map with one reachable node and nothing wrong with it. Measured on the 2026-12-04 run:
    /// `choose_map_node index=0` was built correctly and then thrown away inside this projection.
    /// </remarks>
    private static int? ReadInt(JsonElement value, string name) =>
        value.ValueKind == JsonValueKind.Object && value.TryGetProperty(name, out var item)
            && item.ValueKind == JsonValueKind.Number && item.TryGetInt32(out var result)
            ? result : null;

    private static bool ReadBool(JsonElement value, string name) =>
        value.ValueKind == JsonValueKind.Object && value.TryGetProperty(name, out var item) && item.ValueKind == JsonValueKind.True;
}

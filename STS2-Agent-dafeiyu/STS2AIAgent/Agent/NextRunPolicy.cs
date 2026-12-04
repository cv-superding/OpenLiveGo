using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>
/// What to do on the screens between one run ending and the next one starting.
/// </summary>
/// <remarks>
/// A finished run does not return to the main menu. It opens the timeline, and the timeline holds an
/// unlock flow that has to be walked before the game lets go: measured on 2026-12-03 by driving the
/// frame directly,
/// <code>
/// TIMELINE (slots[0].state="obtained")
///   → choose_timeline_epoch 0   → inspect_open, can_confirm_overlay, state="complete"
///   → confirm_timeline_overlay  → UNLOCK (confirm_unlock)
///   → confirm_unlock            → TIMELINE again
/// </code>
/// and nothing in this build ever took the first step, so the unlock could never appear. The session
/// stopped instead (<see cref="CurrentRunBoundary"/> saw <c>phase="menu"</c>), which is why a finished
/// run left the game parked on that screen with no controller.
///
/// This class answers only the frames that have no judgement in them -- open a slot, confirm a
/// summary, dismiss an unlock -- plus the deliberate opt-in of starting the next run. It never picks a
/// card, a node or a target.
///
/// Kept free of Godot and game types so the offline suite drives it on captured frames.
/// </remarks>
internal static class NextRunPolicy
{
    /// <summary>The decision this policy makes, or <see cref="None"/> when the frame is not its business.</summary>
    internal readonly record struct Decision(string? Action, int? OptionIndex, string Reason, string RuleId)
    {
        public static readonly Decision None = new(null, null, "", "");
        public bool ShouldAct => Action != null;
    }

    /// <summary>Action names the timeline walk uses. Named once so a rename cannot drift.</summary>
    public const string ChooseEpoch = "choose_timeline_epoch";
    public const string ConfirmOverlay = "confirm_timeline_overlay";
    public const string ConfirmUnlock = "confirm_unlock";
    public const string CloseSubmenu = "close_main_menu_submenu";
    public const string OpenCharacterSelect = "open_character_select";
    public const string SelectCharacter = "select_character";
    public const string Embark = "embark";
    public const string ContinueRun = "continue_run";

    /// <summary>
    /// The timeline and unlock walk. Returns null when the frame is not one of those screens, so the
    /// caller can fall through to the rest of the menu rules.
    /// </summary>
    /// <remarks>
    /// Order matters and is the order the game itself imposes: a summary overlay is modal over the
    /// timeline, an unlock screen is modal over both. Confirming in the wrong order re-opens what was
    /// just closed.
    /// </remarks>
    public static Decision? Timeline(string? compactStateJson)
    {
        if (!TryRead(compactStateJson, out var root))
        {
            return null;
        }

        var screen = ReadString(root, "screen");
        var actions = ReadStrings(root, "available_actions");

        if (screen == "UNLOCK")
        {
            return Has(actions, ConfirmUnlock)
                ? new Decision(ConfirmUnlock, null, "解锁界面：确认后返回时间线。", "unlock_confirm")
                : null;
        }

        if (screen != "TIMELINE")
        {
            return null;
        }

        var timeline = Object(root, "timeline");
        // The game only offers this action when there is a summary to confirm, so its presence is the
        // signal; the payload check below is a second opinion for frames that do state it. An open
        // inspect/overlay sits above the slots, so it has to be confirmed before a slot can be
        // clicked, and confirming it is what reveals the unlock screen.
        if (Has(actions, ConfirmOverlay)
            && (timeline is not { } payload
                || ReadBool(payload, "can_confirm_overlay") == true
                || ReadBool(payload, "inspect_open") == true))
        {
            return new Decision(ConfirmOverlay, null, "时间线覆盖层：确认继续。", "timeline_confirm");
        }

        // A slot the game marks actionable and this build has not finished is the next node to open.
        // "complete" is already done and must not be clicked again, or the walk loops on itself.
        if (timeline is { } slotsPayload && Has(actions, ChooseEpoch)
            && FirstPendingSlot(slotsPayload) is { } slotIndex)
        {
            return new Decision(ChooseEpoch, slotIndex,
                $"时间线节点 {slotIndex}：打开并确认，让解锁队列继续。", "timeline_epoch");
        }

        // Everything is finished. Leave the timeline so the main menu (and a new run) is reachable.
        return Has(actions, CloseSubmenu)
            ? new Decision(CloseSubmenu, null, "时间线已无待解锁节点，返回主菜单。", "timeline_close")
            : null;
    }

    /// <summary>
    /// The next run, when the player opted in. Null when the frame is not a start-a-run screen or the
    /// opt-in is off, so a player who wants to pick their own character keeps that control.
    /// </summary>
    public static Decision? NextRun(string? compactStateJson, bool autoStartEnabled, string? preferredCharacterId)
    {
        if (!autoStartEnabled || !TryRead(compactStateJson, out var root))
        {
            return null;
        }

        var screen = ReadString(root, "screen");
        var actions = ReadStrings(root, "available_actions");

        switch (screen)
        {
            case "MAIN_MENU":
            {
                // A save that is still open is the same run, not a new one: continuing it is cheaper
                // and keeps the player's progress. Only start fresh when there is nothing to continue.
                if (Has(actions, ContinueRun))
                {
                    return new Decision(ContinueRun, null, "主菜单有未完成的存档，先继续。", "next_run_continue");
                }

                return Has(actions, OpenCharacterSelect)
                    ? new Decision(OpenCharacterSelect, null, "主菜单：进入角色选择开新局。", "next_run_open_select")
                    : null;
            }

            case "CHARACTER_SELECT":
            {
                if (!Has(actions, Embark) && !Has(actions, SelectCharacter))
                {
                    return null;
                }

                // Pick the requested character only when it is offered and unlocked; a locked or
                // absent id falls through to whatever the game already preselected rather than
                // failing the whole start.
                if (preferredCharacterId is { Length: > 0 } wanted
                    && Has(actions, SelectCharacter)
                    && CharacterIndex(root, wanted) is { } index)
                {
                    var selected = ReadString(Object(root, "character_select") ?? root, "selected_character_id");
                    if (!string.Equals(selected, wanted, StringComparison.OrdinalIgnoreCase))
                    {
                        return new Decision(SelectCharacter, index,
                            $"角色选择：切换到 {wanted}。", "next_run_select_character");
                    }
                }

                return Has(actions, Embark)
                    ? new Decision(Embark, null, "角色选择：开始新一局。", "next_run_embark")
                    : null;
            }

            default:
                return null;
        }
    }

    /// <summary>
    /// The first slot the game will let us open, in slot order. <c>complete</c> is skipped: it is the
    /// state a slot reaches after its unlock has been granted, and clicking it again is what made the
    /// walk return to the same screen forever.
    /// </summary>
    private static int? FirstPendingSlot(JsonElement timeline)
    {
        if (!timeline.TryGetProperty("slots", out var slots) || slots.ValueKind != JsonValueKind.Array)
        {
            return null;
        }

        foreach (var slot in slots.EnumerateArray())
        {
            if (slot.ValueKind != JsonValueKind.Object) continue;
            if (ReadBool(slot, "is_actionable") != true) continue;
            var state = ReadString(slot, "state");
            if (string.Equals(state, "complete", StringComparison.OrdinalIgnoreCase)) continue;
            if (ReadInt(slot, "index") is { } index) return index;
        }

        return null;
    }

    /// <summary>The index of a selectable, unlocked character, or null.</summary>
    private static int? CharacterIndex(JsonElement root, string characterId)
    {
        var payload = Object(root, "character_select");
        if (payload is not { } select) return null;
        if (!select.TryGetProperty("characters", out var characters)
            || characters.ValueKind != JsonValueKind.Array)
        {
            return null;
        }

        foreach (var character in characters.EnumerateArray())
        {
            if (character.ValueKind != JsonValueKind.Object) continue;
            if (ReadBool(character, "is_locked") == true) continue;
            if (!string.Equals(ReadString(character, "character_id"), characterId, StringComparison.OrdinalIgnoreCase))
            {
                continue;
            }

            if (ReadInt(character, "index") is { } index) return index;
        }

        return null;
    }

    private static bool TryRead(string? json, out JsonElement root)
    {
        root = default;
        if (string.IsNullOrWhiteSpace(json)) return false;
        try
        {
            using var document = JsonDocument.Parse(json);
            root = document.RootElement.Clone();
            if (root.ValueKind != JsonValueKind.Object) return false;
            // The same nested shape the rest of the loop accepts: the compact state may arrive bare or
            // wrapped in {"state": ...}.
            if (root.TryGetProperty("state", out var nested) && nested.ValueKind == JsonValueKind.Object)
            {
                root = nested.Clone();
            }

            return true;
        }
        catch (JsonException)
        {
            return false;
        }
    }

    private static bool Has(IReadOnlyList<string> actions, string action) =>
        actions.Any(item => string.Equals(item, action, StringComparison.OrdinalIgnoreCase));

    private static JsonElement? Object(JsonElement owner, string name) =>
        owner.ValueKind == JsonValueKind.Object && owner.TryGetProperty(name, out var value)
            && value.ValueKind == JsonValueKind.Object ? value : null;

    private static string? ReadString(JsonElement owner, string name) =>
        owner.ValueKind == JsonValueKind.Object && owner.TryGetProperty(name, out var value)
            && value.ValueKind == JsonValueKind.String ? value.GetString() : null;

    private static bool? ReadBool(JsonElement owner, string name) =>
        owner.ValueKind == JsonValueKind.Object && owner.TryGetProperty(name, out var value)
            ? value.ValueKind switch
            {
                JsonValueKind.True => true,
                JsonValueKind.False => false,
                _ => null
            }
            : null;

    private static int? ReadInt(JsonElement owner, string name) =>
        owner.ValueKind == JsonValueKind.Object && owner.TryGetProperty(name, out var value)
            && value.ValueKind == JsonValueKind.Number && value.TryGetInt32(out var number) ? number : null;

    private static List<string> ReadStrings(JsonElement owner, string name)
    {
        var list = new List<string>();
        if (owner.ValueKind == JsonValueKind.Object && owner.TryGetProperty(name, out var value)
            && value.ValueKind == JsonValueKind.Array)
        {
            foreach (var item in value.EnumerateArray())
            {
                if (item.ValueKind == JsonValueKind.String && item.GetString() is { } text) list.Add(text);
            }
        }

        return list;
    }
}

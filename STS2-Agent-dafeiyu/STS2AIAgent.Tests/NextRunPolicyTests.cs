using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// The screens between one run ending and the next one starting.
/// </summary>
/// <remarks>
/// The failure these guard against was measured, not imagined: after a death the game opens the
/// timeline, and the build stopped the session there with <c>run_end</c> while nothing answered the
/// unlock chain. Driving the frame by hand gave the exact order the game imposes:
/// <code>
/// TIMELINE (slots[0].state="obtained")
///   → choose_timeline_epoch 0   → inspect_open, can_confirm_overlay, state="complete"
///   → confirm_timeline_overlay  → UNLOCK (confirm_unlock)
///   → confirm_unlock            → TIMELINE again
/// </code>
/// so a walk that confirms only the overlay, or that re-clicks a finished slot, never reaches the
/// character select and the run never restarts.
/// </remarks>
internal static class NextRunPolicyTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("NextRun.OpensPendingEpochBeforeAnythingElse", () => Task.Run(OpensPendingEpochBeforeAnythingElse));
        yield return ("NextRun.ConfirmsOverlayBeforeReopeningSlots", () => Task.Run(ConfirmsOverlayBeforeReopeningSlots));
        yield return ("NextRun.SkipsCompletedEpoch", () => Task.Run(SkipsCompletedEpoch));
        yield return ("NextRun.DismissesUnlockScreen", () => Task.Run(DismissesUnlockScreen));
        yield return ("NextRun.LeavesTimelineWhenNothingPending", () => Task.Run(LeavesTimelineWhenNothingPending));
        yield return ("NextRun.StartsNothingUnlessOptedIn", () => Task.Run(StartsNothingUnlessOptedIn));
        yield return ("NextRun.ContinuesAnOpenSaveFirst", () => Task.Run(ContinuesAnOpenSaveFirst));
        yield return ("NextRun.SelectsRequestedCharacterThenEmbarks", () => Task.Run(SelectsRequestedCharacterThenEmbarks));
        yield return ("NextRun.UnknownOrLockedCharacterFallsBackToPreselected", () => Task.Run(UnknownOrLockedCharacterFallsBackToPreselected));
        yield return ("NextRun.LeavesTheRunBoundaryQuietWhenEnabled", () => Task.Run(LeavesTheRunBoundaryQuietWhenEnabled));
        yield return ("NextRun.BoundaryStillStopsWhenDisabled", () => Task.Run(BoundaryStillStopsWhenDisabled));
    }

    private const string TimelinePending = """
    {"screen":"TIMELINE","in_combat":false,"session":{"phase":"menu"},
     "available_actions":["close_main_menu_submenu","choose_timeline_epoch"],
     "timeline":{"inspect_open":false,"can_choose_epoch":true,"can_confirm_overlay":false,
       "slots":[{"index":0,"epoch_id":"NEOW_EPOCH","state":"obtained","is_actionable":true}]}}
    """;

    private const string TimelineInspecting = """
    {"screen":"TIMELINE","in_combat":false,"session":{"phase":"menu"},
     "available_actions":["close_main_menu_submenu","choose_timeline_epoch","confirm_timeline_overlay"],
     "timeline":{"inspect_open":true,"can_choose_epoch":true,"can_confirm_overlay":true,
       "slots":[{"index":0,"epoch_id":"NEOW_EPOCH","state":"complete","is_actionable":true}]}}
    """;

    private const string TimelineDone = """
    {"screen":"TIMELINE","in_combat":false,"session":{"phase":"menu"},
     "available_actions":["close_main_menu_submenu","choose_timeline_epoch"],
     "timeline":{"inspect_open":false,"can_choose_epoch":true,"can_confirm_overlay":false,
       "slots":[{"index":0,"epoch_id":"NEOW_EPOCH","state":"complete","is_actionable":true}]}}
    """;

    private const string UnlockFrame = """
    {"screen":"UNLOCK","in_combat":false,"session":{"phase":"menu"},
     "available_actions":["confirm_unlock"],"unlock":{"can_confirm":true,"items":["卡牌"]}}
    """;

    private const string MainMenuFresh = """
    {"screen":"MAIN_MENU","in_combat":false,"session":{"phase":"menu"},
     "available_actions":["switch_profile","open_character_select","open_timeline","invite_ai_teammate"]}
    """;

    private const string MainMenuWithSave = """
    {"screen":"MAIN_MENU","in_combat":false,"session":{"phase":"menu"},
     "available_actions":["switch_profile","continue_run","abandon_run","invite_ai_teammate"]}
    """;

    private const string CharacterSelect = """
    {"screen":"CHARACTER_SELECT","in_combat":false,"session":{"phase":"character_select"},
     "available_actions":["close_main_menu_submenu","select_character","embark"],
     "character_select":{"selected_character_id":"IRONCLAD","can_embark":true,
       "characters":[{"index":0,"character_id":"IRONCLAD","is_locked":false},
                     {"index":1,"character_id":"SILENT","is_locked":false},
                     {"index":2,"character_id":"DEFECT","is_locked":true}]}}
    """;

    private static void OpensPendingEpochBeforeAnythingElse()
    {
        var step = NextRunPolicy.Timeline(TimelinePending);
        Assert.True(step is { ShouldAct: true }, "a pending epoch must be opened");
        Assert.Equal("choose_timeline_epoch", step!.Value.Action);
        Assert.Equal(0, step.Value.OptionIndex);
    }

    private static void ConfirmsOverlayBeforeReopeningSlots()
    {
        // The overlay is modal over the slots: clicking a slot here does nothing and the walk stalls.
        var step = NextRunPolicy.Timeline(TimelineInspecting);
        Assert.True(step is { ShouldAct: true }, "the inspect overlay must be confirmed");
        Assert.Equal("confirm_timeline_overlay", step!.Value.Action);
    }

    private static void SkipsCompletedEpoch()
    {
        // Clicking a finished slot re-opens the summary and loops; with nothing pending the timeline
        // has to be left instead.
        var step = NextRunPolicy.Timeline(TimelineDone);
        Assert.True(step is { ShouldAct: true }, "a finished timeline still has to be left");
        Assert.Equal("close_main_menu_submenu", step!.Value.Action);
    }

    private static void DismissesUnlockScreen()
    {
        var step = NextRunPolicy.Timeline(UnlockFrame);
        Assert.True(step is { ShouldAct: true }, "the unlock screen must be confirmed");
        Assert.Equal("confirm_unlock", step!.Value.Action);
    }

    private static void LeavesTimelineWhenNothingPending()
    {
        // A timeline with no actionable slot at all must still be dismissed rather than sat on.
        const string noSlots = """
        {"screen":"TIMELINE","available_actions":["close_main_menu_submenu"],
         "timeline":{"inspect_open":false,"can_confirm_overlay":false,"slots":[]}}
        """;
        var step = NextRunPolicy.Timeline(noSlots);
        Assert.Equal("close_main_menu_submenu", step?.Action);
    }

    private static void StartsNothingUnlessOptedIn()
    {
        Assert.True(NextRunPolicy.NextRun(MainMenuFresh, autoStartEnabled: false, null) == null,
            "starting a run must be opt-in");
        Assert.True(NextRunPolicy.NextRun(CharacterSelect, autoStartEnabled: false, "SILENT") == null,
            "selecting a character must be opt-in");
    }

    private static void ContinuesAnOpenSaveFirst()
    {
        var step = NextRunPolicy.NextRun(MainMenuWithSave, autoStartEnabled: true, null);
        Assert.Equal("continue_run", step?.Action);
    }

    private static void SelectsRequestedCharacterThenEmbarks()
    {
        var step = NextRunPolicy.NextRun(CharacterSelect, autoStartEnabled: true, "SILENT");
        Assert.Equal("select_character", step?.Action);
        Assert.Equal(1, step?.OptionIndex);

        // Once the selection matches, the next step is the embark.
        const string silentSelected = """
        {"screen":"CHARACTER_SELECT","available_actions":["close_main_menu_submenu","select_character","embark"],
         "character_select":{"selected_character_id":"SILENT","can_embark":true,
           "characters":[{"index":0,"character_id":"IRONCLAD","is_locked":false},
                         {"index":1,"character_id":"SILENT","is_locked":false}]}}
        """;
        Assert.Equal("embark", NextRunPolicy.NextRun(silentSelected, true, "SILENT")?.Action);
    }

    private static void UnknownOrLockedCharacterFallsBackToPreselected()
    {
        // A locked character must not be selected: the action would be refused and the run would never
        // start. Falling through to the game's own preselection keeps the start working.
        Assert.Equal("embark", NextRunPolicy.NextRun(CharacterSelect, true, "DEFECT")?.Action,
            "a locked character must fall back to whatever the game preselected");
        Assert.Equal("embark", NextRunPolicy.NextRun(CharacterSelect, true, "NOT_A_CHARACTER")?.Action,
            "an unknown character id must fall back rather than fail the start");
        Assert.Equal("embark", NextRunPolicy.NextRun(CharacterSelect, true, null)?.Action,
            "no preference means keep the preselection");
    }

    private static void LeavesTheRunBoundaryQuietWhenEnabled()
    {
        var boundary = new CurrentRunBoundary { AllowNextRun = true };
        boundary.Check("COMBAT", "run", "RUN1");
        // The timeline reports phase "menu"; with the opt-in on this must not stop the session.
        boundary.Check("TIMELINE", "menu", "run_unknown");
        boundary.Check("UNLOCK", "menu", "run_unknown");
        boundary.Check("MAIN_MENU", "menu", "run_unknown");
        Assert.Equal("RUN1", boundary.RunId);
    }

    private static void BoundaryStillStopsWhenDisabled()
    {
        var boundary = new CurrentRunBoundary();
        boundary.Check("COMBAT", "run", "RUN1");
        var stopped = false;
        try
        {
            boundary.Check("TIMELINE", "menu", "run_unknown");
        }
        catch (AutoPlayStoppedException ex)
        {
            stopped = true;
            Assert.Equal("run_end", ex.Kind);
        }

        Assert.True(stopped, "with the opt-in off, leaving the run must still stop the session");
    }
}

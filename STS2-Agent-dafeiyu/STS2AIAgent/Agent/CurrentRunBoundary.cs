using System.Text.Json;
using STS2AIAgent.Localization;

namespace STS2AIAgent.Agent;

// Scoped to one automatic session. Lobby setup is allowed until the first run is observed.
internal sealed class CurrentRunBoundary
{
    // The stop-kind classifier matches these exact messages, so the wording lives here once.
    public const string LeftRunMessage = "当前局已离开，自动游玩已停止。开始另一局需要手动继续。";
    public const string RunIdentityChangedMessage = "检测到对局标识变化，已停止自动游玩。请确认当前局后再继续。";

    private bool _enteredRun;
    private string? _seed;

    /// <summary>
    /// When true, leaving the run for the menu or the timeline does not stop the session: the
    /// screens between two runs are walked by <see cref="NextRunPolicy"/> instead.
    /// </summary>
    /// <remarks>
    /// Off by default, so a session that ends still stops visibly rather than wandering through
    /// menus on its own. On, the session survives the timeline unlock walk and the next embark.
    /// </remarks>
    public bool AllowNextRun { get; set; }

    /// <summary>
    /// The run identity observed so far, or null before one is known. Used to attribute a decision to
    /// the run it was made in, so a session spanning two runs can report them separately.
    /// </summary>
    public string? RunId => _seed;

    public void Check(string stateJson)
    {
        using var document = JsonDocument.Parse(stateJson);
        var state = document.RootElement;
        var screen = ReadString(state, "screen");
        var phase = state.ValueKind == JsonValueKind.Object && state.TryGetProperty("session", out var session)
            ? ReadString(session, "phase")
            : null;
        var seed = ReadString(state, "run_id");
        Check(screen, phase, seed);
    }

    public void Check(string? screen, string? phase, string? seed)
    {
        // The end of a run is not always the end of the session. After a death the game opens the
        // timeline, whose session phase is "menu" -- the same value the main menu reports -- so
        // treating "menu" as "the player left" stopped auto-play on the very frame the unlock queue
        // needed answering. Measured on 2026-12-03: the run ended and the session parked on TIMELINE
        // with run_end, and the only way to the next run was the player's mouse.
        //
        // AllowNextRun decides which behaviour the session wants. Off (the default) keeps the old
        // rule: leaving the run stops with a visible reason. On, the boundary stays quiet and
        // NextRunPolicy walks the unlock screens and the next embark.
        //
        // A changed run identity still stops in both modes: that is the case where continuing would
        // play a run the player did not start.
        if (_enteredRun && !AllowNextRun && (
            screen is "MAIN_MENU" or "CHARACTER_SELECT" or "MULTIPLAYER_LOBBY" or "MULTIPLAYER_LOAD" ||
            phase is "character_select" or "multiplayer_lobby" or "menu"))
        {
            throw new AutoPlayStoppedException(Loc.T(LeftRunMessage), StopKindPolicy.RunEnd);
        }

        // Unlock screens may outlive RunState; let the native unlock queue finish.
        if (phase == "run")
        {
            if (_seed != null && seed != null && seed != "run_unknown" && seed != _seed)
                throw new AutoPlayStoppedException(Loc.T(RunIdentityChangedMessage), StopKindPolicy.RunEnd);
            _enteredRun = true;
            if (seed != "run_unknown") _seed ??= seed;
        }
        else if (screen is "GAME_OVER" or "UNLOCK" or "TIMELINE" or "MAP" or "COMBAT" or "REWARD" or "EVENT" or "REST" or "SHOP" or "CHEST")
        {
            _enteredRun = true;
        }
    }

    private static string? ReadString(JsonElement value, string name) =>
        value.ValueKind == JsonValueKind.Object && value.TryGetProperty(name, out var field) && field.ValueKind == JsonValueKind.String
            ? field.GetString() : null;
}

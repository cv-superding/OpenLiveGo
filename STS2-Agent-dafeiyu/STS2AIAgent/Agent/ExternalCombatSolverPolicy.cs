using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>
/// Hands combat to an installed CombatSolver instead of racing it for the same hand.
/// </summary>
/// <remarks>
/// CombatSolver (Torch1230, MIT) simulates draw order, enemy intents, potions, relics and cross-turn
/// state, and ranks routes by survival and whole-fight HP loss. Measured on the 2026-12-03 live run:
/// with this build paused, CombatSolver cleared floor 1 at 80/80 HP; with this build playing the same
/// character, the run reached floor 8 at 0/80. Two controllers issuing <c>play_card</c> on one frame
/// is not a merge of the two policies -- the slower one plays cards the faster one already budgeted,
/// so the solver's route stops matching the board and its own replan is based on a state that no
/// longer exists.
///
/// The boundary is deliberate and narrow:
/// <list type="bullet">
/// <item>Only while a combat frame is on screen. Maps, rewards, shops, campfires and events stay with
/// this build, which is what it is actually better at than the solver.</item>
/// <item>Only when the solver is installed <em>and</em> armed to auto-play. A solver the player
/// installed but left on manual is a suggestion box; yielding to it would leave the run with no
/// controller at all.</item>
/// </list>
/// Nothing here reads the game or Godot: it resolves the mods directory from this assembly's own
/// location and reads one JSON file, so the offline suite can pin both directions of the decision.
/// </remarks>
internal static class ExternalCombatSolverPolicy
{
    /// <summary>Directory name and manifest of the solver, as its release zip lays them out.</summary>
    public const string SolverFolderName = "CombatSolver";
    public const string SolverAssemblyName = "CombatSolver.dll";

    /// <summary>The solver's own settings file, written next to the game's other user data.</summary>
    public const string SolverSettingsFileName = "combat_solver_settings.json";

    /// <summary>
    /// The mods directory this build is installed into, or null when the assembly location cannot be
    /// resolved. This mod's dll sits directly in <c>mods/</c>, so its parent directory is the answer.
    /// </summary>
    public static string? ResolveModsRoot()
    {
        try
        {
            var location = typeof(ExternalCombatSolverPolicy).Assembly.Location;
            return string.IsNullOrWhiteSpace(location) ? null : System.IO.Path.GetDirectoryName(location);
        }
        catch (Exception ex) when (ex is NotSupportedException or ArgumentException or System.IO.IOException)
        {
            return null;
        }
    }

    /// <summary>The solver's user-data settings file next to the game's roaming profile.</summary>
    public static string? ResolveSettingsPath()
    {
        var root = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
        if (string.IsNullOrWhiteSpace(root))
        {
            return null;
        }

        return System.IO.Path.Combine(root, "SlayTheSpire2", SolverSettingsFileName);
    }

    public static bool IsInstalled(string? modsRoot)
    {
        if (string.IsNullOrWhiteSpace(modsRoot))
        {
            return false;
        }

        try
        {
            return System.IO.File.Exists(System.IO.Path.Combine(modsRoot, SolverFolderName, SolverAssemblyName));
        }
        catch (Exception ex) when (ex is ArgumentException or System.IO.IOException or NotSupportedException)
        {
            return false;
        }
    }

    /// <summary>
    /// True when the solver's settings say it will search and play on its own. All three switches
    /// matter: a disabled solver does nothing, a solver without automatic calculation only searches
    /// when clicked, and one without full auto shows a route and waits for the player.
    /// </summary>
    public static bool IsArmedToPlay(string? settingsJson)
    {
        if (string.IsNullOrWhiteSpace(settingsJson))
        {
            return false;
        }

        try
        {
            using var document = JsonDocument.Parse(settingsJson);
            var root = document.RootElement;
            if (root.ValueKind != JsonValueKind.Object)
            {
                return false;
            }

            return Bool(root, "solverDisabled") == false
                && Bool(root, "automaticCalculationEnabled") == true
                && Bool(root, "autoEnableFullAuto") == true;
        }
        catch (JsonException)
        {
            return false;
        }
    }

    public static bool IsArmedToPlayAt(string? settingsPath)
    {
        if (string.IsNullOrWhiteSpace(settingsPath))
        {
            return false;
        }

        try
        {
            return System.IO.File.Exists(settingsPath) && IsArmedToPlay(System.IO.File.ReadAllText(settingsPath));
        }
        catch (Exception ex) when (ex is System.IO.IOException or UnauthorizedAccessException or ArgumentException)
        {
            return false;
        }
    }

    /// <summary>
    /// Whether this turn belongs to the solver. Combat only: every other screen is this build's.
    /// </summary>
    public static bool ShouldYield(bool installed, bool armedToPlay, string? screen, bool inCombat)
    {
        if (!installed || !armedToPlay)
        {
            return false;
        }

        return inCombat || string.Equals(screen?.Trim(), "COMBAT", StringComparison.OrdinalIgnoreCase);
    }

    /// <summary>One call for the live path: resolve, read, decide.</summary>
    public static bool ShouldYieldNow(string? compactStateJson)
    {
        var (screen, inCombat) = ReadScreen(compactStateJson);
        return ShouldYield(
            IsInstalled(ResolveModsRoot()),
            IsArmedToPlayAt(ResolveSettingsPath()),
            screen,
            inCombat);
    }

    /// <summary>
    /// Unknown input fails closed: a frame this cannot read is not proven to be a combat frame, and
    /// yielding on a guess would stall a screen the solver never touches.
    /// </summary>
    private static (string? Screen, bool InCombat) ReadScreen(string? compactStateJson)
    {
        if (string.IsNullOrWhiteSpace(compactStateJson))
        {
            return (null, false);
        }

        try
        {
            using var document = JsonDocument.Parse(compactStateJson);
            var root = document.RootElement;
            if (root.ValueKind != JsonValueKind.Object)
            {
                return (null, false);
            }

            var state = root.TryGetProperty("state", out var nested) && nested.ValueKind == JsonValueKind.Object
                ? nested
                : root;
            var screen = state.TryGetProperty("screen", out var screenValue)
                && screenValue.ValueKind == JsonValueKind.String
                ? screenValue.GetString()
                : null;
            var inCombat = state.TryGetProperty("in_combat", out var combatValue)
                && combatValue.ValueKind == JsonValueKind.True;
            return (screen, inCombat);
        }
        catch (JsonException)
        {
            return (null, false);
        }
    }

    private static bool? Bool(JsonElement owner, string name) =>
        owner.TryGetProperty(name, out var value)
            ? value.ValueKind switch
            {
                JsonValueKind.True => true,
                JsonValueKind.False => false,
                _ => null
            }
            : null;
}

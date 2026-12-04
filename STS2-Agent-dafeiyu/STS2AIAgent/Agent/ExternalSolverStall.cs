namespace STS2AIAgent.Agent;

/// <summary>
/// Notices when a delegated fight has stopped moving, so this build can take it back.
/// </summary>
/// <remarks>
/// Yielding to CombatSolver is a statement about who plays, not a promise that the solver will. Its
/// own settings can tell it to stop mid-fight -- `stopFullAutoOnDeathTurn` and
/// `stopFullAutoOnWorseRecalculation` are both on in a stock install, and the second one stops
/// auto-play whenever a recalculation finds the route got worse, which is exactly the moment a fight
/// is hardest. Nothing in this build asked, so both controllers ended up idle on a fully playable
/// board: measured on the 2026-12-04 run, the Queen fight sat at turn 7 with 5/99 HP, three energy,
/// five playable cards and `can_use_combat_actions: true` for over eight minutes.
///
/// The signal is the frame itself. A fight that is being played changes -- a card leaves the hand,
/// a turn ends, an enemy's health drops. A fight nobody is playing looks identical every poll. This
/// class only counts that; deciding to act on it is the caller's.
///
/// Pure and clock-injected so the offline suite can drive it without a game.
/// </remarks>
internal sealed class ExternalSolverStall
{
    /// <summary>
    /// How long a delegated fight may look unchanged before this build takes it back.
    /// </summary>
    /// <remarks>
    /// Long enough that a slow solver search is not mistaken for a stopped one -- CombatSolver's own
    /// calculation is not instant and a deep fight can take seconds -- and short enough that a viewer
    /// does not sit through a dead board. A turn boundary always changes the fingerprint, so a solver
    /// that is merely thinking across several polls is only at risk if a single turn takes this long.
    /// </remarks>
    public static readonly TimeSpan DefaultLimit = TimeSpan.FromSeconds(20);

    private string? _lastFingerprint;
    private DateTimeOffset _unchangedSince;
    private readonly TimeSpan _limit;

    public ExternalSolverStall(TimeSpan? limit = null)
    {
        _limit = limit ?? DefaultLimit;
    }

    /// <summary>How long the current fight has looked unchanged; zero before the first observation.</summary>
    public TimeSpan UnchangedFor(DateTimeOffset now) =>
        _lastFingerprint == null ? TimeSpan.Zero : now - _unchangedSince;

    /// <summary>
    /// Records one delegated poll. Returns true when the fight has looked identical for longer than
    /// the limit, which is the point to stop yielding.
    /// </summary>
    public bool Observe(string? fingerprint, DateTimeOffset now)
    {
        if (string.IsNullOrEmpty(fingerprint))
        {
            // No readable frame is not evidence of a stall: clearing keeps a transient read error from
            // spending the whole budget, and the next readable frame starts the clock again.
            Reset();
            return false;
        }

        if (!string.Equals(_lastFingerprint, fingerprint, StringComparison.Ordinal))
        {
            _lastFingerprint = fingerprint;
            _unchangedSince = now;
            return false;
        }

        return now - _unchangedSince >= _limit;
    }

    /// <summary>Forgets the current fight. Called when the screen changes or the run ends.</summary>
    public void Reset()
    {
        _lastFingerprint = null;
        _unchangedSince = default;
    }
}

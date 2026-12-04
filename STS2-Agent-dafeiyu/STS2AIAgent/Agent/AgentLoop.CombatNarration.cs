using System.Text.Json;
using STS2AIAgent.Config;

namespace STS2AIAgent.Agent;

/// <summary>
/// The delegated-combat narration: one line about the board per turn, sent without waiting for it.
/// </summary>
/// <remarks>
/// Two differences from the action narration, both deliberate:
/// <list type="bullet">
/// <item>It does not wait for audio onset. The solver is already playing; blocking the poll on a TTS
/// round trip would add that latency to every turn of a fight this build is not even driving. The
/// line races the fight instead, which is what "边说边打" means here.</item>
/// <item>It is keyed per turn, not per action. A turn the solver takes in four steps is one beat, not
/// four, so the dedup set is bounded the same way and cleared when the run changes.</item>
/// </list>
/// </remarks>
internal sealed partial class AgentLoop
{
    private readonly HashSet<string> _situationAnnounced = new(StringComparer.Ordinal);
    private string? _situationRunId;

    /// <summary>
    /// Watches a delegated fight for the solver going quiet, so this build can take it back.
    /// </summary>
    /// <remarks>
    /// Only consulted on the delegated path: a frame this build is playing is moving by definition,
    /// and an idle one here would otherwise stop it from ever handing combat over.
    /// </remarks>
    private readonly ExternalSolverStall _solverStall = new();

    /// <summary>
    /// Whether the solver has stopped playing this fight and this build should resume it.
    /// </summary>
    /// <remarks>
    /// Checked before the delegation branch returns, so a fight nobody is playing does not stay
    /// delegated. The fingerprint is the compact frame, so any card played, turn ended or enemy hit
    /// restarts the clock.
    /// </remarks>
    private bool SolverHasStalled(string stateJson)
    {
        var screen = ScreenOf(stateJson);
        if (!string.Equals(screen, "COMBAT", StringComparison.OrdinalIgnoreCase))
        {
            // Leaving combat ends the question; the next fight starts a fresh clock.
            _solverStall.Reset();
            return false;
        }

        return _solverStall.Observe(NoProgressPolicy.Fingerprint(stateJson), DateTimeOffset.UtcNow);
    }

    private async Task NarrateCombatSituationAsync(string stateJson, CancellationToken token)
    {
        if (!_settings().NarrationOverlapEnabled) return;

        try
        {
            using var document = JsonDocument.Parse(stateJson);
            var state = document.RootElement;
            var key = CombatSituationNarration.Key(state);
            if (key == null) return;

            var runId = ReadRunId(stateJson);
            if (!string.Equals(_situationRunId, runId, StringComparison.Ordinal))
            {
                _situationAnnounced.Clear();
                _situationRunId = runId;
            }

            if (!_situationAnnounced.Add(key)) return;
            // Bounded: the keys are per turn, so a long run would otherwise grow this set forever.
            if (_situationAnnounced.Count > 256) _situationAnnounced.Clear();

            if (CombatSituationNarration.For(state) is not { Length: > 0 } line) return;

            var message = new NarrationMessage("combat_situation", null, null, null, line)
            {
                Mode = "overlap",
                ActionId = Guid.NewGuid().ToString("N"),
                RunId = runId,
                StateFingerprint = NoProgressPolicy.Fingerprint(stateJson),
                Screen = "COMBAT",
                Turn = ReadTurn(state),
                // A real budget, not zero: the dispatcher treats "expired" as "drop this line", and a
                // 1 ms budget dropped every one of them before the request was even sent. This is the
                // window in which the line may still start, not a delay the caller waits on.
                StartBudgetMs = 2000,
                ExpiresAtUtcMs = DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() + 2000
            };

            // Fire and forget on purpose. StartOverlapAsync would await the onset, and a delegated
            // fight must not spend that time waiting on the narrator -- the solver is already playing.
            _ = _narration.StartOverlapAsync(message, token).ContinueWith(
                _ => { }, CancellationToken.None, TaskContinuationOptions.OnlyOnFaulted, TaskScheduler.Default);
        }
        catch (JsonException)
        {
            // An unreadable frame is not a reason to stall a fight the solver is already playing.
        }
    }
}

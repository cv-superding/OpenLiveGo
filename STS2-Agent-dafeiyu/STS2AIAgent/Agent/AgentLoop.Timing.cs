using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>
/// The measured stage clock for one turn, kept out of the decision file so the loop stays inside its
/// source budget. Timings are Stopwatch readings, never request-count estimates.
/// </summary>
internal sealed partial class AgentLoop
{
    // Measured boundaries, never request-count estimates. Action includes validation, legacy speech
    // and post-commit settle; background speech does not mutate this completed snapshot.
    private sealed class TurnClock
    {
        private readonly System.Diagnostics.Stopwatch _total = System.Diagnostics.Stopwatch.StartNew();
        private readonly Dictionary<string, double> _stages = new(StringComparer.Ordinal);
        private long _at = System.Diagnostics.Stopwatch.GetTimestamp();
        private string _stage = "state";
        public string? Source { get; set; }
        public void Next(string stage)
        {
            var now = System.Diagnostics.Stopwatch.GetTimestamp();
            _stages[_stage] = _stages.GetValueOrDefault(_stage) + System.Diagnostics.Stopwatch.GetElapsedTime(_at, now).TotalMilliseconds;
            _at = now;
            _stage = stage;
        }
        public AgentTurnResult Attach(AgentTurnResult result)
        {
            Next(_stage);
            result.DecisionSource ??= Source;
            result.Timings = new AgentTurnTimings
            {
                TotalMilliseconds = _total.Elapsed.TotalMilliseconds,
                Stages = new System.Collections.ObjectModel.ReadOnlyDictionary<string, double>(new Dictionary<string, double>(_stages))
            };
            return result;
        }
    }

    private static string? ReadRunId(string json)
    {
        try
        {
            using var state = JsonDocument.Parse(json);
            return state.RootElement.ValueKind == JsonValueKind.Object ? Text(state.RootElement, "run_id") : null;
        }
        catch (JsonException) { return null; }
    }
}

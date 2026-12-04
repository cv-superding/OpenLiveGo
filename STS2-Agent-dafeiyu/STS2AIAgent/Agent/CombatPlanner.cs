using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>
/// Picks a combat action by applying each legal play to the board and scoring what it leaves behind.
/// </summary>
/// <remarks>
/// The shape is <c>dbyrne/ClawTheSpire</c>'s: a solver compares positions rather than asking a model
/// to rank option text. That project reached 76.8% on 1000 benchmark combats this way, and 78.7% with
/// MCTS added on top. This port runs the same comparison at one ply, which keeps the cost in
/// microseconds and adds no runtime dependency.
///
/// What it needs from a frame is the arithmetic the game already states: player HP/block/energy, each
/// living enemy's HP/block/intent/powers, and each card's cost and effect. Anything it cannot read is
/// treated as unknown, and a candidate whose effect is unreadable never outranks one whose effect is
/// known -- so an unparsed card cannot win by default.
///
/// Intent handling is the point. A card's value depends on what the enemies are about to do: block is
/// worth almost nothing against a turn with no attacks, and killing a Buff-intent enemy is worth far
/// more than its HP suggests because that enemy scales every turn it survives.
///
/// This file holds the entry point only. Reading a frame lives in <c>CombatPlanner.Frame.cs</c> and the
/// turn search in <c>CombatPlanner.Search.cs</c>, both split out to keep each file inside its line
/// budget.
/// </remarks>
internal static partial class CombatPlanner
{
    /// <summary>The plan for one frame: which option to play and the score that justified it.</summary>
    /// <remarks>
    /// <see cref="Chosen"/> is null when the frame could not be scored at all. The caller must read
    /// that as "no opinion" rather than as "end the turn": abstaining is not a decision.
    /// </remarks>
    internal readonly record struct Plan(
        JevOption? Chosen,
        double Score,
        string Reason,
        IReadOnlyList<(string Id, double Score)> Ranked)
    {
        public static Plan None { get; } = new(null, double.NegativeInfinity, "unscored", Array.Empty<(string, double)>());
    }

    /// <summary>
    /// Scores every legal play on the frame and returns the best one.
    /// </summary>
    /// <remarks>
    /// <paramref name="options"/> is the same enumerated set the decider would offer a model, so the
    /// planner can only choose an action the bridge accepts. A play must beat ending the turn to be
    /// chosen, which is what stops it spending energy for no gain.
    /// </remarks>
    internal static Plan Choose(
        string snapshotJson,
        List<JevOption> options,
        CombatEvaluator.Weights? weights = null)
    {
        var w = weights ?? CombatEvaluator.Weights.Default;
        if (!TryReadBoard(snapshotJson, out var board, out var cards))
        {
            return Plan.None;
        }

        // Ending the turn is the baseline every play has to beat, so it is scored with the same
        // function the plays are scored with. It was not, and the two rulers differ by the enemy's
        // remaining HP: Score() has no such term, while ScorePosition() charges
        // Threat * (Hp + Block) * DamageAliveWeight for every living enemy. On the 2026-12-03 frame
        // (one 38 HP beetle, 3 energy, five playable cards) this baseline read -36 while the very same
        // board read -173 through ScorePosition, so no non-lethal play could ever beat end_turn:
        // Strike's whole line came to -64 and Bash's to -69. The agent ended every turn holding a full
        // hand -- the "only ends the turn" report -- and once EndTurnDominance withheld end_turn on
        // that same board the planner returned Plan.None, the decider read that as "not scoreable
        // yet", and the loop burned its 150 s limit without playing a card.
        // A frame that states ending the turn kills is a frame where end_turn is not an answer, however
        // the board scores: the cause need not be an enemy attack (a Sandpit countdown kills with the
        // board healthy). Measured as `combat-sandpit-counter-one`.
        var endTurnFatal = TryReadEndTurnFatal(snapshotJson);

        var baseline = CombatEvaluator.ScorePosition(board, w);
        var ranked = new List<(string Id, double Score)>(options.Count);

        // Score every first play by the whole turn it can reach, not by itself alone.
        //
        // A single-ply scorer cannot answer the question a turn asks. With 10 HP, no energy left and
        // two cards it can still afford, each card on its own looks like a bad trade and the planner
        // kept ending the turn -- the 2026-12-03 run died on floor 1 with a hand it never spent. The
        // turn is the unit that survives or dies, so each candidate is expanded over the rest of the
        // energy and scored at the end of that line.
        JevOption? best = null;
        var bestScore = baseline;
        var bestReason = "end the turn";
        var playable = options
            .Where(option => string.Equals(option.Action, "play_card", StringComparison.Ordinal)
                && option.CardIndex is { } index
                && cards.TryGetValue(index, out var card)
                && card.Cost <= board.Energy
                && card.Playable
                && HasKnownEffect(card))
            .ToList();

        foreach (var option in playable)
        {
            var line = BestLine(board, cards, option, w);
            if (line is not { } scored)
            {
                continue;
            }

            ranked.Add((option.Id, scored.Score));
            if (scored.Score > bestScore)
            {
                best = option;
                bestScore = scored.Score;
                bestReason = scored.Reason;
            }
        }

        // Nothing beat ending the turn -- but "nothing beat it" is not permission to die. When the
        // frame states the turn is fatal, the best play is returned even though it scored worse: a
        // worse line that survives beats a better one that does not.
        //
        // The rule cannot apply to a hand with nothing playable in it. Refusing end_turn there leaves
        // no legal answer, the planner returns Plan.None, and the loop waits on a frame that never
        // changes -- measured live at 3 HP with 0 energy and three unplayable cards, where the run
        // stalled five minutes instead of dying. A certain death is the game's business; a hang is
        // not, so the fatal turn is taken when it is the only move left.
        var endTurn = options.FirstOrDefault(option =>
            string.Equals(option.Id, "end_turn", StringComparison.Ordinal));
        if (best == null && endTurn != null && !endTurnFatal)
        {
            ranked.Add((endTurn.Id, baseline));
            return new Plan(endTurn, baseline, "no play beats ending the turn", ranked);
        }

        if (best == null && endTurn != null && endTurnFatal && playable.Count > 0)
        {
            // The least-bad play, not the turn that kills.
            var fallback = playable
                .Select(option => (Option: option, Line: BestLine(board, cards, option, w)))
                .Where(pair => pair.Line is not null)
                .OrderByDescending(pair => pair.Line!.Value.Score)
                .Select(pair => (pair.Option, pair.Line!.Value.Score, pair.Line!.Value.Reason))
                .FirstOrDefault();
            if (fallback.Option != null)
            {
                ranked.Add((fallback.Option.Id, fallback.Score));
                return new Plan(fallback.Option, fallback.Score,
                    $"ending the turn would kill; taking the best play instead ({fallback.Reason})", ranked);
            }
        }

        if (best == null && endTurn != null && endTurnFatal)
        {
            ranked.Add((endTurn.Id, baseline));
            return new Plan(endTurn, baseline,
                "the turn is fatal and nothing in hand is playable: ending it is the only move left", ranked);
        }

        if (best == null)
        {
            return Plan.None;
        }

        ranked.Sort((left, right) => right.Score.CompareTo(left.Score));
        return new Plan(best, bestScore, bestReason, ranked);
    }

    /// <summary>Whether the frame states that ending the turn kills the player.</summary>
    private static bool TryReadEndTurnFatal(string snapshotJson)
    {
        if (string.IsNullOrWhiteSpace(snapshotJson))
        {
            return false;
        }

        try
        {
            using var document = JsonDocument.Parse(snapshotJson);
            var root = document.RootElement;
            var state = root.TryGetProperty("state", out var nested) && nested.ValueKind == JsonValueKind.Object ? nested : root;
            return state.ValueKind == JsonValueKind.Object
                && state.TryGetProperty("combat", out var combat)
                && combat.ValueKind == JsonValueKind.Object
                && combat.TryGetProperty("end_turn_will_kill_player", out var fatal)
                && fatal.ValueKind == JsonValueKind.True;
        }
        catch (JsonException)
        {
            return false;
        }
    }
}

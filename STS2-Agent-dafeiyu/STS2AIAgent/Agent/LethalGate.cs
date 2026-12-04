namespace STS2AIAgent.Agent;

/// <summary>
/// Refuses a model choice whose own combat arithmetic says the player dies, when another option's
/// arithmetic says the player lives.
/// </summary>
/// <remarks>
/// Adopted from <c>shoemoney/jev-the-spire2@f1f39304</c>
/// (<c>spire-demo/learning/lethal-gate.mjs</c>), which reached this design after measuring that
/// Jev's own confidence is not a safety signal. Two live 2026-12-03 measurements on this build
/// reproduce the reason: on one frame at 3 HP facing 10 incoming, the highest-confidence reading
/// (0.68) was <c>end_turn</c> -- certain death -- while a lower-confidence reading picked the block
/// card; and the same options scored between 0.135 and 0.616 purely by rewording their
/// descriptions. A per-id probability therefore measures the shape of the prompt, not whether the
/// move survives, so it cannot be the gate that decides whether to act.
///
/// The rules this keeps from upstream, because each one prevents a specific invented verdict:
/// <list type="bullet">
/// <item>Both sides must be stated. The refused option must state death and the destination must
/// state survival; an option whose outcome is unknown is never read in either direction.</item>
/// <item>The gate only ever moves toward evidence. It never moves away from a warning.</item>
/// <item>When every stated plan dies, the board is unwinnable and no swap is made on survival.
/// A separate, clearly labelled ranking among losses may still prefer the smaller overshoot, and
/// only when the gap is wider than the arithmetic's own noise.</item>
/// </list>
/// </remarks>
internal static class LethalGate
{
    /// <summary>The diagnostic tag for a swap onto a proven survivor.</summary>
    public const string RefusedReason = "lethal_gate";

    /// <summary>The diagnostic tag for a swap onto the least-bad loss when every option dies.</summary>
    public const string LossRankingReason = "lethal_gate_loss_ranking";

    /// <summary>
    /// The diagnostic tag for a frame where end_turn was never offered because a play dominated it.
    /// </summary>
    /// <remarks>
    /// Recorded when <see cref="EndTurnDominance"/> withheld the option, so a reader can tell "the
    /// model chose a card" from "the model would have ended the turn but the arithmetic was better".
    /// </remarks>
    public const string EndTurnDominatedReason = "end_turn_dominated";

    /// <summary>The outcome the gate settled on and why, for the decision log.</summary>
    /// <remarks>
    /// <see cref="LossRanking"/> is deliberately separate from <see cref="Moved"/>: a reader who
    /// sees "moved" must not read it as "and it lived", because on that path every option dies.
    /// </remarks>
    internal readonly record struct Verdict(
        JevOption Choice,
        bool Moved,
        bool LossRanking,
        string? RefusedId,
        bool StatesSurvival,
        bool StatesDeath,
        string Reason);

    /// <summary>
    /// How many HP of overshoot two dying plans must differ by before a swap between them means anything.
    /// </summary>
    /// <remarks>
    /// Two, not one, because one HP is the width of this arithmetic's own rounding noise: a
    /// self-contradicting intent that reports 12 by total and 13 by parts makes two plans one HP
    /// apart indistinguishable. Moving on that would make play worse, which is the one outcome
    /// this tier must never cause.
    /// </remarks>
    private const int LossMarginHp = 2;

    /// <summary>
    /// Applies the gate to <paramref name="chosen"/> over <paramref name="ranking"/>.
    /// </summary>
    /// <remarks>
    /// <paramref name="ranking"/> is the policy's own preference order, so a swap lands on the
    /// best-ranked proven survivor rather than the first one the frame happened to list. Candidates
    /// the ranking does not mention are not considered, because the gate may only move between
    /// options this board already offered.
    /// </remarks>
    public static Verdict Apply(
        JevOption chosen,
        IReadOnlyList<JevOption> ranking,
        IReadOnlyDictionary<string, SurvivalOutcome> verdicts)
    {
        if (!verdicts.TryGetValue(chosen.Id, out var own) || own.Verdict != SurvivalVerdict.Dies)
        {
            var survives = own.Verdict == SurvivalVerdict.Survives;
            var why = survives
                ? "the chosen option's own arithmetic says the player survives"
                : "no survival arithmetic was stated for the chosen option, and nothing is inferred from an unknown";
            return new Verdict(chosen, false, false, null, survives, false, why);
        }

        var alternative = ranking
            .FirstOrDefault(option => !string.Equals(option.Id, chosen.Id, StringComparison.Ordinal)
                && verdicts.TryGetValue(option.Id, out var other)
                && other.Verdict == SurvivalVerdict.Survives);
        if (alternative != null)
        {
            return new Verdict(alternative, true, false, chosen.Id, true, false,
                $"refused {chosen.Id} because its own arithmetic states the player dies; "
                + $"moved to {alternative.Id}, the best-ranked option whose arithmetic states the player survives");
        }

        // Every stated plan dies. Refusing one for another would be a guess about which death is
        // worse, so the only thing left that is still arithmetic is the size of the overshoot.
        var losses = ranking
            .Select(option => (Option: option,
                Outcome: verdicts.TryGetValue(option.Id, out var outcome) ? outcome : SurvivalOutcome.Unknown))
            .Where(item => item.Outcome.Verdict == SurvivalVerdict.Dies && item.Outcome.HpLoss is not null)
            .ToList();
        if (losses.Count < 2)
        {
            return new Verdict(chosen, false, false, null, false, true,
                $"{chosen.Id} states the player dies and no option on this board states survival; "
                + "refusing it would be a guess rather than a reading, so the choice stands");
        }

        var current = losses.FirstOrDefault(item => string.Equals(item.Option.Id, chosen.Id, StringComparison.Ordinal));
        var best = losses.OrderBy(item => item.Outcome.HpLoss!.Value).First();
        var gap = current.Outcome.HpLoss is { } currentLoss ? currentLoss - best.Outcome.HpLoss!.Value : 0;
        if (!string.Equals(best.Option.Id, chosen.Id, StringComparison.Ordinal) && gap >= LossMarginHp)
        {
            return new Verdict(best.Option, true, true, chosen.Id, false, true,
                $"every ranked option states the player dies; {chosen.Id} overshoots by {gap} more hp than "
                + $"{best.Option.Id}, which is past the {LossMarginHp} hp noise floor. This is a ranking among "
                + "losses, not a survival claim: nothing here states the player lives");
        }

        return new Verdict(chosen, false, false, null, false, true,
            $"every ranked option states the player dies and the best overshoot is within {LossMarginHp} hp "
            + "of the chosen one, so the difference is not evidence and the choice stands");
    }
}

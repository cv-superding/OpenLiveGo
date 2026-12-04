namespace STS2AIAgent.Agent;

/// <summary>
/// Withholds <c>end_turn</c> when a legal play's own arithmetic is at least as good.
/// </summary>
/// <remarks>
/// This replaces the card-whitelist witness in <see cref="JevCombatCandidates"/>, which never fired
/// on a live frame. That filter abstained on the 2026-12-03 build for four independent reasons at
/// once -- the hand held <c>TAUNT</c>, the relic list held <c>GORGET</c>, the first enemy carried
/// <c>STRENGTH_POWER 3</c>, and the player carried <c>PLATING_POWER</c> and <c>FRAIL_POWER</c> -- so
/// it was safe and completely inert. Laya kept answering <c>end_turn</c> at 0.979 confidence with
/// three energy and five playable cards, and every such turn then cost a 14k-token model fallback.
///
/// The replacement needs no mechanic identification, only the arithmetic
/// <see cref="CombatOutcomes"/> already states per option:
/// <list type="bullet">
/// <item>A play DOMINATES ending the turn when it states an outcome, loses no more HP than
/// <c>end_turn</c> does, and measurably changes the board. The change matters because a play that
/// only loses the same HP without doing anything is not better than ending the turn.</item>
/// <item>An UNSTATED play dominates nothing. A card whose effect this build cannot parse can
/// therefore never withhold the turn, so suppression is driven by arithmetic rather than by whether
/// a card happened to be named in a list.</item>
/// <item>A play that loses MORE HP than ending the turn is a worse trade and is ignored, so a
/// suicidal card cannot talk the agent out of ending the turn.</item>
/// </list>
/// Only <c>end_turn</c> is ever removed, and only when at least one dominating play survives, so
/// the model always keeps a real choice.
/// </remarks>
internal static class EndTurnDominance
{
    /// <summary>
    /// Returns the options with <c>end_turn</c> removed when a play's arithmetic dominates it.
    /// </summary>
    /// <remarks>
    /// The input list is never mutated, and an option object the caller handed in is returned as the
    /// same instance. When nothing dominates, the list comes back unchanged so a frame with no
    /// evidence behaves exactly as it did before this check existed.
    /// </remarks>
    internal static List<JevOption> Apply(
        List<JevOption> options,
        IReadOnlyDictionary<string, SurvivalOutcome> verdicts)
    {
        var endTurn = options.FirstOrDefault(option =>
            string.Equals(option.Id, "end_turn", StringComparison.Ordinal));
        if (endTurn == null
            || !verdicts.TryGetValue(endTurn.Id, out var baseline)
            || baseline.HpLoss is not { } baselineLoss)
        {
            return options;
        }

        // A lethal end_turn is the lethal gate's case, not this one. Withholding it here would hide
        // the choice the gate exists to refuse, and the gate's own ranking among losses is the only
        // place that can tell one death from a worse death.
        if (baseline.Verdict == SurvivalVerdict.Dies)
        {
            return options;
        }

        var dominated = options.Any(option =>
            !string.Equals(option.Id, "end_turn", StringComparison.Ordinal)
            && Dominates(option, verdicts, baselineLoss));
        return dominated
            ? options.Where(option => !string.Equals(option.Id, "end_turn", StringComparison.Ordinal)).ToList()
            : options;
    }

    private static bool Dominates(
        JevOption option,
        IReadOnlyDictionary<string, SurvivalOutcome> verdicts,
        int baselineLoss)
    {
        if (!verdicts.TryGetValue(option.Id, out var outcome) || outcome.HpLoss is not { } loss)
        {
            return false;
        }

        // Ending the turn is at least as survivable as this play: nothing gained, so keep the option.
        if (loss > baselineLoss)
        {
            return false;
        }

        return outcome.Progress != BoardProgress.None;
    }
}

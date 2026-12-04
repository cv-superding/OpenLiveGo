namespace STS2AIAgent.Agent;

/// <summary>
/// What an option measurably changes on the board, so a play can be told from a no-op.
/// </summary>
/// <remarks>
/// Read from the same arithmetic that writes the description, never from the card's own prose. A
/// card whose text merely contains a number is not evidence of a stated effect, and a card whose
/// effect this build cannot parse carries <see cref="None"/>.
/// </remarks>
[Flags]
internal enum BoardProgress
{
    None = 0,
    Damage = 1,
    Block = 2,
    Kill = 4
}

/// <summary>
/// What an option's own arithmetic says about ending the turn after playing it.
/// </summary>
/// <remarks>
/// <see cref="SurvivalVerdict.Unknown"/> is the default and is never read as either safety or death.
/// The distinction is load-bearing: a card whose effect line this build cannot parse, an unread
/// enemy intent, or a screen with no combat arithmetic all produce it, and treating that as "dies"
/// would invent a verdict the frame never stated.
/// </remarks>
internal enum SurvivalVerdict
{
    Unknown = 0,
    Survives = 1,
    Dies = 2
}

/// <summary>
/// One option's stated outcome: whether the player is alive after it, the HP margin, and what the
/// play measurably changed.
/// </summary>
/// <remarks>
/// <see cref="HpAfter"/> is null whenever <see cref="Verdict"/> is <see cref="SurvivalVerdict.Unknown"/>.
/// When the verdict is <see cref="SurvivalVerdict.Dies"/> the value is clamped at zero by the
/// arithmetic itself, so <see cref="HpLoss"/> carries the margin that ranking among losses needs.
/// </remarks>
internal readonly record struct SurvivalOutcome(
    SurvivalVerdict Verdict,
    int? HpAfter,
    int? HpLoss,
    BoardProgress Progress = BoardProgress.None)
{
    public static SurvivalOutcome Unknown { get; } = new(SurvivalVerdict.Unknown, null, null);

    public static SurvivalOutcome Of(int hp, long taken, BoardProgress progress = BoardProgress.None)
    {
        var after = (long)hp - taken;
        return after <= 0
            ? new SurvivalOutcome(SurvivalVerdict.Dies, 0, (int)Math.Min(int.MaxValue, taken), progress)
            : new SurvivalOutcome(SurvivalVerdict.Survives, (int)after, (int)Math.Min(int.MaxValue, taken), progress);
    }
}

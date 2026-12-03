namespace STS2AIAgent.Agent;

/// <summary>
/// What an option's own arithmetic says about ending the turn after playing it.
/// </summary>
/// <remarks>
/// <see cref="Unknown"/> is the default and is never read as either safety or death. The
/// distinction is load-bearing: a card whose effect line this build cannot parse, an unread
/// enemy intent, or a screen with no combat arithmetic all produce <see cref="Unknown"/>, and
/// treating that as "dies" would invent a verdict the frame never stated.
/// </remarks>
internal enum SurvivalVerdict
{
    Unknown = 0,
    Survives = 1,
    Dies = 2
}

/// <summary>
/// One option's stated outcome: whether the player is alive after it, and by how much HP.
/// </summary>
/// <remarks>
/// <see cref="HpAfter"/> is null whenever <see cref="Verdict"/> is <see cref="SurvivalVerdict.Unknown"/>.
/// When the verdict is <see cref="SurvivalVerdict.Dies"/> the value is clamped at zero by the
/// arithmetic itself, so <see cref="HpLoss"/> carries the margin that ranking among losses needs.
/// </remarks>
internal readonly record struct SurvivalOutcome(SurvivalVerdict Verdict, int? HpAfter, int? HpLoss)
{
    public static SurvivalOutcome Unknown { get; } = new(SurvivalVerdict.Unknown, null, null);

    public static SurvivalOutcome Of(int hp, long taken)
    {
        var after = (long)hp - taken;
        return after <= 0
            ? new SurvivalOutcome(SurvivalVerdict.Dies, 0, (int)Math.Min(int.MaxValue, taken))
            : new SurvivalOutcome(SurvivalVerdict.Survives, (int)after, (int)Math.Min(int.MaxValue, taken));
    }
}

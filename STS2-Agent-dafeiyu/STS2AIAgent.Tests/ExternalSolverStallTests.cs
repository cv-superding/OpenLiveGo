using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// A delegated fight the solver stopped playing must not stay delegated.
/// </summary>
/// <remarks>
/// Yielding on "installed and armed" alone is a deadlock waiting for a setting: CombatSolver ships
/// with `stopFullAutoOnWorseRecalculation` on, so it stops exactly when a fight turns bad. Measured on
/// the 2026-12-04 run: the Queen fight sat at turn 7, 5/99 HP, three energy and five playable cards,
/// with `can_use_combat_actions: true`, for over eight minutes -- both controllers idle.
/// </remarks>
internal static class ExternalSolverStallTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("SolverStall.MovingFightIsNotAStall", () => Task.Run(MovingFightIsNotAStall));
        yield return ("SolverStall.IdleFightIsATakeover", () => Task.Run(IdleFightIsATakeover));
        yield return ("SolverStall.ProgressRestartsTheClock", () => Task.Run(ProgressRestartsTheClock));
        yield return ("SolverStall.UnreadableFrameIsNotEvidence", () => Task.Run(UnreadableFrameIsNotEvidence));
    }

    private static readonly DateTimeOffset T0 = new(2026, 12, 4, 1, 0, 0, TimeSpan.Zero);

    private static void MovingFightIsNotAStall()
    {
        var stall = new ExternalSolverStall(TimeSpan.FromSeconds(20));
        // A solver playing cards hands back a different frame every poll.
        Assert.False(stall.Observe("A", T0), "the first frame cannot be a stall");
        Assert.False(stall.Observe("B", T0.AddSeconds(10)), "a changed frame is progress");
        Assert.False(stall.Observe("C", T0.AddSeconds(19)), "a changed frame is progress");
    }

    private static void IdleFightIsATakeover()
    {
        var stall = new ExternalSolverStall(TimeSpan.FromSeconds(20));
        Assert.False(stall.Observe("A", T0), "the first frame cannot be a stall");
        Assert.False(stall.Observe("A", T0.AddSeconds(19)), "one short poll is not a stall");
        Assert.True(stall.Observe("A", T0.AddSeconds(20)), "an unchanged fight past the limit is a stall");
        Assert.True(stall.Observe("A", T0.AddSeconds(60)), "it stays a stall while nothing moves");
    }

    private static void ProgressRestartsTheClock()
    {
        var stall = new ExternalSolverStall(TimeSpan.FromSeconds(20));
        stall.Observe("A", T0);
        stall.Observe("A", T0.AddSeconds(18));
        // The solver plays something at the last moment: the takeover clock must not survive it.
        Assert.False(stall.Observe("B", T0.AddSeconds(21)), "a frame that moved restarts the clock");
        Assert.False(stall.Observe("B", T0.AddSeconds(30)), "the clock is measured from the change");
        Assert.True(stall.Observe("B", T0.AddSeconds(41)), "20s after the change is a stall again");
    }

    private static void UnreadableFrameIsNotEvidence()
    {
        var stall = new ExternalSolverStall(TimeSpan.FromSeconds(20));
        Assert.False(stall.Observe(null, T0), "no frame is not a stall");
        Assert.False(stall.Observe(null, T0.AddMinutes(5)), "a read that never succeeds is not a verdict");
        // After the gap, the first readable frame starts over rather than inheriting the elapsed time.
        Assert.False(stall.Observe("A", T0.AddMinutes(5)), "the first readable frame starts the clock");
        Assert.False(stall.Observe("A", T0.AddMinutes(5).AddSeconds(10)), "10s is not a stall");
    }
}

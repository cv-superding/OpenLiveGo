using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// The hand-off to an installed external combat solver.
/// </summary>
/// <remarks>
/// Both directions are load-bearing. Yielding when no solver is armed would leave the run with no
/// controller in combat; not yielding when one is armed puts two controllers on the same hand, which
/// is the state the 2026-12-03 run was measured in -- this build reached floor 8 on 0/80 HP while the
/// solver cleared floor 1 at 80/80.
/// </remarks>
internal static class ExternalCombatSolverPolicyTests
{
    private const string CombatFrame = """{"screen":"COMBAT","in_combat":true,"available_actions":["play_card","end_turn"]}""";
    private const string MapFrame = """{"screen":"MAP","in_combat":false,"available_actions":["choose_map_node"]}""";

    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("ExternalSolver.YieldsCombatWhenArmed", () => Task.Run(YieldsCombatWhenArmed));
        yield return ("ExternalSolver.KeepsNonCombatScreens", () => Task.Run(KeepsNonCombatScreens));
        yield return ("ExternalSolver.NotInstalledNeverYields", () => Task.Run(NotInstalledNeverYields));
        yield return ("ExternalSolver.ManualSolverNeverYields", () => Task.Run(ManualSolverNeverYields));
        yield return ("ExternalSolver.UnreadableSettingsNeverYield", () => Task.Run(UnreadableSettingsNeverYield));
        yield return ("ExternalSolver.DelegationPollsInsteadOfTimingOut", () => Task.Run(DelegationPollsInsteadOfTimingOut));
    }

    private static void YieldsCombatWhenArmed()
    {
        Assert.True(
            ExternalCombatSolverPolicy.ShouldYield(installed: true, armedToPlay: true, screen: "COMBAT", inCombat: true),
            "an armed solver must get the combat frame");
        // The screen and the flag are both evidence; either one alone is enough.
        Assert.True(
            ExternalCombatSolverPolicy.ShouldYield(true, true, "COMBAT", false),
            "a COMBAT screen without the flag is still combat");
        Assert.True(
            ExternalCombatSolverPolicy.ShouldYield(true, true, "SOMETHING_ELSE", true),
            "in_combat without a COMBAT screen is still combat");
    }

    private static void KeepsNonCombatScreens()
    {
        foreach (var screen in new[] { "MAP", "REWARD", "SHOP", "REST", "EVENT", "CARD_SELECT" })
        {
            Assert.False(
                ExternalCombatSolverPolicy.ShouldYield(true, true, screen, false),
                $"{screen} belongs to this build, not to the combat solver");
        }
    }

    private static void NotInstalledNeverYields()
    {
        Assert.False(
            ExternalCombatSolverPolicy.ShouldYield(installed: false, armedToPlay: true, screen: "COMBAT", inCombat: true),
            "with no solver installed, combat must stay with this build");
    }

    private static void ManualSolverNeverYields()
    {
        Assert.False(
            ExternalCombatSolverPolicy.ShouldYield(true, armedToPlay: false, "COMBAT", true),
            "a solver left on manual is a suggestion box; yielding would leave the run unplayed");
    }

    private static void UnreadableSettingsNeverYield()
    {
        Assert.False(ExternalCombatSolverPolicy.IsArmedToPlay(null), "no settings file is not armed");
        Assert.False(ExternalCombatSolverPolicy.IsArmedToPlay("not json"), "malformed settings are not armed");
        Assert.False(ExternalCombatSolverPolicy.IsArmedToPlay("""{"solverDisabled":true,"automaticCalculationEnabled":true,"autoEnableFullAuto":true}"""),
            "a disabled solver is not armed");
        Assert.False(ExternalCombatSolverPolicy.IsArmedToPlay("""{"solverDisabled":false,"automaticCalculationEnabled":true,"autoEnableFullAuto":false}"""),
            "a solver without full auto only shows a route");
        Assert.True(ExternalCombatSolverPolicy.IsArmedToPlay("""{"solverDisabled":false,"automaticCalculationEnabled":true,"autoEnableFullAuto":true}"""),
            "all three switches on is armed");
    }

    /// <summary>
    /// A delegated combat must poll, not run the 150-second "waiting for the game" clock down: the
    /// solver is playing that fight, and stopping the session there would report a working hand-off
    /// as a hang.
    /// </summary>
    private static void DelegationPollsInsteadOfTimingOut()
    {
        var recovery = new AutoPlayRecovery();
        var (stop, kind, delay) = recovery.Observe(new AgentTurnResult { DelegatedToExternalSolver = true });
        Assert.True(stop == null && kind == null, "a delegated combat must not stop the session");
        Assert.True(delay <= TimeSpan.FromMilliseconds(500),
            $"a delegated combat must poll quickly, got {delay.TotalMilliseconds}ms");

        // Repeating it many times still must not stop: nothing failed and nothing is stuck.
        for (var i = 0; i < 400; i++)
        {
            (stop, kind, delay) = recovery.Observe(new AgentTurnResult { DelegatedToExternalSolver = true });
            Assert.True(stop == null, $"delegated combat stopped the session on poll {i}: {stop}");
        }
    }
}

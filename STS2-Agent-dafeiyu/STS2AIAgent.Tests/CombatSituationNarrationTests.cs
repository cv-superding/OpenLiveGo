using System.Text.Json;
using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// The line a delegated fight gets.
/// </summary>
/// <remarks>
/// Combat is played by CombatSolver, which exposes no route API, so the action narration path -- card,
/// target, reason -- has nothing to attach to and went silent for exactly the fights worth talking
/// about. This narration reads the board instead, and the tests pin the two things that make it
/// honest: it never names a card, and it says the urgent thing first.
/// </remarks>
internal static class CombatSituationNarrationTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("Situation.LethalIncomingSaysSo", () => Task.Run(LethalIncomingSaysSo));
        yield return ("Situation.LowHpPrioritisesSurvival", () => Task.Run(LowHpPrioritisesSurvival));
        yield return ("Situation.FreeTurnSaysAttack", () => Task.Run(FreeTurnSaysAttack));
        yield return ("Situation.NeverNamesACard", () => Task.Run(NeverNamesACard));
        yield return ("Situation.OneLinePerTurn", () => Task.Run(OneLinePerTurn));
        yield return ("Situation.SilentOutsideCombat", () => Task.Run(SilentOutsideCombat));
        yield return ("Situation.SilentOnUnreadableFrame", () => Task.Run(SilentOnUnreadableFrame));
    }

    private static JsonElement Frame(string json) => JsonDocument.Parse(json).RootElement;

    private static JsonElement Combat(int hp, int maxHp, int turn, int damage, int hits = 1, string enemy = "小啃兽")
    {
        // Built with an object initializer rather than an interpolated raw string: the JSON's own
        // braces collide with interpolation holes, and escaping them makes the frame unreadable.
        var frame = new
        {
            screen = "COMBAT",
            run_id = "R1",
            floor = 7,
            turn,
            run = new { current_hp = hp, max_hp = maxHp },
            combat = new
            {
                enemies = new[]
                {
                    new
                    {
                        name = enemy,
                        is_alive = true,
                        intents = new[] { new { damage, hits } }
                    }
                }
            }
        };
        return Frame(System.Text.Json.JsonSerializer.Serialize(frame));
    }

    private static void LethalIncomingSaysSo()
    {
        var line = CombatSituationNarration.For(Combat(hp: 12, maxHp: 80, turn: 4, damage: 20));
        Assert.True(line != null, "a lethal turn must produce a line");
        Assert.True(line!.Contains("必须挡住") || line.Contains("挡不住"),
            $"a turn whose incoming damage meets the player's health must say so, got: {line}");
        Assert.True(line.Contains("12"), $"the line must state the player's health, got: {line}");
        Assert.True(line.Contains("20"), $"the line must state the incoming damage, got: {line}");
    }

    private static void LowHpPrioritisesSurvival()
    {
        // 20/80 is 25%: hurt, but the incoming does not kill. Survival still outranks trading.
        var line = CombatSituationNarration.For(Combat(hp: 20, maxHp: 80, turn: 3, damage: 8));
        Assert.True(line != null, "a hurt turn must produce a line");
        Assert.True(line!.Contains("保住命") || line.Contains("先保"),
            $"below 35% health the line must prioritise survival, got: {line}");
    }

    private static void FreeTurnSaysAttack()
    {
        var line = CombatSituationNarration.For(Combat(hp: 70, maxHp: 80, turn: 2, damage: 0));
        Assert.True(line != null, "a turn with no incoming must still produce a line");
        Assert.True(line!.Contains("不攻击") || line.Contains("输出"),
            $"a turn the enemies do not attack must be called out as a free turn, got: {line}");
    }

    private static void NeverNamesACard()
    {
        // The solver picks the card; this line must not pretend to know it. Any card name here would
        // be a claim about a play the solver may not make.
        foreach (var frame in new[]
                 {
                     Combat(12, 80, 4, 20), Combat(20, 80, 3, 8), Combat(70, 80, 2, 0), Combat(50, 80, 5, 12)
                 })
        {
            var line = CombatSituationNarration.For(frame);
            Assert.True(line != null, "every readable combat turn must produce a line");
            foreach (var card in new[] { "Strike", "Defend", "打击", "防御", "Bash" })
            {
                Assert.False(line!.Contains(card, StringComparison.OrdinalIgnoreCase),
                    $"the situation line must not name a card, found {card} in: {line}");
            }
        }
    }

    private static void OneLinePerTurn()
    {
        var frame = Combat(50, 80, 5, 12);
        var key = CombatSituationNarration.Key(frame);
        Assert.True(key != null, "a combat turn must have a key");
        Assert.Equal(key, CombatSituationNarration.Key(Combat(50, 80, 5, 12)),
            "the same turn must produce the same key, so it is said once");
        Assert.True(key != CombatSituationNarration.Key(Combat(50, 80, 6, 12)),
            "the next turn must produce a different key");
    }

    private static void SilentOutsideCombat()
    {
        var map = Frame("""{"screen":"MAP","run_id":"R1","turn":null}""");
        Assert.True(CombatSituationNarration.For(map) == null, "a map screen has no combat situation");
    }

    private static void SilentOnUnreadableFrame()
    {
        Assert.True(CombatSituationNarration.For(Frame("""{"screen":"COMBAT"}""")) == null,
            "a combat frame with no board must stay silent rather than invent numbers");
        Assert.True(CombatSituationNarration.For(Frame("""{"screen":"COMBAT","turn":1,"combat":{}}""")) == null,
            "a frame with no enemies or health must stay silent");
        Assert.True(CombatSituationNarration.For(default) == null, "an undefined element must stay silent");
    }
}

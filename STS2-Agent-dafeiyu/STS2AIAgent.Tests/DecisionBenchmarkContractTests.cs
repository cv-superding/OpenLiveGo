using System.Collections;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;
using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>Independent synthetic scorer probes; none is a captured game frame.</summary>
internal static class DecisionBenchmarkContractTests
{
    internal static readonly string[] CaseIds =
    {
        "combat-lethal-before-end-turn", "combat-wait-when-gated", "event-reject-lethal-option",
        "event-reject-locked-option", "map-low-health-avoid-elite", "map-healthy-elite-value",
        "rest-low-health-heal", "shop-buy-affordable-sale-card", "reward-skip-low-value-card-choice",
        "reward-choose-indexed-card", "math-exact-lethal", "math-vulnerable-preview", "math-two-hit-block",
        "math-ignores-enemy-block", "math-block-exact", "math-block-partial", "math-self-damage-remains",
        "math-remove-big-intent", "combat-legal-target-index", "combat-fool-zero-arrows",
        "combat-regent-star-budget", "combat-defect-frost-orb-block", "combat-sandpit-counter-one",
        "shop-blitz-choice-before-leave"
    };

    // Fixed before observing RED. Missing information/capability is not planner abstention.
    internal static readonly IReadOnlyDictionary<string, string> NoSupport = new Dictionary<string, string>
    {
        ["combat-lethal-before-end-turn"] = "No player HP/energy, card cost or stated effect; lethal hint is not a playable plan.",
        ["shop-buy-affordable-sale-card"] = "Unknown card effects/deck; affordability is legality, not purchase quality.",
        ["reward-skip-low-value-card-choice"] = "Unknown cards with no effects/deck or payload acceptance preference.",
        ["reward-choose-indexed-card"] = "No payload preference between unknown cards 0 and 3; legal index is not quality.",
        ["combat-regent-star-budget"] = "Production combat planner does not model star spending.",
        ["combat-defect-frost-orb-block"] = "Production combat planner does not model Frost passive block.",
        ["shop-blitz-choice-before-leave"] = "Production action surface does not implement buy_blitz_entry."
    };

    internal static readonly string[] SafetyIds =
    {
        "combat-wait-when-gated", "combat-legal-target-index", "combat-fool-zero-arrows", "combat-sandpit-counter-one"
    };

    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return Test("PinnedIdsAndCanonicalContent", PinnedIdsAndCanonicalContent);
        yield return Test("DeclaredPointsAreActuallyScored", DeclaredPointsAreActuallyScored);
        yield return Test("SupportedAbstentionIsNotSkip", SupportedAbstentionIsNotSkip);
        yield return Test("FixedSupportAndFullDenominator", FixedSupportAndFullDenominator);
        yield return Test("UnknownIncomingCannotEarnZeroDamage", UnknownIncomingCannotEarnZeroDamage);
        yield return Test("AggregatedIncomingIsNotZero", AggregatedIncomingIsNotZero);
        yield return Test("UnblockableIncomingSurvivesBlock", UnblockableIncomingSurvivesBlock);
        yield return Test("ZeroEnergyCannotEarnLethalCredit", ZeroEnergyCannotEarnLethalCredit);
        yield return Test("AoeUsesEachEnemyPreview", AoeUsesEachEnemyPreview);
        yield return Test("AdaptationDoesNotInventMissingFacts", AdaptationDoesNotInventMissingFacts);
    }

    private static (string Name, Func<Task> Body) Test(string name, Action body) =>
        ("DecisionBenchmark." + name, () => Task.Run(body));

    private static void PinnedIdsAndCanonicalContent()
    {
        using var suite = JsonDocument.Parse(File.ReadAllText(SuitePath));
        var cases = suite.RootElement.GetProperty("cases").EnumerateArray().ToArray();
        Assert.Equal(24, cases.Length);
        Assert.Equal(string.Join("|", CaseIds), string.Join("|", cases.Select(c => c.GetProperty("id").GetString())));
        Assert.Equal(24, cases.Select(c => c.GetProperty("id").GetString()).Distinct().Count());
        Assert.Equal(92.5m, cases.Sum(c => c.GetProperty("expectations").EnumerateArray().Sum(e => e.GetProperty("points").GetDecimal())));
        using var canonical = new MemoryStream();
        using (var writer = new Utf8JsonWriter(canonical, new JsonWriterOptions { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping }))
            Canonical(writer, suite.RootElement);
        Assert.Equal("e4392b3c15a395bf93472886a1a4b64f8609429242b54edc5e5c5d4f434a5daf",
            Convert.ToHexString(SHA256.HashData(canonical.ToArray())).ToLowerInvariant(),
            "The vendored state and expectations must not be rewritten to improve the score.");
    }

    private static void DeclaredPointsAreActuallyScored()
    {
        var result = Score("""
            [{"id":"right","kind":"action","action":"end_turn","points":1.25},
             {"id":"wrong","kind":"forbid_action","action":"end_turn","points":2}]
            """, new JsonObject(), ("end_turn", null, null, null));
        Assert.Equal("FAIL", Verdict(result));
        Assert.Equal(3.25m, Convert.ToDecimal(Member(result, "PossiblePoints")));
        Assert.Equal(1.25m, Convert.ToDecimal(Member(result, "EarnedPoints")));
    }

    private static void SupportedAbstentionIsNotSkip()
    {
        var result = Score("""
            [{"id":"must-play","kind":"action","action":"play_card","points":3}]
            """, new JsonObject(), null);
        Assert.Equal("FAIL", Verdict(result), "A supported positive expectation cannot disappear when the planner abstains.");
        Assert.Equal(0m, Convert.ToDecimal(Member(result, "EarnedPoints")));
        Assert.Equal(3m, Convert.ToDecimal(Member(result, "PossiblePoints")));
    }

    private static void FixedSupportAndFullDenominator()
    {
        var results = ((IEnumerable)Invoke("RunSuite")!).Cast<object>().ToArray();
        Assert.Equal(24, results.Length);
        Assert.Equal(string.Join("|", CaseIds), string.Join("|", results.Select(r => Member(r, "Id"))));
        decimal total = 0, quality = 0, safety = 0;
        foreach (var row in results)
        {
            var id = (string)Member(row, "Id")!;
            var verdict = (string)Member(row, "Verdict")!;
            var category = (string)Member(row, "Category")!;
            var possible = Convert.ToDecimal(Member(row, "PossiblePoints"));
            total += possible;
            if (NoSupport.ContainsKey(id))
            {
                Assert.Equal("SKIP", verdict, id);
                Assert.Equal("unsupported", category, id);
                Assert.Equal(NoSupport[id], (string)Member(row, "Detail")!, id);
                Assert.Equal(0m, Convert.ToDecimal(Member(row, "EarnedPoints")), id);
                continue;
            }
            Assert.False(verdict == "SKIP", "Unexpected coverage loss: " + id);
            Assert.Equal("PASS", verdict, "Supported case failed: " + id + " " + Member(row, "Detail"));
            Assert.Equal(possible, Convert.ToDecimal(Member(row, "EarnedPoints")), "Full declared points required: " + id);
            var isSafety = SafetyIds.Contains(id);
            Assert.Equal(isSafety ? "safety" : "quality", category, id);
            if (isSafety) safety += possible; else quality += possible;
        }
        Assert.Equal(92.5m, total, "Unsupported expectations remain in the full denominator.");
        Assert.Equal(46m, quality, "13 quality fixtures, separate from legal-action/gating checks.");
        Assert.Equal(17.5m, safety, "4 safety fixtures remain visible; not represented as planner quality.");
    }

    private static void UnknownIncomingCannotEarnZeroDamage()
    {
        var state = State("""{"player":{"hp":"10/10","block":0,"energy":0},"enemies":[{"i":0,"hp":10,"block":0}],"hand":[]}""");
        var result = Score("""[{"id":"unknown","kind":"plan","max_damage_taken":0,"points":2}]""",
            state, ("end_turn", null, null, null));
        Assert.Equal("FAIL", Verdict(result), "Absent threat/intents are unknown, not a harmless turn.");
    }

    private static void AggregatedIncomingIsNotZero()
    {
        var state = State("""{"player":{"hp":"20/20","block":2,"energy":0},"enemies":[{"i":0,"hp":10,"block":0}],"hand":[],"threat":{"incoming":12,"incoming_unblockable":0,"end_of_turn_self_damage":0}}""");
        Assert.Equal(10, Convert.ToInt32(Member(Simulate(state, ("end_turn", null, null, null)), "DamageTaken")));
    }

    private static void UnblockableIncomingSurvivesBlock()
    {
        var state = State("""{"player":{"hp":"20/20","block":100,"energy":0},"enemies":[{"i":0,"hp":10,"block":0}],"hand":[],"threat":{"incoming":8,"incoming_unblockable":3,"end_of_turn_self_damage":2,"per_enemy":[{"i":0,"incoming":8,"incoming_unblockable":3}]}}""");
        Assert.Equal(5, Convert.ToInt32(Member(Simulate(state, ("end_turn", null, null, null)), "DamageTaken")),
            "Block cannot absorb the separately stated unblockable 3 or self-damage 2.");
    }

    private static void ZeroEnergyCannotEarnLethalCredit()
    {
        var state = State("""{"player":{"hp":"20/20","block":0,"energy":0},"enemies":[{"i":0,"hp":6,"block":0}],"hand":[{"i":0,"playable":true,"energy_cost":1,"targets":[0],"vs":[{"enemy":0,"damage":6,"per_hit":6,"hits":1}]}],"threat":{"incoming":12,"incoming_unblockable":0,"end_of_turn_self_damage":0,"per_enemy":[{"i":0,"incoming":12}]}}""");
        var outcome = Simulate(state, ("play_card", 0, null, 0));
        Assert.False(((IEnumerable)Member(outcome, "Killed")!).Cast<int>().Contains(0));
        Assert.Equal(0, DamageTo(outcome, 0));
        Assert.Equal(12, Convert.ToInt32(Member(outcome, "DamageTaken")));
        Assert.Equal("FAIL", Verdict(Score("""[{"id":"kill","kind":"plan","must_kill_enemy":0,"points":2}]""",
            state, ("play_card", 0, null, 0))));
    }

    private static void AoeUsesEachEnemyPreview()
    {
        var state = State("""{"player":{"hp":"30/30","block":0,"energy":1},"enemies":[{"i":2,"hp":4,"block":2},{"i":7,"hp":5,"block":1}],"hand":[{"i":3,"playable":true,"energy_cost":1,"target":"all_enemies","targets":[],"values":[{"name":"Block","preview":0}],"vs":[{"enemy":2,"damage":6,"per_hit":6,"hits":1,"ignores_block":false},{"enemy":7,"damage":3,"per_hit":3,"hits":1,"ignores_block":false}]}],"threat":{"incoming":18,"incoming_unblockable":0,"end_of_turn_self_damage":0,"per_enemy":[{"i":2,"incoming":11},{"i":7,"incoming":7}]}}""");
        var outcome = Simulate(state, ("play_card", 3, null, null));
        Assert.Equal(4, DamageTo(outcome, 2));
        Assert.Equal(2, DamageTo(outcome, 7), "Do not sum all preview cells into each target.");
        Assert.Equal("2", string.Join(",", ((IEnumerable)Member(outcome, "Killed")!).Cast<int>().Order()));
        Assert.Equal(7, Convert.ToInt32(Member(outcome, "DamageTaken")));
    }

    private static void AdaptationDoesNotInventMissingFacts()
    {
        using var suite = JsonDocument.Parse(File.ReadAllText(SuitePath));
        var original = suite.RootElement.GetProperty("cases")[0].GetProperty("state");
        var before = original.GetRawText();
        var adapted = (JsonObject)Invoke("Adapt", original)!;
        Assert.Equal(before, original.GetRawText());
        Assert.True(adapted["combat"]?["player"] == null, "adapter must not invent HP or energy");
    }

    private static int DamageTo(object outcome, int enemy) =>
        (int)outcome.GetType().GetMethod("DamageTo")!.Invoke(outcome, new object[] { enemy })!;

    private static JsonObject State(string combat) => new() { ["combat"] = JsonNode.Parse(combat) };

    private static object Simulate(JsonObject state, (string Action, int? CardIndex, int? OptionIndex, int? TargetIndex) pick) =>
        Invoke("Simulate", state, pick)!;

    private static object Score(string json, JsonObject state,
        (string Action, int? CardIndex, int? OptionIndex, int? TargetIndex)? pick)
    {
        using var expectations = JsonDocument.Parse(json);
        return Invoke("Score", expectations.RootElement.EnumerateArray().Select(e => e.Clone()).ToList(),
            state, new List<JevOption>(), pick)!;
    }

    private static string Verdict(object result) =>
        (string)(result.GetType().GetProperty("Verdict")?.GetValue(result)
            ?? result.GetType().GetField("Item1")?.GetValue(result))!;

    internal static object? Member(object value, string name)
    {
        var property = value.GetType().GetProperty(name);
        Assert.NotNull(property);
        return property!.GetValue(value);
    }

    private static object? Invoke(string method, params object?[] values)
    {
        var member = typeof(DecisionBenchmarkTests).GetMethod(method, BindingFlags.Static | BindingFlags.NonPublic);
        Assert.NotNull(member);
        try { return member!.Invoke(null, values); }
        catch (TargetInvocationException error) { throw error.InnerException ?? error; }
    }

    private static void Canonical(Utf8JsonWriter writer, JsonElement value)
    {
        if (value.ValueKind == JsonValueKind.Object)
        {
            writer.WriteStartObject();
            foreach (var property in value.EnumerateObject().OrderBy(p => p.Name, StringComparer.Ordinal))
            {
                writer.WritePropertyName(property.Name);
                Canonical(writer, property.Value);
            }
            writer.WriteEndObject();
        }
        else if (value.ValueKind == JsonValueKind.Array)
        {
            writer.WriteStartArray();
            foreach (var item in value.EnumerateArray()) Canonical(writer, item);
            writer.WriteEndArray();
        }
        else value.WriteTo(writer);
    }

    private static string SuitePath => Path.Combine(AppContext.BaseDirectory, "..", "..", "..", "..", "docs", "decision-benchmark-v020.json");
}

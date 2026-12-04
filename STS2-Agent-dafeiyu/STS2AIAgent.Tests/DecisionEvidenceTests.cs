using System.Reflection;
using System.Text.Json;
using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

internal static class DecisionEvidenceTests
{
    // Synthetic literals, not captured telemetry. The requested indices intentionally differ from
    // array positions; post-hand reorders and removes a card so identity must come from pre-state.
    private const string Pre = """
        {"state":{"run_id":"RUN_SYNTHETIC_6","screen":"COMBAT","turn":9,
        "combat":{"player":{"hp":"21/80","energy":1,"block":0},
        "hand":[{"i":1,"cid":811,"card_id":"OTHER_CARD"},{"i":5,"cid":901,"card_id":"TEST_STRIKE"}],
        "enemies":[{"i":7,"enemy_id":"TEST_ENEMY_7","hp":"6/6","block":0}]},
        "settings":{"apiKey":"sk-never-log-this-key"},"reasoning":"PRIVATE_MODEL_REASONING"}}
        """;
    private const string Result = """
        {"action":"play_card","status":"completed","state":{"run_id":"RUN_SYNTHETIC_6","turn":9,
        "combat":{"player":{"hp":"21/80","energy":0},"hand":[{"i":0,"cid":811,"card_id":"OTHER_CARD"}],
        "enemies":[{"i":7,"enemy_id":"TEST_ENEMY_7","hp":"0/6"}]}},
        "provider":{"authorization":"Bearer hidden-provider-token"},"reasoning":"POST_PRIVATE_REASONING"}
        """;
    private const string Action = """{"action":"play_card","card_index":5,"target_index":7}""";

    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return Test("OptInAndChosenIdentity", OptInAndChosenIdentity);
        yield return Test("RestrictedBoundedRedacted", RestrictedBoundedRedacted);
        yield return Test("InvalidOrMissingReceiptDoesNotFabricate", InvalidOrMissingReceiptDoesNotFabricate);
        yield return Test("LogPersistsOnlyExplicitEvidence", LogPersistsOnlyExplicitEvidence);
        yield return Test("SseRetainsRunAndEvidence", SseRetainsRunAndEvidence);
    }

    private static (string Name, Func<Task> Body) Test(string name, System.Action body) =>
        ("DecisionEvidence." + name, () => Task.Run(body));

    private static void OptInAndChosenIdentity()
    {
        Assert.Null(Capture(false, Pre, Result, Action, "test-build-6", "synthetic"));
        var evidence = Capture(true, Pre, Result, Action, "test-build-6", "synthetic");
        Assert.NotNull(evidence);
        using var document = JsonDocument.Parse(JsonSerializer.Serialize(evidence));
        var row = document.RootElement;
        Assert.Equal("synthetic", Field(row, "provenance").GetString());
        Assert.Equal("RUN_SYNTHETIC_6", Field(row, "run_id").GetString());
        Assert.Equal(9, Field(row, "turn").GetInt32());
        Assert.Equal("test-build-6", Field(row, "build_id").GetString());
        Assert.Equal("play_card", Field(row, "chosen_action").GetString());
        Assert.Equal(5, Field(row, "card_index").GetInt32());
        Assert.Equal(7, Field(row, "target_index").GetInt32());
        Assert.Equal("TEST_STRIKE", Field(row, "card_id").GetString());
        Assert.Equal(901, Field(row, "card_identity").GetInt32());
        Assert.Equal("TEST_ENEMY_7", Field(row, "target_identity").GetString());
        Assert.Equal("completed", Field(row, "status").GetString());
        var before = Field(row, "pre_state_ref").GetString()!;
        var after = Field(row, "post_state_ref").GetString()!;
        Assert.True(before.StartsWith("sha256:", StringComparison.Ordinal) && before.Length == 71);
        Assert.True(after.StartsWith("sha256:", StringComparison.Ordinal) && after.Length == 71);
        Assert.False(before == after, "References must identify the two actual states, not repeat the pre-state.");
        Assert.Equal(before, Field(JsonSerializer.SerializeToElement(Capture(true, Pre, Result, Action,
            "test-build-6", "synthetic")), "pre_state_ref").GetString());
    }

    private static void RestrictedBoundedRedacted()
    {
        var huge = Pre.Replace("PRIVATE_MODEL_REASONING", new string('x', 32000));
        var evidence = Capture(true, huge, Result, Action,
            "Authorization: Bearer hidden-build-token\n" + new string('b', 5000), "synthetic");
        var json = JsonSerializer.Serialize(evidence);
        Assert.True(json.Length < 2048, "One record must be bounded independently of payload and reasoning length.");
        foreach (var secret in new[] { "sk-never-log-this-key", "hidden-provider-token", "hidden-build-token",
                     "POST_PRIVATE_REASONING", "apiKey", "settings", "reasoning", new string('x', 200) })
            Assert.False(json.Contains(secret, StringComparison.Ordinal), "Restricted evidence leaked: " + secret[..Math.Min(secret.Length, 24)]);
        using var parsed = JsonDocument.Parse(json);
        Assert.True(Field(parsed.RootElement, "build_id").GetString()!.Length <= 128);
        var allowed = new HashSet<string>(new[] { "provenance", "run_id", "turn", "build_id", "chosen_action",
            "card_index", "target_index", "option_index", "card_id", "card_identity", "target_identity",
            "pre_state_ref", "post_state_ref", "status" }, StringComparer.Ordinal);
        foreach (var property in parsed.RootElement.EnumerateObject())
            Assert.True(allowed.Contains(property.Name), "Unapproved evidence field: " + property.Name);
    }

    private static void InvalidOrMissingReceiptDoesNotFabricate()
    {
        Assert.Null(Capture(true, Pre, null, Action, "b", "synthetic"));
        Assert.Null(Capture(true, Pre, "{bad", Action, "b", "synthetic"));
        Assert.Null(Capture(true, Pre, Result.Replace("completed", "rejected"), Action, "b", "synthetic"));
        Assert.Null(Capture(true, Pre, Result, Action.Replace("play_card", "end_turn"), "b", "synthetic"));
        Assert.Null(Capture(true, Pre, Result, Action, "b", "invented-capture"));
        var noPre = Capture(true, null, Result, Action, "b", "synthetic");
        Assert.Null(noPre); // Stable card identity cannot be reconstructed from a mutated post-hand.
    }

    private static void LogPersistsOnlyExplicitEvidence()
    {
        var root = Path.Combine(Path.GetTempPath(), "sts2-agent6-evidence-" + Guid.NewGuid().ToString("N"));
        var path = Path.Combine(root, "decisions.jsonl");
        try
        {
            var log = new DecisionLog(path, capacity: 2);
            log.Record("agent_loop", "end_turn", runId: "RUN_SYNTHETIC_6");
            using (var absent = JsonDocument.Parse(log.RenderJson()))
                Assert.False(absent.RootElement.GetProperty("decisions")[0].TryGetProperty("evidence", out _));
            var evidence = Capture(true, Pre, Result, Action, "build6", "synthetic");
            var entry = Record(log, evidence);
            using var json = JsonDocument.Parse(log.RenderJson());
            var row = json.RootElement.GetProperty("decisions")[1];
            Assert.Equal(5, Field(Field(row, "evidence"), "card_index").GetInt32());
            Assert.Equal("RUN_SYNTHETIC_6", Field(row, "run_id").GetString());
            Assert.True(File.ReadAllText(path).Contains("\"evidence\"", StringComparison.Ordinal));
            Assert.False(File.ReadAllText(path).Contains("PRIVATE_MODEL_REASONING", StringComparison.Ordinal));
            Assert.NotNull(entry.GetType().GetProperty("evidence")?.GetValue(entry));
        }
        finally { if (Directory.Exists(root)) Directory.Delete(root, true); }
    }

    private static void SseRetainsRunAndEvidence()
    {
        var plain = new DecisionLog().Record("agent_loop", "end_turn", runId: "RUN_A");
        using (var data = JsonDocument.Parse(DecisionPublishFixture.Invoke(plain)))
        {
            Assert.Equal("decision_made", Field(data.RootElement, "type").GetString());
            Assert.Equal("RUN_A", Field(Field(data.RootElement, "data"), "run_id").GetString());
        }
        var recorded = Record(new DecisionLog(), Capture(true, Pre, Result, Action, "build6", "synthetic"));
        using var output = JsonDocument.Parse(DecisionPublishFixture.Invoke(recorded));
        var row = Field(output.RootElement, "data");
        Assert.Equal("RUN_SYNTHETIC_6", Field(row, "run_id").GetString());
        Assert.Equal(901, Field(Field(row, "evidence"), "card_identity").GetInt32());
        Assert.Equal(7, Field(Field(row, "evidence"), "target_index").GetInt32());
    }

    private static object? Capture(bool enabled, string? pre, string? result, string? action, string? build, string provenance)
    {
        var type = typeof(DecisionLog).Assembly.GetType("STS2AIAgent.Agent.DecisionEvidence");
        Assert.True(type != null, "Missing restricted DecisionEvidence capture helper.");
        var method = type!.GetMethod("Capture", BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static);
        Assert.True(method != null, "Missing DecisionEvidence.Capture.");
        try { return method!.Invoke(null, new object?[] { enabled, pre, result, action, build, provenance }); }
        catch (TargetInvocationException error) { throw error.InnerException ?? error; }
    }

    private static DecisionLogEntry Record(DecisionLog log, object? evidence)
    {
        var method = typeof(DecisionLog).GetMethod(nameof(DecisionLog.Record))!;
        Assert.True(method.GetParameters().Any(p => p.Name == "evidence"), "Record must accept explicitly opted-in evidence.");
        var fields = new Dictionary<string, object?> { ["source"] = "agent_loop", ["action"] = "play_card",
            ["runId"] = "RUN_SYNTHETIC_6", ["evidence"] = evidence };
        return (DecisionLogEntry)method.Invoke(log, method.GetParameters().Select(p =>
            fields.TryGetValue(p.Name!, out var value) ? value : p.DefaultValue).ToArray())!;
    }

    private static JsonElement Field(JsonElement root, string name)
    {
        Assert.True(root.TryGetProperty(name, out var value), "Missing evidence/event field: " + name);
        return value;
    }
}

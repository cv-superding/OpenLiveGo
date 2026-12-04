using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace STS2AIAgent.Agent;

/// <summary>
/// Restricted receipt facts, not replay state or model reasoning. Capture must be explicitly enabled
/// at the execution boundary, with that action's actual pre-state, request and accepted response.
/// Synthetic fixtures must say synthetic; provenance is a caller assertion, not a live-run verdict.
/// </summary>
internal sealed record DecisionEvidence(
    string provenance,
    string? run_id,
    int? turn,
    string? build_id,
    string chosen_action,
    int? card_index,
    int? target_index,
    int? option_index,
    string? card_id,
    long? card_identity,
    string? target_identity,
    string pre_state_ref,
    string? post_state_ref,
    string status)
{
    private const int MaxInputChars = 2 * 1024 * 1024;

    public static DecisionEvidence? Capture(bool enabled, string? preStateJson, string? actResultJson,
        string? actionJson, string? buildId, string provenance = "captured")
    {
        if (!enabled || provenance is not ("captured" or "synthetic")
            || !Readable(preStateJson) || !Readable(actResultJson) || !Readable(actionJson)) return null;
        try
        {
            using var preDocument = JsonDocument.Parse(preStateJson!);
            using var resultDocument = JsonDocument.Parse(actResultJson!);
            using var actionDocument = JsonDocument.Parse(actionJson!);
            var pre = StateOf(Unwrap(preDocument.RootElement));
            var result = Unwrap(resultDocument.RootElement);
            var request = Unwrap(actionDocument.RootElement);
            var action = Text(request, "action");
            var status = Text(result, "status");
            if (pre.ValueKind != JsonValueKind.Object || request.ValueKind != JsonValueKind.Object
                || status is not ("completed" or "pending") || string.IsNullOrWhiteSpace(action)
                || !string.Equals(action, Text(result, "action"), StringComparison.Ordinal)) return null;

            var cardIndex = Index(request, "card_index");
            var targetIndex = Index(request, "target_index");
            var optionIndex = Index(request, "option_index");
            var combat = Child(pre, "combat");
            var card = cardIndex is { } ci ? Indexed(Child(combat, "hand"), ci) : default;
            if (action == "play_card" && (cardIndex == null || card.ValueKind != JsonValueKind.Object)) return null;
            var target = targetIndex is { } ti ? Indexed(Child(combat, "enemies"), ti) : default;
            var post = Child(result, "state");
            if (post.ValueKind == JsonValueKind.Object) post = StateOf(post);
            var run = Text(pre, "run_id") ?? Text(Child(pre, "run"), "run_id");
            var postRun = Text(post, "run_id") ?? Text(Child(post, "run"), "run_id");
            // A new run may begin on an accepted menu action, but cannot be the same combat receipt.
            if (action == "play_card" && run != null && postRun != null && run != postRun) return null;
            return new DecisionEvidence(provenance, run == "run_unknown" ? null : Clean(run, 64),
                Index(pre, "turn"), Clean(buildId, 128), Clean(action, 96)!, cardIndex, targetIndex, optionIndex,
                Clean(Text(card, "card_id") ?? Text(card, "id"), 128), Integer(card, "cid"),
                Clean(Text(target, "enemy_id") ?? Text(target, "id"), 128), Reference(pre),
                post.ValueKind == JsonValueKind.Object ? Reference(post) : null, status!).Sanitize();
        }
        catch (JsonException) { return null; }
        catch (ArgumentException) { return null; }
    }

    /// <summary>Defensive whitelist even for deserialized/manual entries; no unbounded strings.</summary>
    internal DecisionEvidence? Sanitize()
    {
        if (provenance is not ("captured" or "synthetic") || status is not ("completed" or "pending")
            || string.IsNullOrWhiteSpace(chosen_action) || !IsReference(pre_state_ref)
            || post_state_ref != null && !IsReference(post_state_ref)) return null;
        return this with
        {
            run_id = run_id == "run_unknown" ? null : Clean(run_id, 64),
            turn = turn is >= 0 ? turn : null,
            build_id = Clean(build_id, 128), chosen_action = Clean(chosen_action, 96)!,
            card_index = card_index is >= 0 ? card_index : null,
            target_index = target_index is >= 0 ? target_index : null,
            option_index = option_index is >= 0 ? option_index : null,
            card_id = Clean(card_id, 128), card_identity = card_identity is >= 0 ? card_identity : null,
            target_identity = Clean(target_identity, 128)
        };
    }

    private static bool Readable(string? json) => !string.IsNullOrWhiteSpace(json) && json.Length <= MaxInputChars;

    private static JsonElement Unwrap(JsonElement value)
    {
        for (var i = 0; i < 3 && value.ValueKind == JsonValueKind.Object; i++)
        {
            var data = Child(value, "data");
            if (data.ValueKind != JsonValueKind.Object) break;
            value = data;
        }
        return value;
    }

    private static JsonElement StateOf(JsonElement value)
    {
        var state = Child(value, "state");
        return state.ValueKind == JsonValueKind.Object ? state : value;
    }

    private static JsonElement Child(JsonElement value, string name) =>
        value.ValueKind == JsonValueKind.Object && value.TryGetProperty(name, out var child) ? child : default;

    private static string? Text(JsonElement value, string name) =>
        Child(value, name) is var child && child.ValueKind == JsonValueKind.String ? child.GetString() : null;

    private static long? Integer(JsonElement value, string name) =>
        Child(value, name) is var child && child.ValueKind == JsonValueKind.Number && child.TryGetInt64(out var n) && n >= 0 ? n : null;

    private static int? Index(JsonElement value, string name) => Integer(value, name) is { } n && n <= int.MaxValue ? (int)n : null;

    private static JsonElement Indexed(JsonElement array, int index)
    {
        if (array.ValueKind != JsonValueKind.Array) return default;
        var position = 0;
        foreach (var item in array.EnumerateArray())
        {
            var stated = Index(item, "i") ?? Index(item, "index");
            if ((stated ?? position) == index) return item;
            position++;
        }
        return default;
    }

    private static string Reference(JsonElement state) =>
        "sha256:" + Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(state.GetRawText()))).ToLowerInvariant();

    private static bool IsReference(string? value) => value != null && value.Length == 71
        && value.StartsWith("sha256:", StringComparison.Ordinal) && value.AsSpan(7).IndexOfAnyExcept("0123456789abcdef".AsSpan()) < 0;

    private static string? Clean(string? value, int length)
    {
        if (string.IsNullOrWhiteSpace(value)) return null;
        var text = DiagnosticExport.Redact(value).Replace('\r', ' ').Replace('\n', ' ').Trim();
        return text.Length <= length ? text : text[..length];
    }
}

using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>
/// Detects the ownership boundary for non-combat-only sessions.
/// </summary>
/// <remarks>
/// Ported from <c>CharTyr/STS2-Agent</c> v0.20.0. Unknown input fails closed, so a transient or
/// malformed frame cannot leak an action into combat -- the failure that matters here is deciding a
/// frame is non-combat when it is not.
/// </remarks>
internal static class NonCombatOnlyPolicy
{
    public static bool IsCombat(string? screen, bool inCombat) =>
        inCombat || string.Equals(screen, "COMBAT", StringComparison.OrdinalIgnoreCase);

    public static bool IsCombatSnapshot(string? json)
    {
        if (string.IsNullOrWhiteSpace(json))
        {
            return true;
        }

        try
        {
            using var document = JsonDocument.Parse(json);
            var root = document.RootElement;
            if (root.ValueKind != JsonValueKind.Object)
            {
                return true;
            }

            var state = root.TryGetProperty("state", out var nested) && nested.ValueKind == JsonValueKind.Object
                ? nested
                : root;
            var screen = state.TryGetProperty("screen", out var screenValue)
                && screenValue.ValueKind == JsonValueKind.String
                ? screenValue.GetString()
                : null;
            if (string.IsNullOrWhiteSpace(screen)
                || screen.Equals("UNKNOWN", StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }

            if (!state.TryGetProperty("in_combat", out var malformedCombat)
                || malformedCombat.ValueKind is not (JsonValueKind.True or JsonValueKind.False))
            {
                return true;
            }

            return IsCombat(screen, malformedCombat.ValueKind == JsonValueKind.True);
        }
        catch (JsonException)
        {
            return true;
        }
    }
}

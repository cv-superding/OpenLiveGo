using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>
/// Picks an event option when the choice follows from what the frame already states.
/// </summary>
/// <remarks>
/// Events were the largest remaining request sink after combat went free: on the 2026-12-03 run ten of
/// twenty model requests were <c>choose_event_option</c>, and the model's own reasoning shows what it
/// was doing with them -- "I don't know the Torus card. Let's try searching? No search tool." It was
/// reading option text and guessing at consequences the frame does not spell out.
///
/// The rules below only take a choice the frame itself settles:
/// <list type="bullet">
/// <item>A <c>kill</c> option is never taken. The game marks it; nothing else on the screen outranks it.</item>
/// <item>A locked option is never taken.</item>
/// <item>A single unlocked, non-killing option is taken -- there is no trade-off in a list of one.</item>
/// <item>Every remaining option that is a plain "leave"/"proceed" is taken when nothing else is
/// available, because an unspent event is not a loss.</item>
/// </list>
/// Everything else abstains and goes to the model. An option that costs HP or Max HP for a card is a
/// real trade-off, and the frame does not state enough to price it: the event index carries a risk
/// grade per event, not per option, so using it here would be reading a different question's answer.
/// </remarks>
internal static class EventPlanner
{
    /// <summary>The chosen option, or null when this frame needs the model.</summary>
    internal readonly record struct Pick(JevOption? Chosen, string Reason);

    internal static Pick Choose(string snapshotJson, List<JevOption> options)
    {
        var eventOptions = options
            .Where(option => string.Equals(option.Action, "choose_event_option", StringComparison.Ordinal))
            .ToList();
        if (eventOptions.Count == 0)
        {
            return new Pick(null, "not an event decision");
        }

        if (!TryReadOptions(snapshotJson, out var stated))
        {
            return new Pick(null, "the event options are not readable");
        }

        // A killing option is out of the question even when it is the only one offered.
        var safe = eventOptions
            .Where(option => option.OptionIndex is { } index
                && stated.TryGetValue(index, out var view)
                && !view.Locked
                && !view.Kills)
            .ToList();

        if (safe.Count == 0)
        {
            return new Pick(null, "every option is locked or fatal");
        }

        if (safe.Count == 1)
        {
            var only = safe[0];
            var kills = stated[only.OptionIndex!.Value].Kills;
            return new Pick(only, kills
                ? "the only option the game does not mark as fatal"
                : "the event offers a single option");
        }

        // Several safe options are a trade-off unless they are all plain leaves, in which case any of
        // them is the same answer and the first is as good as the last.
        var leaves = safe.Where(option => stated[option.OptionIndex!.Value].Proceed).ToList();
        if (leaves.Count == safe.Count)
        {
            return new Pick(leaves[0], "every remaining option just leaves the event");
        }

        return new Pick(null, "the event offers a real trade-off");
    }

    /// <summary>What the frame states about each option, keyed by its index.</summary>
    private readonly record struct OptionView(bool Locked, bool Kills, bool Proceed);

    private static bool TryReadOptions(string snapshotJson, out Dictionary<int, OptionView> options)
    {
        options = [];
        if (string.IsNullOrWhiteSpace(snapshotJson))
        {
            return false;
        }

        try
        {
            using var document = JsonDocument.Parse(snapshotJson);
            var root = document.RootElement;
            var state = root.TryGetProperty("state", out var nested) && nested.ValueKind == JsonValueKind.Object
                ? nested
                : root;
            if (state.ValueKind != JsonValueKind.Object
                || !state.TryGetProperty("event", out var eventElement)
                || eventElement.ValueKind != JsonValueKind.Object
                || !eventElement.TryGetProperty("options", out var array)
                || array.ValueKind != JsonValueKind.Array)
            {
                return false;
            }

            foreach (var option in array.EnumerateArray())
            {
                if (option.ValueKind != JsonValueKind.Object
                    || !TryReadInt(option, "i", out var index))
                {
                    continue;
                }

                options[index] = new OptionView(
                    Locked: ReadBool(option, "locked") || ReadBool(option, "is_locked"),
                    Kills: ReadBool(option, "kill") || ReadBool(option, "will_kill_player"),
                    Proceed: ReadBool(option, "proceed") || ReadBool(option, "is_proceed"));
            }

            return options.Count > 0;
        }
        catch (JsonException)
        {
            return false;
        }
    }

    private static bool ReadBool(JsonElement owner, string name) =>
        owner.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.True;

    private static bool TryReadInt(JsonElement owner, string name, out int value)
    {
        value = 0;
        return owner.TryGetProperty(name, out var element)
            && element.ValueKind == JsonValueKind.Number
            && element.TryGetInt32(out value);
    }
}

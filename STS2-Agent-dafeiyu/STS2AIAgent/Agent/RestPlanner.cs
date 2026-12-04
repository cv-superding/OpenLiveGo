using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>
/// Chooses a rest-site option by what the run still needs, not by asking a model.
/// </summary>
/// <remarks>
/// A rest site offers the same small, fixed menu every time, and the choice between its options is
/// arithmetic on two numbers the frame already states: current HP against max HP, and whether the deck
/// still holds an upgradeable card. That makes it the same kind of decision as the shop -- a
/// comparison, not a judgement -- and the model has already shown it cannot read a board: on the
/// 2026-12-03 run it answered <c>proceed</c> at 0.30 confidence in a shop holding 59 gold, and its
/// combat pick moved with option ORDER rather than with the board.
///
/// The rule is the one a strong player uses:
/// <list type="bullet">
/// <item>Rest only when the HP is actually needed. A rest at full HP heals nothing, so it is a lost
/// campfire.</item>
/// <item>Otherwise take the option that improves the deck permanently, which is the smith.</item>
/// <item>Dig and lift are worth taking when they are offered and the deck does not need a smith,
/// because both are permanent too.</item>
/// </list>
/// Anything it cannot identify is left alone: the planner abstains rather than inventing a choice, so
/// an unfamiliar campfire still reaches the model.
///
/// The option's KIND is read from <c>rest.options[].option_id</c>, not from the enumerated option id.
/// An enumerated option is <c>choose_rest_option:{index}</c> and says nothing about what the index
/// does, so matching the kind on that string would silently match nothing and hand every campfire
/// back to the model.
/// </remarks>
internal static class RestPlanner
{
    /// <summary>The chosen rest option, or null when this frame is not a rest-site decision.</summary>
    internal readonly record struct Pick(JevOption? Chosen, string Reason);

    /// <summary>
    /// HP below this fraction of max is worth a rest. Above it, the campfire is better spent on the
    /// deck, because a permanent upgrade pays out in every later fight while a heal is spent once.
    /// </summary>
    /// <remarks>
    /// Half, not two thirds. A rest heals about a third of max HP, so at 66% the heal still leaves the
    /// player below where an upgrade would have put the whole deck -- and the upgrade is permanent
    /// while the heal is spent once. Measured on the 2026-12-03 live run: every campfire was taken as
    /// a rest (the log reads "HP 24/80 — below 50%. Heal."), the deck never improved, and the run
    /// reached floor 11 on 6/87. Below half the heal is worth more than the upgrade; above it, the
    /// deck is the better buy.
    /// </remarks>
    private const double RestHpFraction = 0.50;

    internal static Pick Choose(string snapshotJson, List<JevOption> options)
    {
        if (!TryReadRest(snapshotJson, out var rest))
        {
            return new Pick(null, "not a rest site");
        }

        var restIndex = rest.IndexOf("REST");
        var smithIndex = rest.IndexOf("SMITH");

        // A heal at full HP is worth nothing, so the deck option always wins there.
        var wantsHeal = rest.MaxHp > 0 && (double)rest.Hp / rest.MaxHp < RestHpFraction;
        if (wantsHeal && restIndex is { } heal && OptionAt(options, heal) is { } restOption)
        {
            return new Pick(restOption, $"rest: {rest.Hp}/{rest.MaxHp} hp is below {RestHpFraction:P0} of max");
        }

        if (rest.HasUpgradeable && smithIndex is { } smith && OptionAt(options, smith) is { } smithOption)
        {
            return new Pick(smithOption, "smith: the deck still has a card worth upgrading");
        }

        // Dig and lift are permanent gains too, and both beat a heal that is not needed.
        foreach (var (kind, reason) in new[]
                 {
                     ("DIG", "dig: a permanent relic beats a heal that is not needed"),
                     ("LIFT", "lift: a permanent stat beats a heal that is not needed")
                 })
        {
            if (rest.IndexOf(kind) is { } index && OptionAt(options, index) is { } option)
            {
                return new Pick(option, reason);
            }
        }

        // Nothing permanent is on offer and the heal is not needed, but resting is still the only
        // option that does anything at all.
        return restIndex is { } fallback && OptionAt(options, fallback) is { } fallbackOption
            ? new Pick(fallbackOption, "rest: nothing permanent is offered")
            : new Pick(null, "no recognised rest option");
    }

    /// <summary>The enumerated option for this rest index, or null when the frame did not offer it.</summary>
    private static JevOption? OptionAt(List<JevOption> options, int index) =>
        options.FirstOrDefault(option =>
            string.Equals(option.Action, "choose_rest_option", StringComparison.Ordinal)
            && option.OptionIndex == index);

    /// <summary>The rest frame's options by kind, plus the two facts the choice needs.</summary>
    private sealed class RestFrame
    {
        public int Hp { get; set; }

        public int MaxHp { get; set; }

        public bool HasUpgradeable { get; set; } = true;

        /// <summary>Option index for each kind, matched case-insensitively on the game's option id.</summary>
        public Dictionary<string, int> ByKind { get; } = new(StringComparer.OrdinalIgnoreCase);

        /// <summary>The index of an option whose id contains <paramref name="kind"/>, if offered.</summary>
        public int? IndexOf(string kind) =>
            ByKind.TryGetValue(kind, out var index) ? index : null;
    }

    /// <summary>
    /// Reads the frame's rest options and HP, or false when this is not a rest site.
    /// </summary>
    /// <remarks>
    /// <paramref name="frame"/>'s <c>HasUpgradeable</c> is read from the payload when it carries the
    /// flag and defaults to true otherwise: offering a smith is itself evidence there is something to
    /// smith, and a smith offered on a fully upgraded deck is the game's business, not this planner's
    /// guess.
    /// </remarks>
    private static bool TryReadRest(string snapshotJson, out RestFrame frame)
    {
        frame = new RestFrame();
        if (string.IsNullOrWhiteSpace(snapshotJson))
        {
            return false;
        }

        try
        {
            using var document = JsonDocument.Parse(snapshotJson);
            var root = document.RootElement;
            if (root.ValueKind != JsonValueKind.Object)
            {
                return false;
            }

            var state = root.TryGetProperty("state", out var nested) && nested.ValueKind == JsonValueKind.Object
                ? nested
                : root;
            if (state.ValueKind != JsonValueKind.Object
                || !string.Equals(ReadString(state, "screen"), "REST", StringComparison.OrdinalIgnoreCase)
                || !state.TryGetProperty("rest", out var rest) || rest.ValueKind != JsonValueKind.Object)
            {
                return false;
            }

            // HP lives on the run in the compact view; the rest payload itself carries options only.
            if (state.TryGetProperty("run", out var run) && run.ValueKind == JsonValueKind.Object)
            {
                ReadHp(run, frame);
            }

            if (rest.TryGetProperty("player", out var player) && player.ValueKind == JsonValueKind.Object)
            {
                ReadHp(player, frame);
            }

            if (rest.TryGetProperty("has_upgradeable_card", out var flag)
                && flag.ValueKind is JsonValueKind.True or JsonValueKind.False)
            {
                frame.HasUpgradeable = flag.ValueKind == JsonValueKind.True;
            }

            if (rest.TryGetProperty("options", out var array) && array.ValueKind == JsonValueKind.Array)
            {
                foreach (var option in array.EnumerateArray())
                {
                    if (option.ValueKind != JsonValueKind.Object
                        || !TryReadInt(option, "index", out var index))
                    {
                        continue;
                    }

                    // A disabled option cannot be chosen, so it is not a candidate even if it is the
                    // one this policy would prefer.
                    if (option.TryGetProperty("is_enabled", out var enabled)
                        && enabled.ValueKind == JsonValueKind.False)
                    {
                        continue;
                    }

                    var id = ReadString(option, "option_id");
                    if (string.IsNullOrEmpty(id))
                    {
                        continue;
                    }

                    foreach (var kind in new[] { "REST", "SMITH", "DIG", "LIFT" })
                    {
                        if (id.Contains(kind, StringComparison.OrdinalIgnoreCase))
                        {
                            frame.ByKind.TryAdd(kind, index);
                        }
                    }
                }
            }

            return true;
        }
        catch (JsonException)
        {
            return false;
        }
    }

    private static void ReadHp(JsonElement owner, RestFrame frame)
    {
        if (TryReadInt(owner, "current_hp", out var current) && TryReadInt(owner, "max_hp", out var max))
        {
            frame.Hp = current;
            frame.MaxHp = max;
            return;
        }

        if (!owner.TryGetProperty("hp", out var element) || element.ValueKind != JsonValueKind.String)
        {
            return;
        }

        var parts = (element.GetString() ?? string.Empty).Split('/');
        if (parts.Length == 2 && int.TryParse(parts[0], out var hp) && int.TryParse(parts[1], out var maxHp))
        {
            frame.Hp = hp;
            frame.MaxHp = maxHp;
        }
    }

    private static string? ReadString(JsonElement owner, string name) =>
        owner.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;

    private static bool TryReadInt(JsonElement owner, string name, out int value)
    {
        value = 0;
        return owner.TryGetProperty(name, out var element)
            && element.ValueKind == JsonValueKind.Number
            && element.TryGetInt32(out value);
    }
}

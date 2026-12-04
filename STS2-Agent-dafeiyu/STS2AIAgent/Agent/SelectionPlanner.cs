using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>
/// Picks the card a deck-selection screen asks for, by what the prompt is asking.
/// </summary>
/// <remarks>
/// These screens were the slowest and least reliable part of the 2026-12-03 run: a "choose a card to
/// exhaust" prompt (True Grit) cost three model requests and the model's own reasoning shows it was
/// guessing the parameter shape -- "option_index must come from the latest payload, but I sent
/// card_i". A selection is not a judgement call. The prompt states one verb, the cards are known, and
/// which card to give up follows from the deck the run is trying to build.
///
/// The verb decides the direction:
/// <list type="bullet">
/// <item>Exhaust, discard, remove: give up the least useful card. That is what those effects are for.</item>
/// <item>Upgrade, enchant: take the card that improves most.</item>
/// <item>Transform: also a removal of sorts, so the least useful card goes.</item>
/// </list>
/// When the prompt states no verb this build recognizes, the planner abstains and the model still gets
/// its turn -- an unread prompt is not evidence about which card to lose.
///
/// The card scoring reuses <see cref="DeckPlanner"/>'s tier list rather than inventing a second one: a
/// card that is worth taking as a reward is worth keeping, and two independent rankings would drift.
/// </remarks>
internal static class SelectionPlanner
{
    /// <summary>The card to select, or null when this frame is not a selection this planner can read.</summary>
    internal readonly record struct Pick(JevOption? Chosen, string Reason);

    internal static Pick Choose(string snapshotJson, List<JevOption> options)
    {
        if (!TryReadSelection(snapshotJson, out var selection))
        {
            return new Pick(null, "not a card selection");
        }

        // A card that is already picked is not a candidate: clicking it again toggles it off, which
        // is how a multi-pick screen stayed at zero while the planner kept re-choosing the same card.
        var candidates = options
            .Where(option => string.Equals(option.Action, "select_deck_card", StringComparison.Ordinal)
                && option.OptionIndex is { } index
                && !selection.AlreadySelected.Contains(index))
            .ToList();
        if (candidates.Count == 0)
        {
            return new Pick(null, "every selectable card on this frame is already picked");
        }

        var give = selection.WantsLeastUseful;
        var scored = candidates
            .Select(option => (Option: option, Score: Score(option, selection.CardIds)))
            .OrderBy(item => give ? item.Score : -item.Score)
            .ThenBy(item => item.Option.OptionIndex)
            .ToList();

        var best = scored[0];
        return new Pick(best.Option, give
            ? $"exhaust/discard: give up the least useful card ({Describe(best.Option)}, tier {best.Score})"
            : $"upgrade: take the most useful card ({Describe(best.Option)}, tier {best.Score})");
    }

    /// <summary>
    /// A rough usefulness score for the card this option names, from <see cref="DeckPlanner"/>'s tiers.
    /// </summary>
    /// <remarks>
    /// The card ID comes from the frame's own <c>selection.cards[].card_id</c>, not from the option
    /// description: an indexed option's description is the localized display line
    /// ("坚毅+ [1费]：获得9点格挡。"), which never contains an id. Reading the id from the description
    /// meant every card scored the same and the "least useful" pick was simply the first one listed --
    /// which is what the failing test caught.
    /// </remarks>
    private static int Score(JevOption option, IReadOnlyDictionary<int, string> cardIds)
    {
        if (option.OptionIndex is { } index && cardIds.TryGetValue(index, out var cardId))
        {
            return DeckPlanner.TierOfCardId(cardId);
        }

        return DeckPlanner.TierOf(option.Description ?? string.Empty);
    }

    private static string Describe(JevOption option) =>
        string.IsNullOrWhiteSpace(option.Description) ? option.Id : option.Description!;

    /// <summary>The selection screen's verb, and the counts and marks that bound a legal pick.</summary>
    /// <remarks>
    /// <see cref="SelectedCount"/> and <see cref="Min"/> exist because a selection can ask for more
    /// than one card: a "remove 5 cards" screen was answered by re-picking the same card forever. The
    /// planner chose the best *remaining* card every frame, but "remaining" was computed from the tier
    /// list alone -- the frame's own `selected` marks were never read, so the first Strike stayed the
    /// winner after it had already been clicked and the screen never reached its minimum. Measured on
    /// the 2026-12-04 run: fifty identical `select_deck_card 0` decisions, `selected_count` stuck at
    /// 0, auto-play alive but motionless on floor 18.
    /// </remarks>
    private readonly record struct Selection(
        bool WantsLeastUseful,
        IReadOnlyDictionary<int, string> CardIds,
        IReadOnlySet<int> AlreadySelected,
        int SelectedCount,
        int Min,
        int Max);

    /// <summary>
    /// Reads the prompt, or false when this is not a deck-selection frame.
    /// </summary>
    /// <remarks>
    /// The verb is matched in both languages the game ships: the prompt is localized text, and matching
    /// only English would make every Chinese client's selection unreadable.
    /// </remarks>
    private static bool TryReadSelection(string snapshotJson, out Selection selection)
    {
        selection = default;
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
                || !state.TryGetProperty("selection", out var element)
                || element.ValueKind != JsonValueKind.Object)
            {
                return false;
            }

            var prompt = ReadString(element, "prompt") ?? string.Empty;
            var kind = ReadString(element, "kind") ?? string.Empty;

            // Give-up verbs first: "exhaust" appears in prompts that also mention upgrading, and the
            // verb that decides the direction is the one the effect performs.
            var giveUp = Contains(prompt, "消耗") || Contains(prompt, "弃")
                || Contains(prompt, "移除") || Contains(prompt, "转化")
                || Contains(prompt, "exhaust") || Contains(prompt, "discard")
                || Contains(prompt, "remove") || Contains(prompt, "transform");

            var keep = Contains(prompt, "升级") || Contains(prompt, "附魔")
                || Contains(prompt, "upgrade") || Contains(prompt, "enchant");

            if (!giveUp && !keep)
            {
                // The KIND is a second signal for the frames whose prompt is empty: a transform screen
                // always gives a card up, an upgrade screen never does.
                giveUp = kind.Contains("transform", StringComparison.OrdinalIgnoreCase);
                keep = kind.Contains("upgrade", StringComparison.OrdinalIgnoreCase)
                    || kind.Contains("enchant", StringComparison.OrdinalIgnoreCase);
            }

            if (!giveUp && !keep)
            {
                return false;
            }

            selection = new Selection(
                WantsLeastUseful: giveUp,
                CardIds: ReadCardIds(element),
                AlreadySelected: ReadSelectedIndices(element),
                SelectedCount: ReadCount(element, "selected") ?? ReadCount(element, "selected_count") ?? 0,
                Min: ReadCount(element, "min") ?? ReadCount(element, "min_select") ?? 0,
                Max: ReadCount(element, "max") ?? ReadCount(element, "max_select") ?? 0);
            return true;
        }
        catch (JsonException)
        {
            return false;
        }
    }

    /// <summary>The card id at each index, so the tier lookup uses the game's name, not a display line.</summary>
    private static IReadOnlyDictionary<int, string> ReadCardIds(JsonElement selection)
    {
        var ids = new Dictionary<int, string>();
        if (!selection.TryGetProperty("cards", out var cards) || cards.ValueKind != JsonValueKind.Array)
        {
            return ids;
        }

        foreach (var card in cards.EnumerateArray())
        {
            // The compact view names this field "i"; the raw payload names it "index". Reading only
            // "index" left every lookup empty, so every card scored as unknown and the "most useful"
            // pick fell back to list order -- which is how a Bash (tier 100) lost to a Defend (tier 30).
            if (card.ValueKind != JsonValueKind.Object
                || (!TryReadInt(card, "i", out var index) && !TryReadInt(card, "index", out index)))
            {
                continue;
            }

            if (ReadString(card, "card_id") is { Length: > 0 } cardId)
            {
                ids[index] = cardId;
            }
        }

        return ids;
    }

    /// <summary>The indices the frame marks as already picked, from either payload shape.</summary>
    private static IReadOnlySet<int> ReadSelectedIndices(JsonElement selection)
    {
        var picked = new HashSet<int>();
        if (!selection.TryGetProperty("cards", out var cards) || cards.ValueKind != JsonValueKind.Array)
        {
            return picked;
        }

        foreach (var card in cards.EnumerateArray())
        {
            if (card.ValueKind != JsonValueKind.Object
                || !card.TryGetProperty("selected", out var flag)
                || flag.ValueKind != JsonValueKind.True)
            {
                continue;
            }

            if (TryReadInt(card, "i", out var index) || TryReadInt(card, "index", out index))
            {
                picked.Add(index);
            }
        }

        return picked;
    }

    /// <summary>A count field under either name the two payload shapes use.</summary>
    private static int? ReadCount(JsonElement owner, string name) =>
        TryReadInt(owner, name, out var value) ? value : null;

    private static bool TryReadInt(JsonElement owner, string name, out int value)
    {
        value = 0;
        return owner.TryGetProperty(name, out var element)
            && element.ValueKind == JsonValueKind.Number
            && element.TryGetInt32(out value);
    }

    private static bool Contains(string text, string needle) =>
        text.Contains(needle, StringComparison.OrdinalIgnoreCase);

    private static string? ReadString(JsonElement owner, string name) =>
        owner.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;
}

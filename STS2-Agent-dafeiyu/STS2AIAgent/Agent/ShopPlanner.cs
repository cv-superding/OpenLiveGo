using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>
/// Decides what to do in a shop: open the shelf only when something on it is worth buying, then spend
/// the gold on the best value per coin.
/// </summary>
/// <remarks>
/// Measured on the 2026-12-03 run: the agent walked into a shop with 59 gold, was offered
/// <c>open_shop_inventory</c> among four options, and answered <c>proceed</c> at 0.30 confidence. It
/// bought nothing from a shop it had entered. A shop is not a screen to pass through -- the shelf has
/// to be opened before its stock even becomes selectable, and leaving without spending is giving up
/// the one place in the act that converts gold into power.
///
/// The first version of this planner then over-corrected into a loop, reported the same day: with the
/// shelf closed the frame offers <c>proceed</c> and <c>open_shop_inventory</c>, so it opened; with the
/// shelf open this build offers only <c>close_shop_inventory</c> (no <c>proceed</c>), so it closed;
/// closed again, it opened again -- six open/close pairs on a shop holding 27 gold against a cheapest
/// item of 38. The missing fact was the one the frame already publishes: the stock and its
/// <c>affordable</c> flags are visible while the shelf is shut. Opening is only correct when that
/// stock can actually be bought, and closing is the way back to <c>proceed</c>, never a reason to
/// re-open.
///
/// <para>
/// The rule is now one comparison, applied whether the shelf is open or shut: <b>is any offered
/// purchase worth more than it costs?</b> A card is priced with the same marginal-value score the
/// reward screen uses (<see cref="DeckPlanner.Value"/>), so a shop cannot buy a card the deck would
/// skip in a reward; the price is then weighed against that value. "Buy the first affordable card" was
/// the bug behind <see cref="ShopChoosesAnImprovementInsteadOfTheFirstCheapCard"/>: a 10g Strike is
/// affordable and worthless, and it crowded out a 45g card that actually improved the deck.
/// </para>
///
/// <para>
/// The card-removal service is priced as what it is -- one fewer bad card in every future shuffle --
/// and it is only offered for a card the deck wants gone. Its price is read from the frame, never
/// assumed: a 50g service is affordable with 60g and a 125g one is not, whatever the familiar 75g
/// says. Once the service is used it does not reopen the shelf, which is what ended the
/// open/close loop.
/// </para>
/// </remarks>
internal static class ShopPlanner
{
    /// <summary>The chosen shop action, or null when this frame is not a shop decision.</summary>
    internal readonly record struct Pick(JevOption? Chosen, string Reason);

    /// <summary>What a shop purchase is worth, before its price is considered.</summary>
    private const int WorthlessPurchase = 0;

    /// <summary>
    /// Value per gold below which a purchase is not worth the step. A card that improves the deck is
    /// worth taking at any sane shop price; a card that does not is worth taking only when it is nearly
    /// free, because the gold has a better use later.
    /// </summary>
    private const double ValuePerGoldFloor = 0.5;

    /// <summary>
    /// Returns the shop action this frame requires, or a null <c>Chosen</c> when it is not a shop.
    /// </summary>
    internal static Pick Choose(string snapshotJson, List<JevOption> options)
    {
        if (!TryReadShop(snapshotJson, out var shop))
        {
            return new Pick(null, "not a shop");
        }

        // A card purchase is judged against the deck, so the deck's marginal-value facts are read once
        // and reused for every card on the shelf. A frame with no readable deck is a shop whose stock
        // cannot be valued -- only the removal service and the purse remain decidable.
        var deck = ReadDeck(snapshotJson);
        var facts = DeckPlanner.Facts(deck);

        var buy = BestPurchase(shop, options, facts);
        if (buy != null)
        {
            return buy.Value;
        }

        var open = Find(options, "open_shop_inventory");
        var proceed = Find(options, "proceed");
        var close = Find(options, "close_shop_inventory");

        // The removal service is a purchase too, and it is priced from the frame's own number.
        if (shop.IsOpen && shop.Removal is { } removal && IsRemovable(removal, shop.Gold, deck))
        {
            var service = Find(options, "remove_card_at_shop");
            if (service != null)
            {
                return new Pick(service,
                    $"remove a dead card for {removal.Price}g: one fewer bad draw in every future shuffle");
            }
        }

        if (shop.IsOpen)
        {
            // Nothing worth its price is left on an open shelf. Closing it is the only route back to
            // `proceed` on this build, so closing is the exit -- re-opening it would be the loop.
            if (close != null)
            {
                return new Pick(close, "nothing worth its price is left in this shop");
            }

            return proceed != null
                ? new Pick(proceed, "nothing worth its price is left in this shop")
                : new Pick(null, "no shop action");
        }

        // The shelf is shut and the stock is already readable. Opening it is only worth a step when
        // something on it would actually be bought -- an affordable card the deck does not want is not
        // a reason to open, and neither is a service the purse cannot cover.
        var wantsSomething = HasSomethingWorthBuying(shop, facts, deck);
        if (open != null && wantsSomething)
        {
            return new Pick(open, "open the shelf: this shop has something worth its price");
        }

        if (proceed != null)
        {
            return new Pick(proceed, wantsSomething
                ? "the shelf cannot be opened; leave the shop"
                : "nothing in this shop is worth its price");
        }

        return new Pick(null, "no shop action");
    }

    /// <summary>What the frame says about the shelf, its stock, its removal service and the purse.</summary>
    private readonly record struct ShopView(
        bool IsOpen,
        int Gold,
        IReadOnlyList<ShopItem> Cards,
        IReadOnlyList<ShopItem> Relics,
        IReadOnlyList<ShopItem> Potions,
        RemovalView? Removal);

    /// <summary>One purchasable item: its id, its stated text and its price.</summary>
    private readonly record struct ShopItem(int Index, string Id, string Text, int? Price);

    /// <summary>The card-removal service: whether it is still unused, and what it costs.</summary>
    private readonly record struct RemovalView(int Price, bool Used);

    private static bool TryReadShop(string snapshotJson, out ShopView shop)
    {
        shop = default;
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
            if (state.ValueKind != JsonValueKind.Object)
            {
                return false;
            }

            var screen = ReadString(state, "screen");
            var isShopScreen = string.Equals(screen, "SHOP", StringComparison.OrdinalIgnoreCase);
            if (!state.TryGetProperty("shop", out var shelf) || shelf.ValueKind != JsonValueKind.Object)
            {
                // A shop screen with no shelf object is still a shop decision; it just has no stock
                // to weigh, so the safe answer is "not open, nothing to buy".
                shop = new ShopView(false, ReadGold(state), [], [], [], null);
                return isShopScreen;
            }

            var open = ReadBool(shelf, "open") || ReadBool(shelf, "is_open");
            shop = new ShopView(
                open,
                ReadGold(state),
                ReadItems(shelf, "cards", "card_id"),
                ReadItems(shelf, "relics", "relic_id"),
                ReadItems(shelf, "potions", "potion_id"),
                ReadRemoval(shelf));
            return true;
        }
        catch (JsonException)
        {
            return false;
        }
    }

    /// <summary>The gold in hand, from <c>run.gold</c>.</summary>
    private static int ReadGold(JsonElement state)
    {
        if (state.TryGetProperty("run", out var run) && run.ValueKind == JsonValueKind.Object
            && run.TryGetProperty("gold", out var gold) && gold.ValueKind == JsonValueKind.Number
            && gold.TryGetInt32(out var amount))
        {
            return amount;
        }

        return 0;
    }

    /// <summary>
    /// The items on one shelf list, keeping only what the executor would actually sell. A missing
    /// <c>affordable</c> flag is not "unaffordable": the price is the authority, so the item is priced
    /// against the purse instead of being assumed within it.
    /// </summary>
    private static List<ShopItem> ReadItems(JsonElement shelf, string list, string idField)
    {
        var items = new List<ShopItem>();
        if (!shelf.TryGetProperty(list, out var array) || array.ValueKind != JsonValueKind.Array)
        {
            return items;
        }

        foreach (var item in array.EnumerateArray())
        {
            if (item.ValueKind != JsonValueKind.Object
                || !item.TryGetProperty("i", out var indexElement)
                || !indexElement.TryGetInt32(out var index))
            {
                continue;
            }

            // Sold-out stock is not a purchase, and an explicit "not affordable" is the executor's own
            // refusal -- both are skipped here rather than weighed.
            if (!IsSellable(item))
            {
                continue;
            }

            var text = ReadString(item, "line") ?? ReadString(item, "text") ?? string.Empty;
            // A closed shelf publishes the price only in the display line ("血瓶 | 50g"), so the stated
            // number is the fallback before the item is treated as unpriced.
            var price = ReadPrice(item) ?? PriceFromLine(text);
            items.Add(new ShopItem(index, ReadString(item, idField) ?? string.Empty, text, price));
        }

        return items;
    }

    /// <summary>The removal service, when the frame publishes one.</summary>
    private static RemovalView? ReadRemoval(JsonElement shelf)
    {
        foreach (var field in new[] { "remove", "card_removal" })
        {
            if (!shelf.TryGetProperty(field, out var removal) || removal.ValueKind != JsonValueKind.Object)
            {
                continue;
            }

            var used = ReadBool(removal, "used") || ReadBool(removal, "is_used");
            var price = ReadPrice(removal);
            return new RemovalView(price ?? 0, used);
        }

        return null;
    }

    /// <summary>
    /// The price stated in a display line ("血瓶 | 50g" / "Strike | 45 gold"), or null when the line
    /// names none. A shut shelf states its prices this way rather than in a field.
    /// </summary>
    private static int? PriceFromLine(string line)
    {
        if (string.IsNullOrWhiteSpace(line))
        {
            return null;
        }

        var match = LinePrice.Match(line);
        return match.Success && int.TryParse(match.Groups["n"].Value, out var price) ? price : null;
    }

    private static readonly System.Text.RegularExpressions.Regex LinePrice = new(
        @"\|\s*(?<n>[0-9]+)\s*(?:g|gold|金币)",
        System.Text.RegularExpressions.RegexOptions.IgnoreCase
            | System.Text.RegularExpressions.RegexOptions.CultureInvariant);

    /// <summary>The item's price, or null when the frame states none.</summary>
    private static int? ReadPrice(JsonElement item)
    {
        foreach (var field in new[] { "price", "cost", "gold_cost" })
        {
            if (item.TryGetProperty(field, out var value) && value.ValueKind == JsonValueKind.Number
                && value.TryGetInt32(out var price))
            {
                return price;
            }
        }

        return null;
    }

    /// <summary>
    /// Whether the frame still sells this item: not sold out and not explicitly unaffordable. Absent
    /// flags keep the item, matching the enumerator's own <c>ReadBoolOrAbsent</c> rule.
    /// </summary>
    private static bool IsSellable(JsonElement item)
    {
        foreach (var flag in new[] { "affordable", "enough_gold" })
        {
            if (item.TryGetProperty(flag, out var value) && value.ValueKind == JsonValueKind.False)
            {
                return false;
            }
        }

        foreach (var flag in new[] { "stocked", "is_stocked", "available" })
        {
            if (item.TryGetProperty(flag, out var value) && value.ValueKind == JsonValueKind.False)
            {
                return false;
            }
        }

        return true;
    }

    /// <summary>
    /// Whether the removal service is worth opening for: unused, priced within the purse, and the deck
    /// has a card worth removing.
    /// </summary>
    private static bool IsRemovable(RemovalView removal, int gold, IReadOnlyList<string> deck)
    {
        if (removal.Used || removal.Price > gold)
        {
            return false;
        }

        return HasDeadCard(deck);
    }

    /// <summary>
    /// Whether the deck holds a card a removal would actually improve: a burden, or a starter the deck
    /// has outgrown. A deck of nothing but good cards has no reason to pay for removal.
    /// </summary>
    private static bool HasDeadCard(IReadOnlyList<string> deck)
    {
        foreach (var id in deck)
        {
            var card = CardLibrary.Lookup(id, string.Empty);
            if (card.Jobs.HasFlag(DeckPlanner.Job.Burden) || card.ReplacesStarter)
            {
                return true;
            }
        }

        return false;
    }

    /// <summary>
    /// The best affordable purchase on this shelf, or null when nothing is worth its price.
    /// </summary>
    /// <remarks>
    /// Relics and potions are ranked first because their value is not deck-dependent and does not
    /// dilute a draw; cards are then compared on the same marginal score the reward screen uses. A card
    /// is only bought when it would also be taken as a reward -- otherwise the gold is worth more than
    /// the slot.
    /// </remarks>
    private static Pick? BestPurchase(ShopView shop, List<JevOption> options, DeckPlanner.DeckFacts facts)
    {
        var relic = Find(options, "buy_relic");
        if (relic != null)
        {
            return new Pick(relic, "buy an affordable relic: it pays out every later fight");
        }

        var potion = Find(options, "buy_potion");
        if (potion != null)
        {
            return new Pick(potion, "buy an affordable potion");
        }

        // Only the cards this frame actually offers are candidates, and each is priced against the deck.
        var best = (Option: (JevOption?)null, Value: 0, Reason: string.Empty);
        foreach (var item in shop.Cards)
        {
            if (item.Price is not { } price || price > shop.Gold)
            {
                continue;
            }

            var option = options.FirstOrDefault(candidate =>
                string.Equals(candidate.Action, "buy_card", StringComparison.Ordinal)
                && candidate.OptionIndex == item.Index);
            if (option == null)
            {
                continue;
            }

            var card = CardLibrary.Lookup(item.Id, item.Text);
            var value = DeckPlanner.Value(card, item.Text, facts);
            if (value.Rejected || value.Score <= WorthlessPurchase)
            {
                continue;
            }

            // Value per gold, so a cheap card that does the same job beats an expensive one, and a card
            // the deck does not need cannot win just by being cheap.
            var ratio = price == 0 ? value.Score : (double)value.Score / price;
            if (ratio < ValuePerGoldFloor)
            {
                continue;
            }

            if (best.Option == null || ratio > best.Value)
            {
                best = (option, value.Score, $"{value.Reason}; {ratio:0.0} value per gold at {price}g");
            }
        }

        return best.Option != null ? new Pick(best.Option, best.Reason) : null;
    }

    /// <summary>
    /// Whether a shut shelf hides anything the run would actually buy. This is the same judgement as
    /// <see cref="BestPurchase"/>, asked about stock that is not selectable yet.
    /// </summary>
    private static bool HasSomethingWorthBuying(ShopView shop, DeckPlanner.DeckFacts facts, IReadOnlyList<string> deck)
    {
        foreach (var item in shop.Relics.Concat(shop.Potions))
        {
            if (WithinPurse(item, shop.Gold))
            {
                return true;
            }
        }

        foreach (var item in shop.Cards)
        {
            if (!WithinPurse(item, shop.Gold))
            {
                continue;
            }

            var card = CardLibrary.Lookup(item.Id, item.Text);
            var value = DeckPlanner.Value(card, item.Text, facts);
            if (value.Rejected || value.Score <= WorthlessPurchase)
            {
                continue;
            }

            var price = item.Price ?? 0;
            var ratio = price == 0 ? value.Score : (double)value.Score / price;
            if (ratio >= ValuePerGoldFloor)
            {
                return true;
            }
        }

        return shop.Removal is { } removal && IsRemovable(removal, shop.Gold, deck);
    }

    /// <summary>Whether an item is within the gold in hand. A frame with no price is not assumed buyable.</summary>
    private static bool WithinPurse(ShopItem item, int gold) => item.Price is { } price && price <= gold;

    /// <summary>The deck's card ids from the frame's <c>run.deck</c>.</summary>
    private static IReadOnlyList<string> ReadDeck(string snapshotJson)
    {
        try
        {
            using var document = JsonDocument.Parse(snapshotJson);
            var root = document.RootElement;
            var state = root.TryGetProperty("state", out var nested) && nested.ValueKind == JsonValueKind.Object
                ? nested
                : root;
            return state.TryGetProperty("run", out var run) && run.ValueKind == JsonValueKind.Object
                ? DeckPlanner.ReadDeck(run)
                : [];
        }
        catch (JsonException)
        {
            return [];
        }
    }

    private static JevOption? Find(List<JevOption> options, string action) =>
        options.FirstOrDefault(option => string.Equals(option.Action, action, StringComparison.Ordinal)
            || string.Equals(option.Id, action, StringComparison.Ordinal));

    private static bool ReadBool(JsonElement owner, string name) =>
        owner.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.True;

    private static string? ReadString(JsonElement owner, string name) =>
        owner.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;
}

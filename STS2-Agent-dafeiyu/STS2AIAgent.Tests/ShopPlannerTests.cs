using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// A shop must be spent, not walked through.
/// </summary>
/// <remarks>
/// Measured on the 2026-12-03 run: the agent entered a shop holding 59 gold, was offered
/// <c>open_shop_inventory</c> beside <c>proceed</c>, and answered <c>proceed</c> at 0.30 confidence.
/// The shelf was never opened and nothing was bought, so the one place in the act that turns gold
/// into power was forfeited for free.
/// </remarks>
internal static class ShopPlannerTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("ShopPlanner.OpensTheShelfBeforeLeaving", () => Task.Run(OpensTheShelfBeforeLeaving));
        yield return ("ShopPlanner.BuysTheRelicOverLeaving", () => Task.Run(BuysTheRelicOverLeaving));
        yield return ("ShopPlanner.ClosesAnEmptyOpenShelf", () => Task.Run(ClosesAnEmptyOpenShelf));
        yield return ("ShopPlanner.LeavesAnUnaffordableShopWithoutOpening", () => Task.Run(LeavesAnUnaffordableShopWithoutOpening));
        yield return ("ShopPlanner.DoesNotPingPong", () => Task.Run(DoesNotPingPong));
        yield return ("ShopPlanner.NotAShopAbstains", () => Task.Run(NotAShopAbstains));
    }

    /// <summary>
    /// While the shelf is still closed, opening it beats proceeding: the stock is not even selectable
    /// until it opens, so leaving first gives up every purchase.
    /// </summary>
    private static Task OpensTheShelfBeforeLeaving()
    {
        var pick = Choose(ClosedShop);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("open_shop_inventory", pick.Chosen!.Id);
        return Task.CompletedTask;
    }

    /// <summary>An open shelf with an affordable relic buys the relic instead of leaving.</summary>
    private static Task BuysTheRelicOverLeaving()
    {
        var pick = Choose(OpenShop);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("buy_relic", pick.Chosen!.Action);
        return Task.CompletedTask;
    }

    /// <summary>
    /// An open shelf with nothing affordable closes, and the close is the exit: the loop that was
    /// reported came from treating "closed" as "must open".
    /// </summary>
    private static Task ClosesAnEmptyOpenShelf()
    {
        var pick = Choose(EmptyShop);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("close_shop_inventory", pick.Chosen!.Id);
        return Task.CompletedTask;
    }

    /// <summary>
    /// The reported frame: 27 gold, cheapest item 38, shelf shut, both <c>proceed</c> and
    /// <c>open_shop_inventory</c> offered. The shop is a screen to walk past -- opening it would only
    /// lead back to closing it.
    /// </summary>
    private static Task LeavesAnUnaffordableShopWithoutOpening()
    {
        var pick = Choose(PoorClosedShop);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("proceed", pick.Chosen!.Id);
        return Task.CompletedTask;
    }

    /// <summary>
    /// Feeding each answer back into the next frame must terminate: six open/close pairs is the bug.
    /// </summary>
    private static Task DoesNotPingPong()
    {
        var actions = new List<string>();
        var frame = PoorClosedShop;
        for (var step = 0; step < 6; step++)
        {
            var pick = Choose(frame);
            if (pick.Chosen is not { } chosen)
            {
                break;
            }

            actions.Add(chosen.Action);
            frame = chosen.Action switch
            {
                "open_shop_inventory" => PoorOpenShop,
                "close_shop_inventory" => PoorClosedShop,
                "proceed" => PoorClosedShop,
                _ => frame
            };

            if (chosen.Action == "proceed")
            {
                break;
            }
        }

        Assert.Equal("proceed", actions.LastOrDefault() ?? string.Empty);
        return Task.CompletedTask;
    }

    /// <summary>A combat frame is not a shop and the planner must not answer for it.</summary>
    private static Task NotAShopAbstains()
    {
        var pick = Choose(Combat);

        Assert.Null(pick.Chosen);
        return Task.CompletedTask;
    }

    private static ShopPlanner.Pick Choose(string frame)
    {
        var options = JevOptionEnumerator.Enumerate(frame);
        return ShopPlanner.Choose(frame, options);
    }

    // The shop as it looked on 2026-12-03: shelf closed, 59 gold, and stock the purse covers. The
    // planner cannot buy yet -- nothing is selectable until the shelf opens -- but it can see that
    // opening is worth the step.
    private const string ClosedShop = """
        {"state":{"screen":"SHOP","run":{"hp":"33/80","floor":4,"gold":59},
          "shop":{"is_open":false,"can_open":true,"can_close":false,
            "cards":[{"i":0,"card_id":"ANGER","line":"愤怒 [0费]：造成6点伤害。 | 45g","affordable":true,"stocked":true}],
            "relics":[{"i":0,"relic_id":"BLOOD_VIAL","line":"血瓶 | 50g","affordable":true,"stocked":true}],
            "potions":[],"card_removal":null}},
         "available_actions":["proceed","open_shop_inventory","use_potion:0","discard_potion:0"]}
        """;

    // Shelf open with one affordable relic.
    private const string OpenShop = """
        {"state":{"screen":"SHOP","run":{"hp":"33/80","floor":4,"gold":59},
          "shop":{"is_open":true,"can_open":false,"can_close":true,
            "cards":[{"i":0,"card_id":"ANGER","line":"愤怒 [0费]：造成6点伤害。","price":45,"enough_gold":true,"is_stocked":true}],
            "relics":[{"i":0,"relic_id":"BLOOD_VIAL","line":"血瓶","price":50,"enough_gold":true,"is_stocked":true}],
            "potions":[],"card_removal":{"available":true,"enough_gold":true,"used":false,"price":75}}},
         "available_actions":["proceed","close_shop_inventory","buy_card","buy_relic","buy_potion"]}
        """;

    // Shelf open, everything sold out or unaffordable.
    private const string EmptyShop = """
        {"state":{"screen":"SHOP","run":{"hp":"33/80","floor":4,"gold":5},
          "shop":{"is_open":true,"can_open":false,"can_close":true,
            "cards":[],"relics":[],"potions":[],"card_removal":null}},
         "available_actions":["proceed","close_shop_inventory"]}
        """;

    // The reported loop, exactly: 27 gold, cheapest card 38, shelf shut. The stock and its
    // `affordable` flags are published even while the shelf is closed, which is what makes the loop
    // avoidable without remembering anything between frames.
    private const string PoorClosedShop = """
        {"state":{"screen":"SHOP","run":{"hp":"72/80","floor":5,"gold":27},
          "shop":{"open":false,"can_open":true,"can_close":false,
            "cards":[{"i":0,"card_id":"FORGOTTEN_RITUAL","line":"被遗忘的仪式 [1费] | 38g","affordable":false,"on_sale":true},
                     {"i":1,"card_id":"BREAKTHROUGH","line":"突破 [1费] | 49g","affordable":false,"on_sale":false}],
            "relics":[{"i":0,"relic_id":"BAG_OF_PREPARATION","line":"准备背包 [Common] | 170g","affordable":false,"stocked":true}],
            "potions":[{"i":0,"potion_id":"WEAK_POTION","line":"虚弱药水 | 50g","affordable":false,"stocked":true}],
            "remove":{"price":75,"affordable":false,"available":true,"used":false}}},
         "available_actions":["proceed","open_shop_inventory"]}
        """;

    // The same shop after opening: this build offers no `proceed` while the shelf stands open.
    private const string PoorOpenShop = """
        {"state":{"screen":"SHOP","run":{"hp":"72/80","floor":5,"gold":27},
          "shop":{"open":true,"can_open":false,"can_close":true,
            "cards":[{"i":0,"card_id":"FORGOTTEN_RITUAL","line":"被遗忘的仪式 [1费] | 38g","affordable":false,"on_sale":true}],
            "relics":[],"potions":[],
            "remove":{"price":75,"affordable":false,"available":true,"used":false}}},
         "available_actions":["close_shop_inventory"]}
        """;

    private const string Combat = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"60/80","block":0,"energy":3},
            "hand":[{"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[{"i":0,"hp":"20/30","block":0,"is_alive":true,"powers":[],
              "intents":[{"intent_type":"Attack","damage":6,"hits":1,"total_damage":6}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;
}

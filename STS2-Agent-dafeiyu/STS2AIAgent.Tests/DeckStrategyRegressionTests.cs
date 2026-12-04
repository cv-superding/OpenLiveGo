using System.Text.Json;
using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>Acquisition decisions must measure marginal value, not count starter jobs or free cards.</summary>
internal static class DeckStrategyRegressionTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return Test(nameof(StarterTenTakesTheOnlyTwinStrike), StarterTenTakesTheOnlyTwinStrike);
        yield return Test(nameof(OriginalStarterOffersPreferTwinStrikeToConditionalClash), OriginalStarterOffersPreferTwinStrikeToConditionalClash);
        yield return Test(nameof(BasicStrikeDoesNotOutrankReliableDamageImprovement), BasicStrikeDoesNotOutrankReliableDamageImprovement);
        yield return Test(nameof(BashVulnerableIsNotSustainedScaling), BashVulnerableIsNotSustainedScaling);
        yield return Test(nameof(AngerCopyWordingDoesNotCreateScaling), AngerCopyWordingDoesNotCreateScaling);
        yield return Test(nameof(RageProvidesTemporaryAttackBlockNotSustainedScaling), RageProvidesTemporaryAttackBlockNotSustainedScaling);
        yield return Test(nameof(UnsupportedExhaustEngineIsSkipped), UnsupportedExhaustEngineIsSkipped);
        yield return Test(nameof(ExhaustSupportMakesFeelNoPainWorthTaking), ExhaustSupportMakesFeelNoPainWorthTaking);
        yield return Test(nameof(ExhaustSupportMakesDarkEmbraceWorthTaking), ExhaustSupportMakesDarkEmbraceWorthTaking);
        yield return Test(nameof(UnsupportedHpLossEngineIsSkipped), UnsupportedHpLossEngineIsSkipped);
        yield return Test(nameof(HpLossSupportMakesRuptureWorthTaking), HpLossSupportMakesRuptureWorthTaking);
        yield return Test(nameof(EnergyCardsDoNotSatisfyMissingDraw), EnergyCardsDoNotSatisfyMissingDraw);
        yield return Test(nameof(DrawCardsDoNotSatisfyMissingEnergy), DrawCardsDoNotSatisfyMissingEnergy);
        yield return Test(nameof(FirstAreaAttackFillsADifferentRoleFromMoreSingleTargetDamage), FirstAreaAttackFillsADifferentRoleFromMoreSingleTargetDamage);
        yield return Test(nameof(LargeDeckCanStillTakeItsFirstDrawCard), LargeDeckCanStillTakeItsFirstDrawCard);
        yield return Test(nameof(FreeConditionalCardIsNotAnAutomaticAcquisition), FreeConditionalCardIsNotAnAutomaticAcquisition);
        yield return Test(nameof(FreeUnknownCardIsNotAnAutomaticAcquisition), FreeUnknownCardIsNotAnAutomaticAcquisition);
        yield return Test(nameof(OpenShopSkipsAnUnwantedCheapCard), OpenShopSkipsAnUnwantedCheapCard);
        yield return Test(nameof(ClosedShopDoesNotOpenForAnUnwantedCheapCard), ClosedShopDoesNotOpenForAnUnwantedCheapCard);
        yield return Test(nameof(ShopChoosesAnImprovementInsteadOfTheFirstCheapCard), ShopChoosesAnImprovementInsteadOfTheFirstCheapCard);
        yield return Test(nameof(RemovalOnlyShopRemovesThenLeavesWithoutReopening), RemovalOnlyShopRemovesThenLeavesWithoutReopening);
        yield return Test(nameof(RemovalBelowSeventyFiveUsesItsActualPrice), RemovalBelowSeventyFiveUsesItsActualPrice);
        yield return Test(nameof(RemovalAboveThePurseDoesNotOpenTheShop), RemovalAboveThePurseDoesNotOpenTheShop);
        yield return Test(nameof(ExhaustSelectionKeepsTheReliableAttackOverStrike), ExhaustSelectionKeepsTheReliableAttackOverStrike);
    }

    private static (string Name, Func<Task> Body) Test(string name, Action body) =>
        ($"DeckStrategy.{name}", () => Task.Run(body));

    // Exactly five Strikes, four Defends and Bash. Every reward serializes these ten cards into
    // state.run.deck; no test passes DeckPlanner.Choose a deck override to hide a frame-reader bug.
    private static readonly string[] StarterTen =
    [
        "STRIKE_IRONCLAD", "STRIKE_IRONCLAD", "STRIKE_IRONCLAD", "STRIKE_IRONCLAD", "STRIKE_IRONCLAD",
        "DEFEND_IRONCLAD", "DEFEND_IRONCLAD", "DEFEND_IRONCLAD", "DEFEND_IRONCLAD", "BASH"
    ];

    private static readonly string[] SaturatedDeck = Enumerable.Repeat("TWIN_STRIKE", 6)
        .Concat(Enumerable.Repeat("POMMEL_STRIKE", 4))
        .Concat(Enumerable.Repeat("SHRUG_IT_OFF", 6))
        .Concat(Enumerable.Repeat("BATTLE_TRANCE", 2))
        .Concat(Enumerable.Repeat("INFLAME", 2))
        .Concat(Enumerable.Repeat("IRON_WAVE", 4)).ToArray();

    private const string TwinStrike = "双重打击 [1费]：造成5点伤害两次。";
    private const string Strike = "打击 [1费]：造成6点伤害。";
    private const string FeelNoPain = "无惧疼痛 [1费]：每当一张牌被消耗时，获得3点格挡。";
    private const string DarkEmbrace = "黑暗之拥 [2费]：每当一张牌被消耗时，抽1张牌。";
    private const string Rupture = "撕裂 [1费]：每当你在你的回合因卡牌失去生命值时，获得1点力量。";

    private static void StarterTenTakesTheOnlyTwinStrike()
    {
        var frame = Reward([Offer(0, "TWIN_STRIKE", TwinStrike)]);
        var options = JevOptionEnumerator.Enumerate(frame);
        Assert.True(options.Any(option => option.Action == "skip_reward_cards"));
        var pick = DeckPlanner.Choose(frame, options);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("choose_reward_card:0", pick.Chosen!.Id, pick.Reason);
        Assert.Equal("choose_reward_card", pick.Chosen.Action);
    }

    private static void OriginalStarterOffersPreferTwinStrikeToConditionalClash()
    {
        // The snapshot explicitly restricts this Clash. The catalogue's Event Clash only states
        // 14 damage; this fixture does not assume that every card named Clash has that restriction.
        ExpectReward("choose_reward_card:1", Reward([
            Offer(0, "TRUE_GRIT", "坚毅 [1费]：获得7点格挡。 消耗1张牌。"),
            Offer(1, "TWIN_STRIKE", TwinStrike),
            Offer(2, "CLASH", "交锋 [0费]：只能在你手牌中没有防御牌时打出。")
        ]));
    }

    private static void BasicStrikeDoesNotOutrankReliableDamageImprovement() =>
        ExpectReward("choose_reward_card:1", Reward([
            Offer(0, "STRIKE_IRONCLAD", Strike), Offer(1, "TWIN_STRIKE", TwinStrike)
        ]));

    private static void BashVulnerableIsNotSustainedScaling()
    {
        var bash = CardLibrary.Lookup("BASH", "痛击 [2费]：造成8点伤害。 给予2层易伤。");
        Assert.True(bash.Jobs.HasFlag(DeckPlanner.Job.Damage));
        Assert.False(bash.Jobs.HasFlag(DeckPlanner.Job.Keystone),
            "immediate Vulnerable must not satisfy the deck's sustained-scaling role");
    }

    private static void AngerCopyWordingDoesNotCreateScaling()
    {
        foreach (var text in new[]
        {
            "", "Anger [0]: Deal 6 damage; Add a generated card to your discard pile",
            "Anger [0]: Deal 6 damage. Add a copy of this card to your discard pile.",
            "愤怒 [0费]：造成6点伤害。 将一张愤怒放入弃牌堆。",
            "愤怒 [0费]：造成6点伤害。 将这张牌的一张复制放入弃牌堆。"
        })
        {
            var anger = CardLibrary.Lookup("ANGER", text);
            Assert.Equal(DeckPlanner.Job.Damage, anger.Jobs,
                $"self-copy wording must not invent a scaling role: {text}");
        }
    }

    private static void RageProvidesTemporaryAttackBlockNotSustainedScaling()
    {
        // RagePower triggers AfterCardPlayed and removes itself AfterTurnEnd in powers.md.
        var rage = CardLibrary.Lookup("RAGE", string.Empty);
        Assert.True(rage.Jobs.HasFlag(DeckPlanner.Job.Block),
            "the catalogue's named Rage effect must retain its temporary defensive role");
        Assert.False(rage.Jobs.HasFlag(DeckPlanner.Job.Keystone));
    }

    private static void UnsupportedExhaustEngineIsSkipped() =>
        ExpectSkip(Reward([Offer(0, "FEEL_NO_PAIN", FeelNoPain)]));

    private static void ExhaustSupportMakesFeelNoPainWorthTaking() =>
        ExpectReward("choose_reward_card:0", Reward([Offer(0, "FEEL_NO_PAIN", FeelNoPain)],
            WithStarter("BURNING_PACT", "TRUE_GRIT", "SECOND_WIND", "IMPERVIOUS"), floor: 7));

    private static void ExhaustSupportMakesDarkEmbraceWorthTaking() =>
        ExpectReward("choose_reward_card:0", Reward([Offer(0, "DARK_EMBRACE", DarkEmbrace)],
            WithStarter("BURNING_PACT", "TRUE_GRIT", "SECOND_WIND", "IMPERVIOUS", "FEEL_NO_PAIN"), floor: 9));

    private static void UnsupportedHpLossEngineIsSkipped() =>
        ExpectSkip(Reward([Offer(0, "RUPTURE", Rupture)]));

    private static void HpLossSupportMakesRuptureWorthTaking() =>
        ExpectReward("choose_reward_card:0", Reward([Offer(0, "RUPTURE", Rupture)],
            WithStarter("HEMOKINESIS", "HEMOKINESIS", "BREAKTHROUGH", "OFFERING"), floor: 8));

    private static void EnergyCardsDoNotSatisfyMissingDraw() =>
        ExpectReward("choose_reward_card:0", Reward([
            Offer(0, "BATTLE_TRANCE", "战斗专注 [0费]：抽3张牌。 获得1层无法抽牌。")
        ], WithStarter("BLOODLETTING", "BLOODLETTING"), floor: 6));

    private static void DrawCardsDoNotSatisfyMissingEnergy() =>
        ExpectReward("choose_reward_card:0", Reward([
            Offer(0, "BLOODLETTING", "放血 [0费]：失去3点生命。 获得2点能量。")
        ], WithStarter("BLUDGEON", "BLUDGEON", "BLUDGEON", "BLUDGEON", "BLUDGEON",
            "BATTLE_TRANCE", "BATTLE_TRANCE"), floor: 12));

    private static void FirstAreaAttackFillsADifferentRoleFromMoreSingleTargetDamage() =>
        ExpectReward("choose_reward_card:1", Reward([
            Offer(0, "TWIN_STRIKE", TwinStrike),
            Offer(1, "BREAKTHROUGH", "突破 [1费]：失去1点生命。 对所有敌人造成9点伤害。")
        ], WithStarter("TWIN_STRIKE", "HEADBUTT", "POMMEL_STRIKE", "SHRUG_IT_OFF", "BATTLE_TRANCE", "INFLAME"), floor: 7));

    private static void LargeDeckCanStillTakeItsFirstDrawCard()
    {
        var noDraw = Enumerable.Repeat("TWIN_STRIKE", 18)
            .Concat(Enumerable.Repeat("DEFEND_IRONCLAD", 14))
            .Concat(Enumerable.Repeat("INFLAME", 4)).ToArray();
        ExpectReward("choose_reward_card:0", Reward([
            Offer(0, "BATTLE_TRANCE", "战斗专注 [0费]：抽3张牌。 获得1层无法抽牌。")
        ], noDraw, floor: 24, act: 2));
    }

    private static void FreeConditionalCardIsNotAnAutomaticAcquisition() =>
        ExpectSkip(Reward([
            Offer(0, "CLASH", "交锋 [0费]：造成14点伤害。 只能在手牌中没有技能牌和能力牌时打出。")
        ], SaturatedDeck, floor: 24, act: 2));

    private static void FreeUnknownCardIsNotAnAutomaticAcquisition() =>
        ExpectSkip(Reward([Offer(0, "UNREADABLE_REWARD", "Unidentified [0]")], SaturatedDeck, floor: 24, act: 2));

    private static void OpenShopSkipsAnUnwantedCheapCard()
    {
        var frame = Shop(true, SaturatedDeck, 100, [Stock(0, "STRIKE_IRONCLAD", Strike, 10)], null);
        ExpectShop("close_shop_inventory", frame);
    }

    private static void ClosedShopDoesNotOpenForAnUnwantedCheapCard()
    {
        var frame = Shop(false, SaturatedDeck, 100, [Stock(0, "STRIKE_IRONCLAD", Strike, 10)], null);
        ExpectShop("proceed", frame);
    }

    private static void ShopChoosesAnImprovementInsteadOfTheFirstCheapCard()
    {
        var frame = Shop(true, StarterTen, 60, [
            Stock(0, "STRIKE_IRONCLAD", Strike, 10),
            Stock(1, "POMMEL_STRIKE", "剑柄打击 [1费]：造成9点伤害。 抽1张牌。", 45)
        ], null);
        ExpectShop("buy_card:1", frame);
    }

    private static void RemovalOnlyShopRemovesThenLeavesWithoutReopening()
    {
        var deck = WithStarter("INJURY");
        var isOpen = false;
        var used = false;
        var gold = 80;
        var actions = new List<string>();
        for (var step = 0; step < 6; step++)
        {
            var frame = Shop(isOpen, deck, gold, [], Removal(75, used));
            var pick = ShopPlanner.Choose(frame, JevOptionEnumerator.Enumerate(frame));
            Assert.NotNull(pick.Chosen);
            actions.Add(pick.Chosen!.Action);
            switch (pick.Chosen.Action)
            {
                case "open_shop_inventory": isOpen = true; break;
                case "remove_card_at_shop": used = true; gold -= 75; deck = StarterTen; break;
                case "close_shop_inventory": isOpen = false; break;
                case "proceed":
                    Assert.Equal("open_shop_inventory,remove_card_at_shop,close_shop_inventory,proceed",
                        string.Join(",", actions));
                    return;
                default: throw new Exception($"unexpected removal-only shop action: {pick.Chosen.Action}");
            }
        }

        Assert.True(false, $"removal-only shop repeated instead of leaving: {string.Join(",", actions)}");
    }

    private static void RemovalBelowSeventyFiveUsesItsActualPrice()
    {
        // No guessed 75g default: an available 50g service is affordable with 60g.
        var frame = Shop(true, WithStarter("INJURY"), 60, [], Removal(50));
        ExpectShop("remove_card_at_shop", frame);
    }

    private static void RemovalAboveThePurseDoesNotOpenTheShop()
    {
        // Availability means stocked, not affordable. The actual price is authoritative when the
        // optional affordability flag is absent; assuming the familiar 75g would incorrectly open.
        var frame = Shop(false, WithStarter("INJURY"), 100, [], Removal(125));
        ExpectShop("proceed", frame);
    }

    private static void ExhaustSelectionKeepsTheReliableAttackOverStrike()
    {
        var frame = JsonSerializer.Serialize(new
        {
            state = new
            {
                screen = "COMBAT",
                selection = new
                {
                    kind = "combat_hand_select", prompt = "选择1张牌来消耗。", min = 1, max = 1,
                    selected = 0, confirm = false,
                    cards = new[] { Offer(0, "TWIN_STRIKE", TwinStrike), Offer(1, "STRIKE_IRONCLAD", Strike) }
                }
            },
            available_actions = new[] { "select_deck_card" }
        });
        var pick = SelectionPlanner.Choose(frame, JevOptionEnumerator.Enumerate(frame));
        Assert.NotNull(pick.Chosen);
        Assert.Equal("select_deck_card:1", pick.Chosen!.Id, pick.Reason);
        Assert.Equal(1, pick.Chosen.OptionIndex);
    }

    private static void ExpectReward(string expectedId, string frame)
    {
        var options = JevOptionEnumerator.Enumerate(frame);
        var pick = DeckPlanner.Choose(frame, options);
        Assert.NotNull(pick.Chosen);
        Assert.Equal(expectedId, pick.Chosen!.Id, pick.Reason);
        Assert.True(options.Contains(pick.Chosen), "the chosen reward must be a live executable option");
    }

    private static void ExpectSkip(string frame)
    {
        var options = JevOptionEnumerator.Enumerate(frame);
        var pick = DeckPlanner.Choose(frame, options);
        Assert.NotNull(pick.Chosen);
        Assert.Equal("skip_reward_cards", pick.Chosen!.Action, pick.Reason);
        Assert.True(options.Contains(pick.Chosen));
    }

    private static void ExpectShop(string expectedId, string frame)
    {
        var options = JevOptionEnumerator.Enumerate(frame);
        var pick = ShopPlanner.Choose(frame, options);
        Assert.NotNull(pick.Chosen);
        Assert.Equal(expectedId, pick.Chosen!.Id, pick.Reason);
        Assert.True(options.Contains(pick.Chosen), "the chosen shop action must be a live executable option");
    }

    private static string[] WithStarter(params string[] cards) => StarterTen.Concat(cards).ToArray();

    private static object Offer(int index, string id, string line) => new { i = index, card_id = id, line };

    private static object Stock(int index, string id, string line, int price) =>
        new { i = index, card_id = id, line = $"{line} | {price}g", price, affordable = true, stocked = true };

    private static object Removal(int price, bool used = false) => new { price, available = true, used };

    private static object Run(string[] deck, int floor, int act, int gold) => new
    {
        hp = "70/80", floor, act_id = (act - 1).ToString(), gold, max_energy = 3,
        relics = new[] { "燃烧之血" }, relic_ids = new[] { "BURNING_BLOOD" }, relic_stacks = new[] { 1 },
        deck = deck.Select(id => new { card_id = id }).ToArray()
    };

    private static string Reward(object[] cards, string[]? deck = null, int floor = 2, int act = 1) =>
        JsonSerializer.Serialize(new
        {
            state = new
            {
                screen = "REWARD", run = Run(deck ?? StarterTen, floor, act, 80),
                reward = new
                {
                    pending_card_choice = true, can_proceed = false, rewards = Array.Empty<object>(), cards,
                    alternatives = new[] { new { i = 0, line = "跳过" } }
                }
            },
            available_actions = new[] { "choose_reward_card", "skip_reward_cards" }
        });

    private static string Shop(bool open, string[] deck, int gold, object[] cards, object? removal)
    {
        var actions = new List<string> { open ? "close_shop_inventory" : "proceed" };
        if (open)
        {
            if (cards.Length > 0) actions.Add("buy_card");
            // Mirror the real boundary: the service action is offered only for a live, unused,
            // affordable service. The closed-shop planner must independently price visible stock.
            if (removal != null)
            {
                var payload = JsonSerializer.SerializeToElement(removal);
                if (!payload.GetProperty("used").GetBoolean() && payload.GetProperty("price").GetInt32() <= gold)
                    actions.Add("remove_card_at_shop");
            }
        }
        else actions.Add("open_shop_inventory");

        return JsonSerializer.Serialize(new
        {
            state = new
            {
                screen = "SHOP", run = Run(deck, 8, 1, gold),
                shop = new
                {
                    open, can_open = !open, can_close = open, cards,
                    relics = Array.Empty<object>(), potions = Array.Empty<object>(), remove = removal
                }
            },
            available_actions = actions.ToArray()
        });
    }
}

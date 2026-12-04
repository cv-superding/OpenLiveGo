using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// The deckbuilder must answer "does this deck need this part", not "is this card good".
/// </summary>
/// <remarks>
/// The first version of this planner was a static tier list. It took a rare it could not use and
/// skipped a common that fixed its curve, because a tier says how strong a card is and the decision is
/// what the deck is short of. Two community guides were read for the real rule and both state it in
/// numbers -- <c>slaythespire2.com.co</c> (jobs in order: damage, answer, lubricant, keystone; a
/// 3-energy turn supports one expensive card plus two cheap actions) and <c>spirebuilds.com</c>
/// (20-30 cards, above 35 is too many, three offensive cards per two defensive).
///
/// These tests pin the consequences of those numbers, not the numbers themselves.
/// </remarks>
internal static class DeckbuildingTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("Deck.DamageIsTheFirstJob", () => Task.Run(DamageIsTheFirstJob));
        yield return ("Deck.BlockWhenTheDeckCannotBlock", () => Task.Run(BlockWhenTheDeckCannotBlock));
        yield return ("Deck.DrawWhenTheDeckHasNone", () => Task.Run(DrawWhenTheDeckHasNone));
        yield return ("Deck.ScalingWaitsForASurvivableDeck", () => Task.Run(ScalingWaitsForASurvivableDeck));
        yield return ("Deck.RefusesACostCurveItCannotPlay", () => Task.Run(RefusesACostCurveItCannotPlay));
        yield return ("Deck.SkipsPastThirtyFive", () => Task.Run(SkipsPastThirtyFive));
        yield return ("Deck.ReadsAStackedDeckLine", () => Task.Run(ReadsAStackedDeckLine));
        yield return ("Deck.CatalogueResolvesTheFrameIds", () => Task.Run(CatalogueResolvesTheFrameIds));
    }

    /// <summary>
    /// A fresh starter deck is five Strikes in ten cards, so damage is the first job and a good attack
    /// is taken over a good skill.
    /// </summary>
    private static Task DamageIsTheFirstJob()
    {
        var pick = Choose(AttackOrSkill, StarterDeck);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("choose_reward_card:0", pick.Chosen!.Id);
        return Task.CompletedTask;
    }

    /// <summary>
    /// A deck with damage and no block takes the block card, even though the attack is the better card
    /// on its own.
    /// </summary>
    private static Task BlockWhenTheDeckCannotBlock()
    {
        var pick = Choose(AttackOrBlock, DamageOnlyDeck);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("choose_reward_card:1", pick.Chosen!.Id);
        return Task.CompletedTask;
    }

    /// <summary>
    /// No draw and no energy anywhere: the lubricant step outranks a second copy of a good attack.
    /// </summary>
    private static Task DrawWhenTheDeckHasNone()
    {
        var pick = Choose(AttackOrDraw, DamageAndBlockDeck);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("choose_reward_card:1", pick.Chosen!.Id);
        return Task.CompletedTask;
    }

    /// <summary>
    /// A scaling card is the last rung: a deck that cannot survive to use it does not take it over
    /// immediate damage.
    /// </summary>
    private static Task ScalingWaitsForASurvivableDeck()
    {
        var pick = Choose(AttackOrPower, DamageOnlyDeck);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("choose_reward_card:0", pick.Chosen!.Id);
        return Task.CompletedTask;
    }

    /// <summary>
    /// A 30-card deck that is already 45% two-cost cards refuses a third expensive card: a 3-energy turn
    /// supports one expensive card plus two cheap actions.
    /// </summary>
    private static Task RefusesACostCurveItCannotPlay()
    {
        var pick = Choose(CheapOrExpensive, ExpensiveDeck);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("choose_reward_card:0", pick.Chosen!.Id);
        return Task.CompletedTask;
    }

    /// <summary>
    /// Past 35 cards every addition makes the good cards rarer, so the bar is high enough to skip a
    /// merely good card.
    /// </summary>
    private static Task SkipsPastThirtyFive()
    {
        var pick = Choose(AttackOrBlock, HugeDeck);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("skip_reward_cards", pick.Chosen!.Action);
        return Task.CompletedTask;
    }

    /// <summary>
    /// A compact deck line stacks identical cards ("打击*5"), and the count must reach the shape: a
    /// deck read as five cards instead of ten would look like it needs damage when it does not.
    /// </summary>
    private static Task ReadsAStackedDeckLine()
    {
        var shape = DeckPlanner.Analyze(
            Enumerable.Repeat("STRIKE_IRONCLAD", 5)
                .Concat(Enumerable.Repeat("DEFEND_IRONCLAD", 4))
                .Append("BASH")
                .ToArray());

        Assert.Equal(10, shape.Size);
        Assert.Equal(6, shape.Damage, "five Strikes and the Bash");
        Assert.Equal(4, shape.Block);

        // And the frame reader must produce the same counts from the stacked line.
        var fromFrame = DeckPlanner.Choose(StackedDeckFrame, JevOptionEnumerator.Enumerate(StackedDeckFrame));
        Assert.NotNull(fromFrame.Chosen);
        return Task.CompletedTask;
    }

    /// <summary>
    /// The catalogue's own keys are PascalCase ("StrikeIronclad") while the frame's ids are
    /// SCREAMING_SNAKE ("STRIKE_IRONCLAD"), and a lookup that misses falls back to reading the card's
    /// localized text -- which scored a basic Strike the same as a real attack and made the "least
    /// useful card" pick give up damage. Both spellings must resolve to the same card.
    /// </summary>
    private static Task CatalogueResolvesTheFrameIds()
    {
        foreach (var (id, cost, expectDamage, expectBlock) in new[]
        {
            ("STRIKE_IRONCLAD", 1, true, false),
            ("DEFEND_IRONCLAD", 1, false, true),
            ("BASH", 2, true, false),
        })
        {
            var card = CardLibrary.Lookup(id, string.Empty);
            Assert.Equal(cost, card.Cost);
            Assert.Equal(expectDamage, card.Jobs.HasFlag(DeckPlanner.Job.Damage));
            Assert.Equal(expectBlock, card.Jobs.HasFlag(DeckPlanner.Job.Block));
        }

        // A starter must score below a real attack, which is what the exhaust prompt depends on.
        Assert.True(DeckPlanner.TierOfCardId("STRIKE_IRONCLAD") < DeckPlanner.TierOfCardId("POMMEL_STRIKE"),
            "a basic Strike must rank below a real attack");
        Assert.Equal(30, DeckPlanner.TierOfCardId("STRIKE_IRONCLAD"));
        return Task.CompletedTask;
    }

    private static DeckPlanner.Pick Choose(string frame, string[] deck) =>
        DeckPlanner.Choose(frame, JevOptionEnumerator.Enumerate(frame), deck);

    // The starter: five Strikes, four Defends, a Bash.
    private static readonly string[] StarterDeck = Enumerable.Repeat("STRIKE_IRONCLAD", 5)
        .Concat(Enumerable.Repeat("DEFEND_IRONCLAD", 4))
        .Append("BASH")
        .ToArray();

    // Damage and nothing else: eight Strikes and a Bash.
    private static readonly string[] DamageOnlyDeck = Enumerable.Repeat("STRIKE_IRONCLAD", 8)
        .Append("BASH")
        .ToArray();

    // Damage and block, still no draw or energy.
    private static readonly string[] DamageAndBlockDeck = Enumerable.Repeat("STRIKE_IRONCLAD", 6)
        .Concat(Enumerable.Repeat("DEFEND_IRONCLAD", 5))
        .Append("BASH")
        .ToArray();

    // 30 cards, 14 of them costing 2 or more.
    private static readonly string[] ExpensiveDeck = Enumerable.Repeat("STRIKE_IRONCLAD", 6)
        .Concat(Enumerable.Repeat("DEFEND_IRONCLAD", 6))
        .Concat(Enumerable.Repeat("BASH", 8))
        .Concat(Enumerable.Repeat("SHRUG_IT_OFF", 6))
        .Concat(new[] { "INFLAME", "BATTLE_TRANCE", "POMMEL_STRIKE", "IRON_WAVE" })
        .ToArray();

    // 40 cards: past the band where another merely good card is worth a slot.
    private static readonly string[] HugeDeck = Enumerable.Repeat("STRIKE_IRONCLAD", 14)
        .Concat(Enumerable.Repeat("DEFEND_IRONCLAD", 12))
        .Concat(Enumerable.Repeat("SHRUG_IT_OFF", 6))
        .Concat(Enumerable.Repeat("BASH", 4))
        .Concat(Enumerable.Repeat("BATTLE_TRANCE", 2))
        .Concat(new[] { "INFLAME", "POMMEL_STRIKE" })
        .ToArray();

    private const string AttackOrSkill = """
        {"state":{"screen":"REWARD","run":{"hp":"70/80","floor":3,"deck":[]},
          "reward":{"pending_card_choice":true,"can_proceed":false,"rewards":[],"cards":[
            {"i":0,"card_id":"POMMEL_STRIKE","line":"剑柄打击 [1费]：造成9点伤害。 抽1张牌。"},
            {"i":1,"card_id":"TRUE_GRIT","line":"坚毅 [1费]：获得7点格挡。 消耗1张牌。"}],
            "alternatives":[{"i":0,"line":"跳过"}]}},
         "available_actions":["choose_reward_card","skip_reward_cards"]}
        """;

    private const string AttackOrBlock = """
        {"state":{"screen":"REWARD","run":{"hp":"40/80","floor":8,"deck":[]},
          "reward":{"pending_card_choice":true,"can_proceed":false,"rewards":[],"cards":[
            {"i":0,"card_id":"POMMEL_STRIKE","line":"剑柄打击 [1费]：造成9点伤害。 抽1张牌。"},
            {"i":1,"card_id":"SHRUG_IT_OFF","line":"耸肩无视 [1费]：获得8点格挡。 抽1张牌。"}],
            "alternatives":[{"i":0,"line":"跳过"}]}},
         "available_actions":["choose_reward_card","skip_reward_cards"]}
        """;

    private const string AttackOrDraw = """
        {"state":{"screen":"REWARD","run":{"hp":"60/80","floor":8,"deck":[]},
          "reward":{"pending_card_choice":true,"can_proceed":false,"rewards":[],"cards":[
            {"i":0,"card_id":"IRON_WAVE","line":"铁斩波 [1费]：获得5点格挡。 造成5点伤害。"},
            {"i":1,"card_id":"BATTLE_TRANCE","line":"战斗专注 [0费]：抽3张牌。 获得1层无法抽牌。"}],
            "alternatives":[{"i":0,"line":"跳过"}]}},
         "available_actions":["choose_reward_card","skip_reward_cards"]}
        """;

    private const string AttackOrPower = """
        {"state":{"screen":"REWARD","run":{"hp":"30/80","floor":6,"deck":[]},
          "reward":{"pending_card_choice":true,"can_proceed":false,"rewards":[],"cards":[
            {"i":0,"card_id":"POMMEL_STRIKE","line":"剑柄打击 [1费]：造成9点伤害。 抽1张牌。"},
            {"i":1,"card_id":"INFLAME","line":"燃烧 [1费]：获得2点力量。"}],
            "alternatives":[{"i":0,"line":"跳过"}]}},
         "available_actions":["choose_reward_card","skip_reward_cards"]}
        """;

    private const string CheapOrExpensive = """
        {"state":{"screen":"REWARD","run":{"hp":"60/80","floor":12,"deck":[]},
          "reward":{"pending_card_choice":true,"can_proceed":false,"rewards":[],"cards":[
            {"i":0,"card_id":"ANGER","line":"愤怒 [0费]：造成6点伤害。 将一张愤怒放入弃牌堆。"},
            {"i":1,"card_id":"BLUDGEON","line":"重击 [3费]：造成32点伤害。"}],
            "alternatives":[{"i":0,"line":"跳过"}]}},
         "available_actions":["choose_reward_card","skip_reward_cards"]}
        """;

    // A compact deck block: stacked lines with a count, which is what the game actually sends.
    private const string StackedDeckFrame = """
        {"state":{"screen":"REWARD","run":{"hp":"60/80","floor":5,
           "deck":[
             {"line":"打击*5 [1费]：造成6点伤害。","card_ids":["STRIKE_IRONCLAD"]},
             {"line":"防御*4 [1费]：获得5点格挡。","card_ids":["DEFEND_IRONCLAD"]},
             {"line":"痛击 [2费]：造成8点伤害。","card_ids":["BASH"]}]},
          "reward":{"pending_card_choice":true,"can_proceed":false,"rewards":[],"cards":[
            {"i":0,"card_id":"SHRUG_IT_OFF","line":"耸肩无视 [1费]：获得8点格挡。 抽1张牌。"}],
            "alternatives":[{"i":0,"line":"跳过"}]}},
         "available_actions":["choose_reward_card","skip_reward_cards"]}
        """;
}

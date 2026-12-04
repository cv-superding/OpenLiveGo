using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// A card reward must become a deck decision, not a model call and not a skipped screen.
/// </summary>
/// <remarks>
/// The 2026-12-03 run stalled on the reward screen with three cards offered: the frame carried
/// <c>choose_reward_card</c> with <c>pending_card_choice: true</c> and <c>can_proceed: false</c>, the
/// enumerator only knew <c>resolve_rewards</c>, and the loop picked
/// <c>collect_rewards_and_proceed</c> three times without the state moving before stopping itself.
/// A run that never adds a card never scales, which is why it died on floor 1.
///
/// Ported from <c>dbyrne/ClawTheSpire</c> <c>deterministic_advisor.py</c> (<c>decide_card_reward</c>):
/// tier, deck shape, and a skip threshold that rises with deck size.
/// </remarks>
internal static class DeckPlannerTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("DeckPlanner.PicksTheStrongCard", () => Task.Run(PicksTheStrongCard));
        yield return ("DeckPlanner.SkipsWeakOffersWhenBloated", () => Task.Run(SkipsWeakOffersWhenBloated));
        yield return ("DeckPlanner.TakesBlockWhenDeckHasNone", () => Task.Run(TakesBlockWhenDeckHasNone));
        yield return ("DeckPlanner.NotARewardAbstains", () => Task.Run(NotARewardAbstains));
        yield return ("DeckPlanner.RewardOffersAreEnumerated", () => Task.Run(RewardOffersAreEnumerated));
        yield return ("DeckPlanner.UndealtRewardIsNotSkippable", () => Task.Run(UndealtRewardIsNotSkippable));
        yield return ("DeckPlanner.TakesTheRareAttack", () => Task.Run(TakesTheRareAttack));
        yield return ("DeckPlanner.SkipUsesTheActionThatConsumesTheReward", () => Task.Run(SkipUsesTheActionThatConsumesTheReward));
        yield return ("DeckPlanner.TakesAGoodAttackOnAStarterDeck", () => Task.Run(TakesAGoodAttackOnAStarterDeck));
    }

    /// <summary>
    /// A starter deck must take a real attack: a starting deck is not already saturated in damage.
    /// </summary>
    /// <remarks>
    /// Measured live on 2026-12-03 (run SQ6HM5ESHNZG): a 10-card starter deck was offered TWIN_STRIKE,
    /// scored it 15 -- the saturated band, because six Strikes make the plain damage share 60% -- and
    /// declined it at a 30-point threshold. The deck never grew past its starters, every combat ended
    /// with the whole hand played, and the run died on floor 6. Saturation is a claim about what a deck
    /// was built from; a starter set was built from nothing, so the picked-cards share applies instead.
    /// </remarks>
    private static Task TakesAGoodAttackOnAStarterDeck()
    {
        var starter = Enumerable.Repeat("STRIKE_IRONCLAD", 5)
            .Concat(Enumerable.Repeat("DEFEND_IRONCLAD", 4))
            .Append("BASH")
            .ToArray();
        var plan = Choose(StarterDeckAttackReward, smallDeck: true, deck: starter);

        // Either damage card is a correct answer here; what must not happen is the skip. TWIN_STRIKE
        // and Clash are both Job.Damage in the catalogue, and Clash is 0-cost, so the planner may
        // prefer either. The contract under test is that a starter deck keeps taking attacks.
        Assert.NotNull(plan.Chosen);
        Assert.True(plan.Chosen!.Action == "choose_reward_card",
            $"a starter deck must take a damage card, not {plan.Chosen.Action} ({plan.Reason})");
        Assert.True(plan.Chosen.Id is "choose_reward_card:1" or "choose_reward_card:2",
            $"expected one of the damage cards, got {plan.Chosen.Id}");
        return Task.CompletedTask;
    }

    // TWIN_STRIKE (2x5 damage) against a mediocre skill, offered to a 10-card starter deck.
    private const string StarterDeckAttackReward = """
        {"state":{"screen":"REWARD","run":{"hp":"70/80","floor":2,"deck":[]},
          "reward":{"pending_card_choice":true,"can_proceed":false,"rewards":[],"cards":[
            {"i":0,"card_id":"TRUE_GRIT","line":"坚毅 [1费]：获得7点格挡。 消耗1张牌。"},
            {"i":1,"card_id":"TWIN_STRIKE","line":"双重打击 [1费]：造成5点伤害两次。"},
            {"i":2,"card_id":"CLASH","line":"交锋 [0费]：只能在你手牌中没有防御牌时打出。"}],
            "alternatives":[{"i":0,"line":"跳过"}]}},
         "available_actions":["choose_reward_card","skip_reward_cards"]}
        """;

    /// <summary>
    /// Declining a card must consume the reward, not press a button that leaves it on screen.
    /// </summary>
    /// <remarks>
    /// This is the livelock that ended the 2026-12-03 run: <c>claim_reward</c> and
    /// <c>skip_reward_cards</c> alternated 40+ times across two state fingerprints
    /// (<c>F65BAC94525CAC72</c> / <c>24974E5B7111B09A</c>) at zero requests, until the session was
    /// stopped by hand. The frame offered <c>resolve_rewards:skip</c> -- the documented "decline this
    /// card reward and finish" command -- and the planner picked <c>skip_reward_cards</c> instead,
    /// which on this build does not clear the row: the next frame re-offers the claim and the pick
    /// reappears.
    ///
    /// The frame below is that one verbatim: a 14-card deck, three dealt offers, and the option list
    /// recorded in the decision log (<c>option_ids</c>).
    /// </remarks>
    private static Task SkipUsesTheActionThatConsumesTheReward()
    {
        var plan = Choose(LivelockReward, smallDeck: false, deck: LivelockDeck);

        Assert.NotNull(plan.Chosen);
        Assert.Equal("resolve_rewards", plan.Chosen!.Action);
        Assert.Equal("resolve_rewards:skip", plan.Chosen.Id);
        return Task.CompletedTask;
    }

    /// <summary>Pommel Strike is a tier-100 staple; Clash is a tier -50 trap.</summary>
    private static Task PicksTheStrongCard()
    {
        var plan = Choose(Reward, smallDeck: true);

        Assert.NotNull(plan.Chosen);
        Assert.Equal("choose_reward_card:1", plan.Chosen!.Id);
        Assert.Equal("choose_reward_card", plan.Chosen.Action);
        return Task.CompletedTask;
    }

    /// <summary>
    /// A 16-card deck only takes a top-tier card: the same offer that wins above must be skipped when
    /// the deck is already diluted.
    /// </summary>
    /// <summary>
    /// A bloated deck that already deals plenty of damage skips another damage card.
    /// </summary>
    /// <remarks>
    /// The first version of this test asserted the same thing about a 16-card all-Strike deck offered a
    /// Defend, and it passed because the old scorer applied a flat dilution penalty to everything. That
    /// was the bug, not the contract: a deck with zero block must take block, whatever its size, and
    /// <see cref="TakesBlockWhenDeckHasNone"/> now pins that. What a bloated deck should refuse is a
    /// card that does a job it is already saturated in -- here a 36-card deck whose damage share is
    /// already above 40% declining one more Strike.
    /// </remarks>
    private static Task SkipsWeakOffersWhenBloated()
    {
        var plan = Choose(WeakReward, smallDeck: false);

        Assert.NotNull(plan.Chosen);
        Assert.Equal("skip_reward_cards", plan.Chosen!.Action);
        return Task.CompletedTask;
    }

    /// <summary>A deck with no block takes a block card even at a modest tier.</summary>
    private static Task TakesBlockWhenDeckHasNone()
    {
        var plan = Choose(BlockReward, smallDeck: true, deck: new[] { "STRIKE_IRONCLAD", "STRIKE_IRONCLAD" });

        Assert.NotNull(plan.Chosen);
        Assert.Equal("choose_reward_card:0", plan.Chosen!.Id);
        return Task.CompletedTask;
    }

    /// <summary>A combat frame is not a card reward, so the deck planner must not answer for it.</summary>
    private static Task NotARewardAbstains()
    {
        var options = JevOptionEnumerator.Enumerate(Combat);
        var plan = DeckPlanner.Choose(Combat, options);

        Assert.Null(plan.Chosen);
        return Task.CompletedTask;
    }

    /// <summary>
    /// The enumerator must offer the pending cards and a skip, because before this the frame's
    /// <c>choose_reward_card</c> produced no option at all.
    /// </summary>
    private static Task RewardOffersAreEnumerated()
    {
        var options = JevOptionEnumerator.Enumerate(Reward);
        Assert.True(options.Any(o => o.Action == "choose_reward_card"),
            "a pending card choice must be offered as choose_reward_card");
        Assert.True(options.Any(o => o.Action == "skip_reward_cards"),
            "a pending card choice must offer an explicit skip");
        return Task.CompletedTask;
    }

    /// <summary>
    /// A reward whose cards have not been claimed yet must not be answered with "skip".
    /// </summary>
    /// <remarks>
    /// This is the 31-request ping-pong from the 2026-12-03 run: the frame listed three cards with
    /// <c>pending_card_choice: false</c>, the planner scored them below the skip threshold and answered
    /// <c>skip_reward_cards</c>, and the model answered "claim the reward first". Neither moved the
    /// screen. Skip is not a legal answer before the offers are dealt, so the planner has to abstain.
    /// </remarks>
    private static Task UndealtRewardIsNotSkippable()
    {
        var pick = Choose(UndealtReward, smallDeck: true);

        Assert.Null(pick.Chosen);
        return Task.CompletedTask;
    }

    /// <summary>
    /// A 20-damage rare attack is a card worth taking, not an unknown that scores 15.
    /// </summary>
    /// <remarks>
    /// Mangle was absent from the tier table, so it scored the unknown-card default of 15 and fell
    /// under the threshold -- the planner skipped a rare attack while the deck was still 10 cards.
    /// </remarks>
    private static Task TakesTheRareAttack()
    {
        var pick = Choose(DealtRareReward, smallDeck: true);

        Assert.NotNull(pick.Chosen);
        Assert.Equal("choose_reward_card:1", pick.Chosen!.Id);
        return Task.CompletedTask;
    }

    private static DeckPlanner.Pick Choose(string frame, bool smallDeck, string[]? deck = null)
    {
        var options = JevOptionEnumerator.Enumerate(frame);
        // The bloated deck is 36 cards with damage, block, draw and scaling already represented, so
        // no job is short and a plain Strike has nothing to add. The small deck is a fresh starter.
        var cards = deck ?? (smallDeck
            ? new[] { "STRIKE_IRONCLAD", "STRIKE_IRONCLAD", "DEFEND_IRONCLAD", "BASH" }
            : Enumerable.Repeat("STRIKE_IRONCLAD", 18)
                .Concat(Enumerable.Repeat("DEFEND_IRONCLAD", 12))
                .Concat(new[] { "SHRUG_IT_OFF", "BATTLE_TRANCE", "INFLAME", "BASH", "POMMEL_STRIKE", "IRON_WAVE" })
                .ToArray());
        return DeckPlanner.Choose(frame, options, cards);
    }

    // Pommel Strike (strong) against Clash (a trap).
    private const string Reward = """
        {"state":{"screen":"REWARD","run":{"hp":"60/80","floor":4,"deck":[
            {"card_id":"STRIKE_IRONCLAD"},{"card_id":"DEFEND_IRONCLAD"}]},
          "reward":{"pending_card_choice":true,"can_proceed":false,"rewards":[],"cards":[
            {"i":0,"card_id":"CLASH","line":"交锋 [0费]：只能在你手牌中没有防御牌时打出。"},
            {"i":1,"card_id":"POMMEL_STRIKE","line":"剑柄打击 [1费]：造成9点伤害。 抽1张牌。"},
            {"i":2,"card_id":"ANGER","line":"愤怒 [0费]：造成6点伤害。"}],
            "alternatives":[{"i":0,"line":"跳过"}]}},
         "available_actions":["choose_reward_card","skip_reward_cards"]}
        """;

    // Three mediocre cards, offered to a bloated deck.
    private const string WeakReward = """
        {"state":{"screen":"REWARD","run":{"hp":"60/80","floor":9,"deck":[]},
          "reward":{"pending_card_choice":true,"can_proceed":false,"rewards":[],"cards":[
            {"i":0,"card_id":"STRIKE_IRONCLAD","line":"打击 [1费]：造成6点伤害。"},
            {"i":1,"card_id":"DEFEND_IRONCLAD","line":"防御 [1费]：获得5点格挡。"},
            {"i":2,"card_id":"BODY_SLAM","line":"全身撞击 [1费]：造成你当前格挡值的伤害。"}],
            "alternatives":[{"i":0,"line":"跳过"}]}},
         "available_actions":["choose_reward_card","skip_reward_cards"]}
        """;

    // A block card offered to a deck that has none.
    private const string BlockReward = """
        {"state":{"screen":"REWARD","run":{"hp":"40/80","floor":5,"deck":[]},
          "reward":{"pending_card_choice":true,"can_proceed":false,"rewards":[],"cards":[
            {"i":0,"card_id":"SHRUG_IT_OFF","line":"耸肩无视 [1费]：获得8点格挡。 抽1张牌。"},
            {"i":1,"card_id":"CLASH","line":"交锋 [0费]：只能在你手牌中没有防御牌时打出。"}],
            "alternatives":[{"i":0,"line":"跳过"}]}},
         "available_actions":["choose_reward_card","skip_reward_cards"]}
        """;

    private const string Combat = """
        {"state":{"screen":"COMBAT","turn":2,"available_actions":["play_card","end_turn"],
          "combat":{"player":{"hp":"60/80","block":0,"energy":3},
            "hand":[{"i":0,"line":"打击 [1费]：造成6点伤害。","card_id":"STRIKE_IRONCLAD","energy_cost":1,"playable":true,"targets":[0]}],
            "enemies":[{"i":0,"hp":"20/30","block":0,"is_alive":true,"powers":[],
              "intents":[{"intent_type":"Attack","damage":6,"hits":1,"total_damage":6}]}]}},
         "available_actions":[{"name":"play_card","requires_index":true},{"name":"end_turn"}]}
        """;

    // The reward screen as it looked on 2026-12-03 before the cards were claimed: three offers listed,
    // but pending_card_choice is false, so there is nothing to pick from yet.
    private const string UndealtReward = """
        {"state":{"screen":"REWARD","available_actions":["resolve_rewards","claim_reward","skip_reward_cards"],
          "run":{"deck":[{"card_id":"STRIKE_IRONCLAD"},{"card_id":"DEFEND_IRONCLAD"}]},
          "reward":{"pending_card_choice":false,"can_proceed":false,
            "rewards":[{"i":0,"line":"card: 1","claimable":true}],
            "cards":[
              {"i":0,"card_id":"RUPTURE","line":"撕裂 [1费]：每当你在你的回合失去生命值时, 获得1点力量。"},
              {"i":1,"card_id":"MANGLE","line":"凌虐 [3费]：造成20点伤害。 敌人在本回合失去10点力量。"},
              {"i":2,"card_id":"CLASH","line":"冲突 [0费]：造成14点伤害。"}]}},
         "available_actions":[{"name":"claim_reward","requires_index":true}]}
        """;

    // The same screen after the claim: the pick is live.
    private const string DealtRareReward = """
        {"state":{"screen":"REWARD","available_actions":["choose_reward_card","skip_reward_cards"],
          "run":{"deck":[{"card_id":"STRIKE_IRONCLAD"},{"card_id":"DEFEND_IRONCLAD"}]},
          "reward":{"pending_card_choice":true,"can_proceed":false,
            "rewards":[{"i":0,"line":"card: 1","claimable":true}],
            "cards":[
              {"i":0,"card_id":"RUPTURE","line":"撕裂 [1费]：每当你在你的回合失去生命值时, 获得1点力量。"},
              {"i":1,"card_id":"MANGLE","line":"凌虐 [3费]：造成20点伤害。 敌人在本回合失去10点力量。"},
              {"i":2,"card_id":"CLASH","line":"冲突 [0费]：造成14点伤害。"}]}},
         "available_actions":[{"name":"choose_reward_card","requires_index":true}]}
        """;

    // The exact frame that livelocked the 2026-12-03 run, rebuilt from its decision record: the
    // `option_ids` array below is copied from the `skip_reward_cards` entry in decisions.jsonl, and
    // the deck is the 14 cards that entry's reason cites ("below the 30 a 14-card deck needs").
    // Breakthrough is absent from CardLibrary, so it scores the unknown-card default of 15 and falls
    // under the threshold -- which is what made the planner reach for a skip at all.
    private const string LivelockReward = """
        {"state":{"screen":"REWARD",
          "available_actions":["resolve_rewards","collect_rewards_and_proceed","choose_reward_card","skip_reward_cards"],
          "run":{"hp":"52/80","floor":13,"gold":33,
            "deck":[{"card_id":"STRIKE_IRONCLAD"},{"card_id":"DEFEND_IRONCLAD"}]},
          "reward":{"pending_card_choice":true,"can_proceed":false,
            "rewards":[{"i":0,"line":"card: 1","claimable":true}],
            "cards":[
              {"i":0,"card_id":"BREAKTHROUGH","line":"突破 [1费]：失去1点生命。 对所有敌人造成9点伤害。"},
              {"i":1,"card_id":"BREAKTHROUGH","line":"突破 [1费]：失去1点生命。 对所有敌人造成9点伤害。"},
              {"i":2,"card_id":"BREAKTHROUGH","line":"突破 [1费]：失去1点生命。 对所有敌人造成9点伤害。"}],
            "alternatives":[{"i":0,"line":"跳过"}]}},
         "available_actions":[
           {"name":"resolve_rewards","requires_index":true},
           {"name":"collect_rewards_and_proceed"},
           {"name":"choose_reward_card","requires_index":true},
           {"name":"skip_reward_cards"}]}
        """;

    /// <summary>
    /// The 14 cards the livelocked deck held. The exact composition is not recorded, so this is the
    /// starter ten plus the four cards that run had picked (its decision log names Headbutt and
    /// Burning Pact; the other two are left as starters). What the test depends on is the SIZE --
    /// 14 lands the threshold at 30, the number the failing entry cites.
    /// </summary>
    private static readonly string[] LivelockDeck =
    {
        "STRIKE_IRONCLAD", "STRIKE_IRONCLAD", "STRIKE_IRONCLAD", "STRIKE_IRONCLAD", "STRIKE_IRONCLAD",
        "DEFEND_IRONCLAD", "DEFEND_IRONCLAD", "DEFEND_IRONCLAD", "DEFEND_IRONCLAD",
        "BASH", "HEADBUTT", "BURNING_PACT", "STRIKE_IRONCLAD", "DEFEND_IRONCLAD"
    };
}

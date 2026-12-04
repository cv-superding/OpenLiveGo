using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// A step with one sensible answer must not cost a model request.
/// </summary>
/// <remarks>
/// Ported from <c>CharTyr/STS2-Agent</c> v0.20.0 <c>AutopilotPolicy</c>. The 2026-12-03 run spent 60
/// model requests over 140 decisions and 247k tokens, and the largest single line was 12 requests on
/// "collect the rewards and continue" -- a step with no judgement in it at all. Combat was already
/// free (83 plays and 26 end-turns at zero requests); the money was going to the non-combat screens.
///
/// The policy is deliberately narrow. It only takes a step whose answer is forced, and every rule that
/// could hide a trade-off abstains: no card picks, no shopping, no choice between several event, map
/// or rest options, no potions, and never a turn the arithmetic says is lethal.
/// </remarks>
internal static class AutopilotTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("Autopilot.CollectsRewardsWithoutAModel", () => Task.Run(CollectsRewardsWithoutAModel));
        yield return ("Autopilot.TakesTheOnlyMapNode", () => Task.Run(TakesTheOnlyMapNode));
        yield return ("Autopilot.EndsTurnWithNoPlay", () => Task.Run(EndsTurnWithNoPlay));
        yield return ("Autopilot.OpensTheChest", () => Task.Run(OpensTheChest));
        yield return ("Autopilot.ClosesPatchNotes", () => Task.Run(ClosesPatchNotes));
        yield return ("Autopilot.LeavesLethalTurnToTheModel", () => Task.Run(LeavesLethalTurnToTheModel));
        yield return ("Autopilot.LeavesCardChoiceToTheModel", () => Task.Run(LeavesCardChoiceToTheModel));
        yield return ("Autopilot.LeavesMultiPathMapToTheModel", () => Task.Run(LeavesMultiPathMapToTheModel));
        yield return ("Autopilot.LeavesShopToTheModel", () => Task.Run(LeavesShopToTheModel));
        yield return ("Autopilot.LeavesSingleEventWithKillToTheModel", () => Task.Run(LeavesSingleEventWithKillToTheModel));
        yield return ("Autopilot.DoesNotClaimTheSameRewardRowTwice", () => Task.Run(DoesNotClaimTheSameRewardRowTwice));
        yield return ("Autopilot.ClosesTheRunSummaryTimeline", () => Task.Run(ClosesTheRunSummaryTimeline));
    }

    /// <summary>
    /// A reward screen holding only gold, with no pending card choice, is collected without a request.
    /// This is the 12-request line from the measured run.
    /// </summary>
    private static Task CollectsRewardsWithoutAModel()
    {
        var decision = Decide(GoldReward);

        Assert.True(decision.ShouldAct, "a gold-only reward must not cost a model request");
        Assert.Equal("collect_rewards_and_proceed", decision.Action!);
        return Task.CompletedTask;
    }

    /// <summary>A map with exactly one option has no route decision in it.</summary>
    private static Task TakesTheOnlyMapNode()
    {
        var decision = Decide(SinglePathMap);

        Assert.True(decision.ShouldAct);
        Assert.Equal("choose_map_node", decision.Action!);
        Assert.Equal(0, decision.OptionIndex);
        return Task.CompletedTask;
    }

    /// <summary>
    /// A turn with no playable card and no usable potion ends itself -- unless the arithmetic says the
    /// player dies, which is a decision and belongs to the model and the safety rails.
    /// </summary>
    private static Task EndsTurnWithNoPlay()
    {
        var decision = Decide(NoMovesCombat);

        Assert.True(decision.ShouldAct);
        Assert.Equal("end_turn", decision.Action!);
        return Task.CompletedTask;
    }

    /// <summary>An unopened chest with nothing to choose is opened.</summary>
    private static Task OpensTheChest()
    {
        var decision = Decide(ClosedChest);

        Assert.True(decision.ShouldAct);
        Assert.Equal("open_chest", decision.Action!);
        return Task.CompletedTask;
    }

    /// <summary>The patch-notes screen only has a close button.</summary>
    private static Task ClosesPatchNotes()
    {
        var decision = Decide(PatchNotes);

        Assert.True(decision.ShouldAct);
        Assert.Equal("close_main_menu_submenu", decision.Action!);
        return Task.CompletedTask;
    }

    /// <summary>A lethal end of turn is the one automatic step that is refused.</summary>
    private static Task LeavesLethalTurnToTheModel()
    {
        var decision = Decide(LethalCombat);

        Assert.False(decision.ShouldAct, "a turn the arithmetic says kills the player must not be auto-ended");
        return Task.CompletedTask;
    }

    /// <summary>
    /// A pending card pick is a trade-off, so the reward is never COLLECTED automatically.
    /// </summary>
    /// <remarks>
    /// Claiming the gold beside it is still forced -- gold has no downside and the two are separate
    /// actions -- so this asserts what actually matters: the policy must not take
    /// <c>collect_rewards_and_proceed</c>, which would sweep past the pick. The first version of this
    /// test asserted "takes no action at all" and failed against a correct answer.
    /// </remarks>
    private static Task LeavesCardChoiceToTheModel()
    {
        var decision = Decide(RewardWithCardPending);

        Assert.True(decision.Action != "collect_rewards_and_proceed",
            "a pending card choice must not be collected automatically");
        Assert.True(decision.Action != "choose_reward_card",
            "the policy never picks a card");
        return Task.CompletedTask;
    }

    /// <summary>Two map options are a route decision.</summary>
    private static Task LeavesMultiPathMapToTheModel()
    {
        var decision = Decide(TwoPathMap);

        Assert.False(decision.ShouldAct, "two map options are a decision");
        return Task.CompletedTask;
    }

    /// <summary>Spending gold is a decision, so the shop is never automatic.</summary>
    private static Task LeavesShopToTheModel()
    {
        var decision = Decide(Shop);

        Assert.False(decision.ShouldAct, "a shop is never a forced move");
        return Task.CompletedTask;
    }

    /// <summary>An event option that would kill the player is not taken automatically.</summary>
    private static Task LeavesSingleEventWithKillToTheModel()
    {
        var decision = Decide(EventWithKill);

        Assert.False(decision.ShouldAct, "an option marked as killing the player is not forced");
        return Task.CompletedTask;
    }

    /// <summary>
    /// The reported loop: a card reward row stays <c>claimable</c> after it is claimed, so an unguarded
    /// claim fires again on the next frame and the pick it revealed is thrown away. On the 2026-12-03
    /// run <c>claim_reward</c> and <c>skip_reward_cards</c> alternated eighteen times across two state
    /// fingerprints, and only a manual stop ended it.
    /// </summary>
    private static Task DoesNotClaimTheSameRewardRowTwice()
    {
        var claimed = new HashSet<string>(StringComparer.Ordinal);

        var first = AutopilotPolicy.Decide(UndealtCardReward, nonCombatOnlyEnabled: false,
            playerInstructionQueued: false, claimedRewardRows: claimed);
        Assert.True(first.ShouldAct, "the first frame claims the row so the offers appear");
        Assert.Equal("claim_reward", first.Action!);
        Assert.Equal("reward_claim_card_row", first.RuleId);

        // Remember it the way the loop does, then present the same frame again.
        claimed.Add(AutopilotPolicy.RewardRowKey(first.OptionIndex!.Value, CardRewardRowLine));
        var second = AutopilotPolicy.Decide(UndealtCardReward, nonCombatOnlyEnabled: false,
            playerInstructionQueued: false, claimedRewardRows: claimed);

        Assert.True(second.RuleId != "reward_claim_card_row",
            $"the card row must not be claimed twice (got {second.RuleId} on row {second.OptionIndex}), "
            + "or the pick it reveals is lost every frame");

        // The gold row beside it is still claimable and still worth claiming: the guard is per row.
        Assert.Equal("claim_reward", second.Action!);
        Assert.Equal("reward_claim_safe", second.RuleId);
        return Task.CompletedTask;
    }

    /// <summary>
    /// The run-summary timeline must be dismissed, not waited on.
    /// </summary>
    /// <remarks>
    /// Measured live on 2026-12-03: the run ended at floor 13, the game opened TIMELINE, and the
    /// session sat on that screen for the rest of the observation -- nothing in this build answered a
    /// screen that offers only dismissal steps.
    /// </remarks>
    private static Task ClosesTheRunSummaryTimeline()
    {
        var decision = Decide(TimelineOverlay);

        Assert.True(decision.ShouldAct, "the timeline is a dismissal step, not a decision");
        Assert.Equal("confirm_timeline_overlay", decision.Action);
        Assert.Equal("timeline_confirm", decision.RuleId);
        return Task.CompletedTask;
    }

    // The frame the session parked on after a floor-13 death.
    private const string TimelineOverlay = """
        {"screen":"TIMELINE","in_combat":false,
         "available_actions":["close_main_menu_submenu","confirm_timeline_overlay"]}
        """;

    private static AutopilotDecision Decide(string frame) =>
        AutopilotPolicy.Decide(frame, nonCombatOnlyEnabled: false, playerInstructionQueued: false);

    // The measured 12-request frame: gold only, nothing to pick.
    // The frame that looped: a reward screen whose card row is claimable and whose offers are empty.
    private const string CardRewardRowLine = "Card: 将一张牌添加到你的牌组。";
    private const string UndealtCardReward = """
        {"screen":"REWARD","in_combat":false,
         "available_actions":["resolve_rewards","collect_rewards_and_proceed","claim_reward"],
         "reward":{"pending_card_choice":false,"cards":[],"can_proceed":false,
           "rewards":[{"i":0,"line":"Gold: 15金币","claimable":true},
                      {"i":1,"line":"Card: 将一张牌添加到你的牌组。","claimable":true}]},
         "run":{"potions":[{"i":0,"potion_id":null},{"i":1,"potion_id":null},{"i":2,"potion_id":null}]}}
        """;

    private const string GoldReward = """
        {"screen":"REWARD","in_combat":false,
         "available_actions":["resolve_rewards","collect_rewards_and_proceed","claim_reward"],
         "reward":{"pending_card_choice":false,"cards":[],"can_proceed":true,
           "rewards":[{"i":0,"line":"gold: 14","claimable":true}]},
         "run":{"potions":[{"i":0,"potion_id":null},{"i":1,"potion_id":null},{"i":2,"potion_id":null}]}}
        """;

    private const string SinglePathMap = """
        {"screen":"MAP","in_combat":false,"available_actions":["choose_map_node","save_and_quit"],
         "map":{"options":[{"i":0,"line":"Monster (5,1)"}],"votes":[]}}
        """;

    private const string NoMovesCombat = """
        {"screen":"COMBAT","in_combat":true,"available_actions":["end_turn","save_and_quit"],
         "combat":{"action_readiness":{"can_use_combat_actions":true},
           "end_turn_will_kill_player":false,
           "hand":[{"i":0,"card_id":"STRIKE_IRONCLAD","playable":false}]},
         "run":{"potions":[{"i":0,"potion_id":null}]}}
        """;

    private const string LethalCombat = """
        {"screen":"COMBAT","in_combat":true,"available_actions":["end_turn","save_and_quit"],
         "combat":{"action_readiness":{"can_use_combat_actions":true},
           "end_turn_will_kill_player":true,
           "hand":[{"i":0,"card_id":"STRIKE_IRONCLAD","playable":false}]},
         "run":{"potions":[{"i":0,"potion_id":null}]}}
        """;

    private const string ClosedChest = """
        {"screen":"CHEST","in_combat":false,"available_actions":["open_chest","save_and_quit"],
         "chest":{"opened":false,"relics":[]}}
        """;

    private const string PatchNotes = """
        {"screen":"PATCH_NOTES","in_combat":false,"available_actions":["close_main_menu_submenu"]}
        """;

    /// <remarks>
    /// The policy treats a non-empty <c>reward.cards</c> as a pending pick on its own, so this frame
    /// states it both ways: <c>pending_card_choice</c> true and one card listed. Either alone would be
    /// enough to withhold the automatic collect.
    /// </remarks>
    private const string RewardWithCardPending = """
        {"screen":"REWARD","in_combat":false,
         "available_actions":["resolve_rewards","collect_rewards_and_proceed","claim_reward"],
         "reward":{"pending_card_choice":true,"cards":[{"i":0,"card_id":"BASH"}],"can_proceed":false,
           "rewards":[{"i":0,"line":"gold: 14","claimable":true}]},
         "run":{"potions":[{"i":0,"potion_id":null}]}}
        """;

    private const string TwoPathMap = """
        {"screen":"MAP","in_combat":false,"available_actions":["choose_map_node","save_and_quit"],
         "map":{"options":[{"i":0,"line":"Monster (5,1)"},{"i":1,"line":"Elite (5,2)"}],"votes":[]}}
        """;

    private const string Shop = """
        {"screen":"SHOP","in_combat":false,
         "available_actions":["proceed","open_shop_inventory","buy_card","buy_relic"],
         "shop":{"is_open":true,"can_open":false,"can_close":true,"cards":[],"relics":[],"potions":[]}}
        """;

    private const string EventWithKill = """
        {"screen":"EVENT","in_combat":false,"available_actions":["choose_event_option","save_and_quit"],
         "event":{"options":[{"i":0,"line":"接受诅咒","locked":false,"kill":true}]}}
        """;
}

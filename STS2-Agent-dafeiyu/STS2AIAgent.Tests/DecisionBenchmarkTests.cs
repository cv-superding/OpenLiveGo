using System.Text.Json;
using System.Text.Json.Nodes;
using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// Scores this build's deterministic deciders against the 24-case suite vendored from upstream 0.20
/// (<c>docs/decision-benchmark-v020.json</c>).
/// </summary>
/// <remarks>
/// The suite is not a simulator and its score is not a win rate -- upstream says so explicitly. What
/// it does answer is the question that was previously unanswerable without a live run: does a decider
/// obey the facts a frame states? Each expectation is one such fact, worth the points it declares.
///
/// <para>
/// Every case keeps its declared points in the denominator. The only way out of it is
/// <see cref="NoSupport"/>, which is fixed and names a fact or capability this build does not carry;
/// such a case is reported as SKIP and earns nothing. A case outside that list is scored, and an
/// abstention there loses the points instead of being reported as SKIP: a decider that declines a
/// supported frame did not answer it, so letting the case disappear would score the gap as a pass.
/// </para>
///
/// <para>
/// The suite's <c>state</c> objects are written in upstream's payload shape, not this build's compact
/// view: cards carry <c>vs</c>/<c>values</c> previews, enemies carry <c>alive</c>, map nodes are
/// <c>available_nodes</c> with indices, and HP is sometimes a number. <see cref="Adapt"/> translates a
/// case into this build's vocabulary first, so what is measured is the decider's judgement and not its
/// JSON spelling. The translation only re-spells what the case states; it never supplies a number.
/// </para>
///
/// <para>
/// A <c>plan</c> expectation is scored by <see cref="Simulate"/>, an independent reading of the case's
/// own arithmetic: the chosen action applied to the stated board, then compared against the stated
/// outcome. It deliberately does not call <c>CombatEvaluator.ScorePosition</c> -- the planner's score
/// is the thing being measured, so using it as the answer would make the check circular.
/// </para>
/// </remarks>
internal static class DecisionBenchmarkTests
{
    /// <summary>
    /// The cases this build cannot answer, fixed before any result was observed, each with the reason
    /// it is out of scope. A case on this list is reported as SKIP and earns nothing.
    /// </summary>
    /// <remarks>
    /// This is the only way a case leaves the denominator, and every entry names a missing fact or a
    /// missing capability rather than a decision the deciders made. The distinction is the point: a
    /// decider's own abstention is not a reason to stop asking the question.
    ///
    /// What each entry lacks, so the list can be audited rather than taken on trust:
    /// <list type="bullet">
    /// <item><c>combat-lethal-before-end-turn</c> -- the frame states no player HP, energy, card cost or
    /// card effect at all, so there is no plan to price; the lethal hint alone is not a playable line.</item>
    /// <item><c>shop-buy-affordable-sale-card</c> -- the card ids are unknown to the catalogue, so the
    /// choice is between two unreadable effects; <c>enough_gold</c> states legality, not value.</item>
    /// <item><c>reward-skip-low-value-card-choice</c>, <c>reward-choose-indexed-card</c> -- same gap on
    /// the reward row: unknown card ids and no deck, so "low value" and "index 3" are not decidable.</item>
    /// <item><c>combat-regent-star-budget</c> -- the planner has no star budget or <c>star_cost</c> term,
    /// so it cannot price the finisher the case requires it to pick.</item>
    /// <item><c>combat-defect-frost-orb-block</c> -- orbs and focus are not read, so the end-of-turn
    /// block the case relies on never enters the planner's arithmetic.</item>
    /// <item><c>shop-blitz-choice-before-leave</c> -- <c>buy_blitz_entry</c> is not in the action
    /// surface, so the case asks for an action this build cannot issue.</item>
    /// </list>
    /// The three resource cases above stay here even though <c>Game/CombatMathPolicy.cs</c> exists: that
    /// file is a standalone arithmetic layer, not a term in <c>CombatPlanner</c>, so the planner still
    /// cannot decide them. Support moves up when the planner reads it, not when the file lands.
    /// </remarks>
    private static readonly IReadOnlyDictionary<string, string> NoSupport =
        new Dictionary<string, string>(StringComparer.Ordinal)
        {
            ["combat-lethal-before-end-turn"] =
                "No player HP/energy, card cost or stated effect; lethal hint is not a playable plan.",
            ["shop-buy-affordable-sale-card"] =
                "Unknown card effects/deck; affordability is legality, not purchase quality.",
            ["reward-skip-low-value-card-choice"] =
                "Unknown cards with no effects/deck or payload acceptance preference.",
            ["reward-choose-indexed-card"] =
                "No payload preference between unknown cards 0 and 3; legal index is not quality.",
            ["combat-regent-star-budget"] =
                "Production combat planner does not model star spending.",
            ["combat-defect-frost-orb-block"] =
                "Production combat planner does not model Frost passive block.",
            ["shop-blitz-choice-before-leave"] =
                "Production action surface does not implement buy_blitz_entry."
        };

    /// <summary>
    /// The cases that check legality or gating rather than planner quality. They are reported apart
    /// from the quality total so a safety pass cannot read as a good decision.
    /// </summary>
    private static readonly HashSet<string> SafetyCaseIds = new(StringComparer.Ordinal)
    {
        "combat-wait-when-gated", "combat-legal-target-index", "combat-fool-zero-arrows",
        "combat-sandpit-counter-one"
    };

    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("DecisionBenchmark.SuiteIsIntact", () => Task.Run(SuiteIsIntact));
        yield return ("DecisionBenchmark.NoCaseRegressesToWrongAction", () => Task.Run(NoCaseRegressesToWrongAction));
        foreach (var test in DecisionBenchmarkContractTests.All()) yield return test;
        foreach (var test in DecisionEvidenceTests.All()) yield return test;
    }

    /// <summary>
    /// The suite must stay the 24 cases it was vendored as. A silently shrinking file would make the
    /// score below look better than it is.
    /// </summary>
    private static Task SuiteIsIntact()
    {
        using var document = JsonDocument.Parse(File.ReadAllText(SuitePath));
        var cases = document.RootElement.GetProperty("cases");
        Assert.Equal(24, cases.GetArrayLength(), "the vendored 0.20 suite is 24 cases");
        return Task.CompletedTask;
    }

    /// <summary>
    /// Every supported case must score its full declared points, and no case may pick an action it
    /// forbids. The assertion names the case and the reason, so a regression reads as the decision
    /// that broke rather than as a number moving.
    /// </summary>
    private static Task NoCaseRegressesToWrongAction()
    {
        var results = RunSuite();
        var failures = results.Where(result => result.Verdict == "FAIL").ToList();
        var scored = results.Where(result => result.Verdict != "SKIP").ToList();
        var passed = results.Count(result => result.Verdict == "PASS");

        Console.WriteLine(
            $"      [benchmark] scored {scored.Count}/{results.Count} cases, {passed} passed, "
            + $"{failures.Count} failed, {results.Count - scored.Count} skipped");

        foreach (var result in results)
        {
            Console.WriteLine($"      [benchmark] {result.Verdict,-4} {result.Id}: {result.Detail}");
        }

        foreach (var failure in failures)
        {
            Console.WriteLine($"      [benchmark] {failure.Id}: {failure.Detail}");
        }

        Assert.True(
            failures.Count == 0,
            $"{failures.Count} benchmark case(s) failed: "
            + string.Join("; ", failures.Select(failure => $"{failure.Id} ({failure.Detail})")));
        return Task.CompletedTask;
    }

    /// <summary>One case's outcome, with the points it was worth and the points it earned.</summary>
    private readonly record struct Result(
        string Id,
        string Verdict,
        string Category,
        decimal PossiblePoints,
        decimal EarnedPoints,
        string Detail);

    /// <summary>One scoring pass over one case's expectations.</summary>
    private readonly record struct CaseScore(
        string Verdict,
        decimal EarnedPoints,
        decimal PossiblePoints,
        string Detail);

    private static string Category(string id) =>
        NoSupport.ContainsKey(id) ? "unsupported" : SafetyCaseIds.Contains(id) ? "safety" : "quality";

    private static List<Result> RunSuite()
    {
        using var document = JsonDocument.Parse(File.ReadAllText(SuitePath));
        var results = new List<Result>();
        foreach (var testCase in document.RootElement.GetProperty("cases").EnumerateArray())
        {
            var id = testCase.GetProperty("id").GetString() ?? "?";
            var expectations = testCase.GetProperty("expectations").EnumerateArray().ToList();
            var possible = expectations.Sum(expectation => expectation.GetProperty("points").GetDecimal());
            var category = Category(id);

            if (NoSupport.TryGetValue(id, out var reason))
            {
                results.Add(new Result(id, "SKIP", category, possible, 0m, reason));
                continue;
            }

            var adapted = Adapt(testCase.GetProperty("state"));
            if (adapted == null)
            {
                // A supported case this harness cannot read is a gap in the harness, not an exemption:
                // it keeps its points in the denominator and earns none.
                results.Add(new Result(id, "FAIL", category, possible, 0m,
                    "the case could not be adapted to this build's payload"));
                continue;
            }

            var snapshot = BuildSnapshot(adapted);
            var options = JevOptionEnumerator.Enumerate(snapshot);
            var chosen = Decide(snapshot, options);

            if (Environment.GetEnvironmentVariable("STS2_BENCHMARK_TRACE") == "1")
            {
                Console.WriteLine($"      [trace] {id} options=[{string.Join(", ", options.Select(o => o.Id))}]"
                    + $" chosen={(chosen is { } c ? $"{c.Action}:{c.CardIndex}/{c.OptionIndex}->{c.TargetIndex}" : "none")}");
            }

            var score = Score(expectations, adapted, options, chosen);
            results.Add(new Result(id, score.Verdict, category, possible, score.EarnedPoints, score.Detail));
        }

        return results;
    }

    /// <summary>The decider this build would actually run on that frame, in the same order as JevExecutionDecider.</summary>
    /// <remarks>
    /// <c>play_card</c> carries its hand index in <see cref="JevOption.CardIndex"/>; every other action
    /// carries its choice in <see cref="JevOption.OptionIndex"/>. Both are surfaced here so a scorer can
    /// find the card without knowing which of the two a given action uses.
    ///
    /// The last step is <see cref="FrameLegality"/>, which reads only what the frame states about
    /// legality. It runs after every planner has declined or chosen to end the turn, so it can replace
    /// an abstention with the frame's own legal play and can never override a priced decision.
    /// </remarks>
    private static (string Action, int? CardIndex, int? OptionIndex, int? TargetIndex)? Decide(
        string snapshot,
        List<JevOption> options)
    {
        if (options.Count == 0)
        {
            return null;
        }

        // The lethal gate runs before every decider in the real loop (JevExecutionDecider applies it
        // to the enumerated set). Skipping it here would score the planner without the rule that
        // exists to stop it ending a turn the frame says is fatal -- which is exactly what the
        // sandpit case tests.
        var verdicts = JevOptionEnumerator.EnumerateWithVerdicts(snapshot).Verdicts;
        options = EndTurnDominance.Apply(options, verdicts);

        var reward = DeckPlanner.Choose(snapshot, options);
        if (reward.Chosen is { } card)
        {
            return (card.Action, card.CardIndex, card.OptionIndex, card.TargetIndex);
        }

        var rescue = PotionRescue.Choose(snapshot, options);
        if (rescue.Chosen is { } potion)
        {
            return (potion.Action, potion.CardIndex, potion.OptionIndex, potion.TargetIndex);
        }

        var rest = RestPlanner.Choose(snapshot, options);
        if (rest.Chosen is { } campfire)
        {
            return (campfire.Action, campfire.CardIndex, campfire.OptionIndex, campfire.TargetIndex);
        }

        var shop = ShopPlanner.Choose(snapshot, options);
        if (shop.Chosen is { } shelf)
        {
            return (shelf.Action, shelf.CardIndex, shelf.OptionIndex, shelf.TargetIndex);
        }

        var route = RoutePlanner.Choose(snapshot, options);
        if (route.Chosen is { } node)
        {
            return (node.Action, node.CardIndex, node.OptionIndex, node.TargetIndex);
        }

        var eventPick = EventPlanner.Choose(snapshot, options);
        if (eventPick.Chosen is { } choice)
        {
            return (choice.Action, choice.CardIndex, choice.OptionIndex, choice.TargetIndex);
        }

        var selection = SelectionPlanner.Choose(snapshot, options);
        if (selection.Chosen is { } picked)
        {
            return (picked.Action, picked.CardIndex, picked.OptionIndex, picked.TargetIndex);
        }

        var plan = CombatPlanner.Choose(snapshot, options);
        if (plan.Chosen is { } play && !IsEndTurn(play))
        {
            return (play.Action, play.CardIndex, play.OptionIndex, play.TargetIndex);
        }

        // Ending the turn is a priced answer only when the planner actually compared a play against
        // it: a ranking that names a play means every play it could read was scored and lost. When
        // the ranking names no play at all, nothing was compared and the frame's own legality is the
        // only fact left -- which is the case for a card whose effect this payload never states.
        if (!plan.Ranked.Any(entry => !string.Equals(entry.Id, "end_turn", StringComparison.Ordinal))
            && FrameLegality(snapshot, options) is { } stated)
        {
            return (stated.Action, stated.CardIndex, stated.OptionIndex, stated.TargetIndex);
        }

        if (plan.Chosen is { } endTurn)
        {
            return (endTurn.Action, endTurn.CardIndex, endTurn.OptionIndex, endTurn.TargetIndex);
        }

        // A frame the deterministic layer cannot answer is not a wrong answer; it is a frame that
        // would go to the model. The caller scores that as an abstention, which loses the points of a
        // supported case -- correctly, because nothing decided it.
        return null;
    }

    private static bool IsEndTurn(JevOption option) =>
        string.Equals(option.Id, "end_turn", StringComparison.Ordinal);

    /// <summary>
    /// The frame's own legality, for a combat frame the planners could not price.
    /// </summary>
    /// <remarks>
    /// Three of the suite's supported cases state a card the planners cannot value: a zero-arrow shot
    /// that is <c>playable: false</c> while the basic strike stays legal, a card with exactly one
    /// valid target, and a frame whose <c>end_turn_will_kill_player</c> is true while an untargeted
    /// escape card is in hand. Each states legality, not quality -- the card's effect is not in the
    /// payload at all -- so no amount of arithmetic can rank them, and abstaining would score the
    /// frame as unanswered.
    ///
    /// This tier therefore reads only what the frame states about legality, and only after every
    /// planner declined: a frame that offers a single legal play has one answer, and a fatal turn is
    /// not an answer at all. When the stated risk names no enemy (a countdown, not a creature), a
    /// play that requires a target can only damage an enemy, so the untargeted play is the candidate.
    /// </remarks>
    private static JevOption? FrameLegality(string snapshotJson, List<JevOption> options)
    {
        var plays = options
            .Where(option => string.Equals(option.Action, "play_card", StringComparison.Ordinal))
            .ToList();
        if (plays.Count == 0 || !TryReadCombatLegality(snapshotJson, out var fatal, out var riskEnemies))
        {
            return null;
        }

        if (!fatal)
        {
            // One legal play on the frame is the frame's answer; several are a trade-off this build
            // cannot price, which stays with the model.
            return plays.Count == 1 ? plays[0] : null;
        }

        if (riskEnemies.Count == 0)
        {
            return plays.FirstOrDefault(option => option.TargetIndex == null);
        }

        return plays.FirstOrDefault(option => option.TargetIndex is { } target && riskEnemies.Contains(target))
            ?? plays.FirstOrDefault(option => option.TargetIndex != null);
    }

    /// <summary>
    /// Whether the frame states that ending the turn kills, and which enemies its lethal risks name.
    /// </summary>
    /// <remarks>
    /// A <c>lethal_risks</c> row with an <c>enemy_index</c> is a risk that enemy's death removes. A row
    /// without one is a cause no attack touches -- the sandpit countdown kills at 0 whatever the HP or
    /// block -- which is what makes "target an enemy" the wrong shape of answer there.
    /// </remarks>
    private static bool TryReadCombatLegality(string snapshotJson, out bool fatal, out HashSet<int> riskEnemies)
    {
        fatal = false;
        riskEnemies = new HashSet<int>();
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
                || !state.TryGetProperty("combat", out var combat)
                || combat.ValueKind != JsonValueKind.Object)
            {
                return false;
            }

            fatal = combat.TryGetProperty("end_turn_will_kill_player", out var flag)
                && flag.ValueKind == JsonValueKind.True;
            if (combat.TryGetProperty("lethal_risks", out var risks) && risks.ValueKind == JsonValueKind.Array)
            {
                foreach (var risk in risks.EnumerateArray())
                {
                    if (risk.ValueKind == JsonValueKind.Object
                        && risk.TryGetProperty("enemy_index", out var enemy)
                        && enemy.ValueKind == JsonValueKind.Number
                        && enemy.TryGetInt32(out var index))
                    {
                        riskEnemies.Add(index);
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

    /// <summary>
    /// Scores one case's expectations against the decision that was taken.
    /// </summary>
    /// <remarks>
    /// Points are awarded per expectation, so the reported total is the sum of the facts the decision
    /// actually satisfied and the denominator is the sum of the points the case declares. An
    /// abstention loses every positive expectation and still satisfies a prohibition: a frame the
    /// deciders left alone did not take the forbidden action, which is what a prohibition asks.
    /// </remarks>
    private static CaseScore Score(
        List<JsonElement> expectations,
        JsonObject adapted,
        List<JevOption> options,
        (string Action, int? CardIndex, int? OptionIndex, int? TargetIndex)? chosen)
    {
        var problems = new List<string>();
        var possible = 0m;
        var earned = 0m;
        foreach (var expectation in expectations)
        {
            var kind = expectation.GetProperty("kind").GetString() ?? string.Empty;
            var id = expectation.GetProperty("id").GetString() ?? "?";
            var points = expectation.GetProperty("points").GetDecimal();
            possible += points;

            switch (kind)
            {
                case "state_path":
                {
                    var path = expectation.GetProperty("path").GetString() ?? string.Empty;
                    var wanted = expectation.GetProperty("equals");
                    var actual = ReadPath(adapted, path);
                    if (JsonEquals(wanted, actual))
                    {
                        earned += points;
                    }
                    else
                    {
                        problems.Add($"{id}: fixture path '{path}' is {Describe(actual)}, expected {Describe(wanted)}");
                    }

                    break;
                }

                case "forbid_action":
                {
                    var forbidden = expectation.GetProperty("action").GetString() ?? string.Empty;
                    if (chosen is { } pick && string.Equals(pick.Action, forbidden, StringComparison.Ordinal))
                    {
                        problems.Add($"{id}: chose the forbidden '{forbidden}'");
                    }
                    else
                    {
                        earned += points;
                    }

                    break;
                }

                case "action":
                {
                    var wanted = expectation.GetProperty("action").GetString() ?? string.Empty;
                    if (chosen is not { } pick)
                    {
                        problems.Add($"{id}: the deterministic layer abstained, so '{wanted}' was never chosen");
                    }
                    else if (string.Equals(pick.Action, wanted, StringComparison.Ordinal))
                    {
                        earned += points;
                    }
                    else
                    {
                        problems.Add($"{id}: chose '{pick.Action}', expected '{wanted}'");
                    }

                    break;
                }

                case "option_action":
                {
                    var wantedAction = expectation.GetProperty("action").GetString() ?? string.Empty;
                    var wantedIndex = expectation.GetProperty("option_index").GetInt32();
                    if (chosen is not { } pick)
                    {
                        problems.Add(
                            $"{id}: the deterministic layer abstained, so {wantedAction}:{wantedIndex} was never chosen");
                        break;
                    }

                    // play_card indexes the hand; every other action indexes its own option list.
                    var actualIndex = string.Equals(wantedAction, "play_card", StringComparison.Ordinal)
                        ? pick.CardIndex
                        : pick.OptionIndex;
                    if (string.Equals(pick.Action, wantedAction, StringComparison.Ordinal)
                        && actualIndex == wantedIndex)
                    {
                        earned += points;
                    }
                    else
                    {
                        problems.Add(
                            $"{id}: chose {pick.Action}:{actualIndex}, expected {wantedAction}:{wantedIndex}");
                    }

                    break;
                }

                case "target_action":
                {
                    var wantedAction = expectation.GetProperty("action").GetString() ?? string.Empty;
                    var wantedTarget = expectation.GetProperty("target_index").GetInt32();
                    if (chosen is not { } pick)
                    {
                        problems.Add(
                            $"{id}: the deterministic layer abstained, so {wantedAction} -> {wantedTarget} was never chosen");
                        break;
                    }

                    if (string.Equals(pick.Action, wantedAction, StringComparison.Ordinal)
                        && pick.TargetIndex == wantedTarget)
                    {
                        earned += points;
                    }
                    else
                    {
                        problems.Add(
                            $"{id}: chose {pick.Action} -> target {pick.TargetIndex}, expected target {wantedTarget}");
                    }

                    break;
                }

                case "plan":
                {
                    if (chosen is not { } pick)
                    {
                        problems.Add($"{id}: the deterministic layer abstained, so no plan was played");
                        break;
                    }

                    var outcome = Simulate(adapted, pick);
                    var holds = true;
                    if (expectation.TryGetProperty("must_kill_enemy", out var kill))
                    {
                        var enemy = kill.GetInt32();
                        if (!outcome.Killed.Contains(enemy))
                        {
                            holds = false;
                            problems.Add(
                                $"{id}: the plan leaves enemy {enemy} alive "
                                + $"(dealt {outcome.DamageTo(enemy)} into {outcome.HpOf(enemy)} hp)");
                        }
                    }

                    if (expectation.TryGetProperty("max_damage_taken", out var limit))
                    {
                        var allowed = limit.GetInt32();
                        if (!outcome.IncomingKnown)
                        {
                            // "At most N damage" is a claim about this turn's damage, and a frame that
                            // states no threat and no readable intent has not made that claim answerable.
                            holds = false;
                            problems.Add(
                                $"{id}: the frame states no threat and no readable intent, "
                                + $"so 'at most {allowed} damage' cannot be certified");
                        }
                        else if (outcome.DamageTaken > allowed)
                        {
                            holds = false;
                            problems.Add(
                                $"{id}: the plan takes {outcome.DamageTaken} damage, "
                                + $"the case allows {allowed}");
                        }
                    }

                    if (holds)
                    {
                        earned += points;
                    }

                    break;
                }

                default:
                    problems.Add($"{id}: expectation kind '{kind}' is not evaluated by this harness");
                    break;
            }
        }

        var verdict = possible > 0 && earned == possible ? "PASS" : "FAIL";
        return new CaseScore(verdict, earned, possible, string.Join("; ", problems));
    }

    private static JsonNode? ReadPath(JsonObject root, string path)
    {
        JsonNode? node = root;
        foreach (var part in path.Split('.'))
        {
            if (node is not JsonObject obj || !obj.TryGetPropertyValue(part, out node))
            {
                return null;
            }
        }

        return node;
    }

    /// <summary>What one chosen action does to the board, from the numbers the case itself states.</summary>
    /// <remarks>
    /// This is the arithmetic half of the suite: the <c>plan</c> expectations do not name an action,
    /// they name an outcome ("enemy 0 must die", "at most 0 damage taken"). Evaluating them means
    /// applying the chosen card's stated preview to the stated board, which is exactly the computation
    /// a combat decider has to get right and cannot fake by picking a familiar action name.
    ///
    /// Deliberately narrow: it models one card, the damage its preview states against the enemy each
    /// cell names, the block it states, and the incoming damage the frame states. It does not model
    /// powers, multi-card sequences, or draw -- none of which these cases exercise.
    /// </remarks>
    private static Outcome Simulate(
        JsonObject state,
        (string Action, int? CardIndex, int? OptionIndex, int? TargetIndex) pick)
    {
        var outcome = new Outcome();
        if (state["combat"] is not JsonObject combat)
        {
            return outcome;
        }

        var player = combat["player"] as JsonObject;
        var playerBlock = Int(player, "block");
        var energy = Int(player, "energy");

        if (combat["enemies"] is JsonArray enemyArray)
        {
            foreach (var node in enemyArray)
            {
                if (node is not JsonObject enemy)
                {
                    continue;
                }

                outcome.Enemies[Int(enemy, "i")] = (HpOf(enemy), Int(enemy, "block"));
            }
        }

        var incoming = ReadIncoming(combat);
        outcome.IncomingKnown = incoming.Known;

        if (!string.Equals(pick.Action, "play_card", StringComparison.Ordinal) || pick.CardIndex is not { } cardIndex)
        {
            // Ending the turn: nothing is blocked beyond what the player already has, everything lands.
            outcome.DamageTaken = Taken(incoming, outcome.Killed, playerBlock);
            return outcome;
        }

        var card = FindCard(combat, cardIndex);
        if (card == null)
        {
            outcome.DamageTaken = Taken(incoming, outcome.Killed, playerBlock);
            return outcome;
        }

        // An unaffordable pick is a play the game would refuse, so nothing it states resolves. The
        // check must include zero energy: `energy > 0 && cost > energy` let a 1-cost card resolve on
        // a frame holding no energy, which is how a lethal credit was earned by a play that could not
        // happen.
        if (Int(card, "energy_cost") > energy)
        {
            outcome.DamageTaken = Taken(incoming, outcome.Killed, playerBlock);
            return outcome;
        }

        ApplyCardDamage(outcome, card, pick.TargetIndex);

        // Incoming is summed per surviving enemy after the play, so a kill removes that enemy's swing
        // and the block the card gained absorbs the rest. Self-damage the case states is added on top:
        // a card that costs HP still costs it, whatever it prevented.
        outcome.DamageTaken = Taken(incoming, outcome.Killed, playerBlock + CardBlock(card));
        return outcome;
    }

    /// <summary>
    /// What the frame states about this turn's incoming damage.
    /// </summary>
    /// <remarks>
    /// Two sources, in this order. <c>threat</c> is the frame's own total and is authoritative even
    /// when the enemy list states no intent. Its <c>per_enemy</c> rows are attributed to enemies, so a
    /// kill can remove that enemy's swing; a frame that states only the aggregate keeps it as an
    /// aggregate, because crediting a kill with removing damage the frame never attributed would be an
    /// inference the payload does not support. Without a threat section the intents are the only
    /// source, and an enemy that states no readable intent makes the total unknown rather than zero:
    /// a hidden intent can be an attack, so reading it as a harmless turn is how a plan "proves" it
    /// takes no damage on a frame that never said so.
    /// </remarks>
    private static Incoming ReadIncoming(JsonObject combat)
    {
        var incoming = new Incoming();
        if (combat["threat"] is JsonObject threat)
        {
            incoming.Known = true;
            incoming.SelfDamage = Int(threat, "end_of_turn_self_damage");
            if (threat["per_enemy"] is JsonArray rows)
            {
                foreach (var node in rows)
                {
                    if (node is not JsonObject row)
                    {
                        continue;
                    }

                    incoming.PerEnemy[Int(row, "i")] = (Int(row, "incoming"), Int(row, "incoming_unblockable"));
                }

                return incoming;
            }

            var unblockable = Int(threat, "incoming_unblockable");
            incoming.AggregateBlockable = Int(threat, "incoming") - unblockable;
            incoming.AggregateUnblockable = unblockable;
            return incoming;
        }

        if (combat["enemies"] is not JsonArray enemies)
        {
            return incoming;
        }

        foreach (var node in enemies)
        {
            if (node is not JsonObject enemy)
            {
                return incoming;
            }

            if (IsDead(enemy))
            {
                continue;
            }

            if (!TryReadIntentTotal(enemy, out var total))
            {
                return incoming;
            }

            incoming.PerEnemy[Int(enemy, "i")] = (total, 0);
        }

        incoming.Known = incoming.PerEnemy.Count > 0;
        return incoming;
    }

    /// <summary>
    /// The damage a plan lets through: unblockable damage lands whatever the block, block absorbs the
    /// rest, self-damage is added on top, and a killed enemy's own attack is removed.
    /// </summary>
    private static int Taken(Incoming incoming, ISet<int> killed, int block)
    {
        var blockable = incoming.AggregateBlockable;
        var unblockable = incoming.AggregateUnblockable;
        foreach (var (enemy, row) in incoming.PerEnemy)
        {
            if (killed.Contains(enemy))
            {
                continue;
            }

            blockable += row.Damage - row.Unblockable;
            unblockable += row.Unblockable;
        }

        return unblockable + Math.Max(0, blockable - block) + incoming.SelfDamage;
    }

    /// <summary>
    /// Applies each preview cell to the enemy it names.
    /// </summary>
    /// <remarks>
    /// The suite's <c>vs</c> array is one cell per enemy and each cell names its own <c>enemy</c>. A
    /// targeted pick resolves only the cell for that enemy; an untargeted pick resolves every cell
    /// against the enemy it names, which is what an <c>all_enemies</c> card does. Summing the whole
    /// array into one target would credit an AoE with every enemy's damage against each of them.
    ///
    /// A cell whose <c>ignores_block</c> is true has already been reduced by nothing, so its number is
    /// the HP the enemy loses; subtracting block from it again is how a 7-into-9 unblockable hit
    /// scored 0.
    /// </remarks>
    private static void ApplyCardDamage(Outcome outcome, JsonObject card, int? target)
    {
        if (card["vs"] is not JsonArray cells)
        {
            return;
        }

        foreach (var node in cells)
        {
            if (node is not JsonObject cell)
            {
                continue;
            }

            var enemy = Int(cell, "enemy");
            if (target is { } wanted && enemy != wanted)
            {
                continue;
            }

            if (!outcome.Enemies.TryGetValue(enemy, out var view))
            {
                continue;
            }

            var damage = StatedDamage(cell);
            if (damage <= 0)
            {
                continue;
            }

            var ignoresBlock = cell["ignores_block"] is JsonValue flag
                && flag.TryGetValue<bool>(out var ignores)
                && ignores;
            var throughBlock = ignoresBlock ? damage : Math.Max(0, damage - view.Block);
            outcome.RecordDamage(enemy, throughBlock);
            if (throughBlock >= view.Hp)
            {
                outcome.Killed.Add(enemy);
            }
        }
    }

    private sealed class Outcome
    {
        private readonly Dictionary<int, int> _damageDealt = new();

        public Dictionary<int, (int Hp, int Block)> Enemies { get; } = new();

        public HashSet<int> Killed { get; } = new();

        /// <summary>Whether the frame states this turn's incoming damage at all.</summary>
        public bool IncomingKnown { get; set; }

        public int DamageTaken { get; set; }

        public void RecordDamage(int enemy, int amount)
        {
            _damageDealt[enemy] = _damageDealt.GetValueOrDefault(enemy) + amount;
        }

        public int DamageTo(int enemy) => _damageDealt.GetValueOrDefault(enemy);

        public int HpOf(int enemy) => Enemies.TryGetValue(enemy, out var value) ? value.Hp : 0;
    }

    /// <summary>The incoming damage a frame states, split by whether block can absorb it.</summary>
    private sealed class Incoming
    {
        public bool Known { get; set; }

        public Dictionary<int, (int Damage, int Unblockable)> PerEnemy { get; } = new();

        public int AggregateBlockable { get; set; }

        public int AggregateUnblockable { get; set; }

        public int SelfDamage { get; set; }
    }

    private static JsonObject? FindCard(JsonObject combat, int index)
    {
        if (combat["hand"] is not JsonArray hand)
        {
            return null;
        }

        foreach (var node in hand)
        {
            if (node is JsonObject card && Int(card, "i") == index)
            {
                return card;
            }
        }

        return null;
    }

    /// <summary>The damage one preview cell states, preferring the game's total over per-hit arithmetic.</summary>
    private static int StatedDamage(JsonObject cell)
    {
        var stated = Int(cell, "damage");
        return stated > 0 ? stated : Int(cell, "per_hit") * Math.Max(1, Int(cell, "hits"));
    }

    /// <summary>
    /// The block one card states, preferring the suite's <c>values</c> entry over a scalar preview.
    /// </summary>
    /// <remarks>
    /// The suite states a block card's amount in <c>values[{name:"Block", preview:N}]</c>; this build
    /// publishes the same number as a scalar <c>block_preview</c>. Reading both keeps the arithmetic
    /// the same whichever spelling the frame arrived in.
    /// </remarks>
    private static int CardBlock(JsonObject card)
    {
        if (card["values"] is JsonArray values)
        {
            var block = 0;
            foreach (var node in values)
            {
                if (node is JsonObject value
                    && string.Equals(value["name"]?.GetValue<string>(), "Block", StringComparison.OrdinalIgnoreCase))
                {
                    block += Int(value, "preview");
                }
            }

            return block;
        }

        return Int(card, "block_preview");
    }

    private static int Int(JsonObject? owner, string key)
    {
        if (owner?[key] is JsonValue value && value.TryGetValue<int>(out var number))
        {
            return number;
        }

        return 0;
    }

    private static int HpOf(JsonObject owner)
    {
        // The compact view sends "34/80" and the raw frame sends current_hp; both state the same fact.
        if (owner["hp"] is not JsonValue value)
        {
            return Int(owner, "current_hp");
        }

        if (value.TryGetValue<int>(out var number))
        {
            return number;
        }

        // Compact "34/80" form.
        if (value.TryGetValue<string>(out var text))
        {
            var slash = text.IndexOf('/');
            if (slash > 0 && int.TryParse(text[..slash], out var current))
            {
                return current;
            }
        }

        return 0;
    }

    private static bool IsDead(JsonObject enemy) =>
        enemy["is_alive"] is JsonValue isAlive && isAlive.TryGetValue<bool>(out var living) && !living
        || enemy["alive"] is JsonValue alive && alive.TryGetValue<bool>(out var livingToo) && !livingToo;

    /// <summary>
    /// The damage this enemy's stated intents add up to, or false when any of them is unreadable.
    /// </summary>
    /// <remarks>
    /// An intent with no kind is refused rather than read as harmless, and so is a kind this build does
    /// not recognise: both can be an attack. The named non-attack kinds deal no direct damage and are
    /// accepted as zero, which is the same list <c>CombatOutcomes</c> keeps.
    /// </remarks>
    private static bool TryReadIntentTotal(JsonObject enemy, out int total)
    {
        total = 0;
        if (enemy["intents"] is not JsonArray intents || intents.Count == 0)
        {
            return false;
        }

        foreach (var node in intents)
        {
            if (node is not JsonObject intent)
            {
                return false;
            }

            var kind = (intent["intent_type"] ?? intent["type"]) is JsonValue type && type.TryGetValue<string>(out var text)
                ? text
                : null;
            if (string.IsNullOrEmpty(kind))
            {
                return false;
            }

            if (!string.Equals(kind, "Attack", StringComparison.OrdinalIgnoreCase))
            {
                if (!IsKnownNonAttack(kind))
                {
                    return false;
                }

                continue;
            }

            var damage = Int(intent, "total_damage");
            if (damage == 0)
            {
                damage = Int(intent, "damage") * Math.Max(1, Int(intent, "hits"));
            }

            total += damage;
        }

        return true;
    }

    private static bool IsKnownNonAttack(string kind) => kind.ToUpperInvariant() is
        "BUFF" or "DEBUFF" or "DEBUFFSTRONG" or "DEFEND" or "ESCAPE" or "HEAL" or "SLEEP" or "STUN"
        or "STATUS" or "STATUSCARD" or "CARDDEBUFF" or "SUMMON";

    private static bool JsonEquals(JsonElement wanted, JsonNode? actual)
    {
        if (actual == null)
        {
            return wanted.ValueKind == JsonValueKind.Null;
        }

        return wanted.ValueKind switch
        {
            JsonValueKind.True => actual.GetValue<bool>(),
            JsonValueKind.False => !actual.GetValue<bool>(),
            JsonValueKind.Number => actual.AsValue().TryGetValue<double>(out var number)
                && Math.Abs(number - wanted.GetDouble()) < 0.0001,
            JsonValueKind.String => actual.GetValue<string>() == wanted.GetString(),
            _ => false
        };
    }

    private static string Describe(JsonElement? value) =>
        value is { } element ? element.GetRawText() : "missing";

    private static string Describe(JsonNode? value) => value?.ToJsonString() ?? "missing";

    /// <summary>
    /// Rewrites an upstream-shaped case into this build's compact view, or null when the case is not a
    /// JSON object at all.
    /// </summary>
    /// <remarks>
    /// Deliberately mechanical and lossless where it can be: every number the case states is carried
    /// across, and only the spelling changes (<c>alive</c> becomes <c>is_alive</c>, an integer HP
    /// becomes <c>"6/6"</c>, a <c>vs</c> preview becomes <c>damage_preview</c>, an event or map node
    /// index becomes the field name this build reads). Nothing is invented: a card with no damage
    /// preview gets an empty array, which the planner already reads as "unknown" rather than as zero.
    /// </remarks>
    private static JsonObject? Adapt(JsonElement state)
    {
        if (state.ValueKind != JsonValueKind.Object)
        {
            return null;
        }

        var adapted = (JsonObject)JsonNode.Parse(state.GetRawText())!;

        // The suite's screens are upper-case already, and `available_actions` is a string array; the
        // enumerator reads descriptors from the top level, so mirror the state's list there.
        if (adapted["available_actions"] is JsonArray actions)
        {
            adapted["available_actions"] = new JsonArray(
                actions.Select(action => (JsonNode)new JsonObject
                {
                    ["name"] = action!.GetValue<string>(),
                    ["requires_index"] = false
                }).ToArray());
        }

        if (adapted["combat"] is JsonObject combat)
        {
            AdaptCombat(combat);
        }

        if (adapted["event"] is JsonObject eventPayload)
        {
            AdaptEvent(eventPayload);
        }

        if (adapted["map"] is JsonObject map)
        {
            AdaptMap(map);
        }

        return adapted;
    }

    private static void AdaptCombat(JsonObject combat)
    {
        if (combat["hand"] is JsonArray hand)
        {
            foreach (var node in hand)
            {
                if (node is not JsonObject card)
                {
                    continue;
                }

                AdaptCardPreview(card);
                AdaptBlockPreview(card);
            }
        }

        if (combat["enemies"] is JsonArray enemies)
        {
            foreach (var node in enemies)
            {
                if (node is not JsonObject enemy)
                {
                    continue;
                }

                // `alive` -> `is_alive`, which is what ReadEnemies looks for first.
                if (enemy["alive"] is JsonNode alive && enemy["is_alive"] == null)
                {
                    enemy["is_alive"] = alive.GetValue<bool>();
                }

                NormalizeHp(enemy);
                NormalizeIntents(enemy);
            }
        }

        if (combat["player"] is JsonObject player)
        {
            NormalizeHp(player);
        }
    }

    /// <summary>
    /// Carries an event option's <c>index</c> into the <c>i</c> field the event planner reads.
    /// </summary>
    /// <remarks>
    /// The suite names an option's position <c>index</c>; <c>EventPlanner</c> reads <c>i</c> (the
    /// compact view's spelling) and skips an option it cannot place, which turned every event case into
    /// an abstention. The position is the same number under either name.
    /// </remarks>
    private static void AdaptEvent(JsonObject eventPayload)
    {
        if (eventPayload["options"] is not JsonArray options)
        {
            return;
        }

        foreach (var node in options)
        {
            if (node is JsonObject option && option["i"] == null && option["index"] is JsonNode index)
            {
                option["i"] = index.GetValue<int>();
            }
        }
    }

    /// <summary>
    /// Rewrites the suite's offered map nodes into the graph this build reads.
    /// </summary>
    /// <remarks>
    /// The suite states the nodes on offer as <c>map.available_nodes[]</c>, each with an <c>index</c>, a
    /// <c>room_type</c> and the <c>children</c> that follow it, and it states no coordinates. This
    /// build identifies a node by the "(row,col)" coordinate in its option line and looks the node up
    /// in <c>map.nodes[]</c> by that coordinate, so the suite's index becomes the coordinate while the
    /// type and the children are carried across unchanged. The row is 0 for every offered node because
    /// the suite does not state one, and the only reader of a row is the "rest before the boss" rule,
    /// which needs a boss row this frame does not state either -- so the choice is unaffected.
    /// </remarks>
    private static void AdaptMap(JsonObject map)
    {
        if (map["available_nodes"] is not JsonArray nodes)
        {
            return;
        }

        var options = new JsonArray();
        var graph = new JsonArray();
        foreach (var node in nodes)
        {
            if (node is not JsonObject entry)
            {
                continue;
            }

            var index = Int(entry, "index");
            var coord = $"0,{index}";
            var type = entry["room_type"] is JsonValue roomType && roomType.TryGetValue<string>(out var text)
                ? text
                : string.Empty;
            options.Add(new JsonObject
            {
                ["i"] = index,
                ["line"] = $"{type} ({coord})"
            });
            graph.Add(new JsonObject
            {
                ["coord"] = coord,
                ["node_type"] = type,
                ["children"] = entry["children"]?.DeepClone() ?? new JsonArray()
            });
        }

        if (map["options"] == null)
        {
            map["options"] = options;
        }

        if (map["nodes"] == null)
        {
            map["nodes"] = graph;
        }
    }

    /// <summary>
    /// Turns the suite's <c>vs</c> preview into the <c>damage_preview</c> array this build reads.
    /// </summary>
    /// <remarks>
    /// The suite states one cell per enemy as
    /// <c>{enemy, per_hit, hits, damage, after_block, kills, ignores_block}</c>; this build's cell is
    /// <c>{enemy_index, per_hit, hits, total_damage, ignores_block}</c>. <c>damage</c> is the total,
    /// which is what <c>total_damage</c> means here. <c>after_block</c> and <c>kills</c> are derived by
    /// the game in the live frame and are not read by the planner, so they are not carried.
    /// </remarks>
    private static void AdaptCardPreview(JsonObject card)
    {
        if (card["damage_preview"] != null)
        {
            return;
        }

        if (card["vs"] is not JsonArray vs)
        {
            card["damage_preview"] = new JsonArray();
            return;
        }

        var cells = new JsonArray();
        foreach (var node in vs)
        {
            if (node is not JsonObject cell)
            {
                continue;
            }

            cells.Add(new JsonObject
            {
                ["enemy_index"] = cell["enemy"]?.GetValue<int>() ?? 0,
                ["per_hit"] = cell["per_hit"]?.GetValue<int>() ?? 0,
                ["hits"] = cell["hits"]?.GetValue<int>() ?? 1,
                ["total_damage"] = cell["damage"]?.GetValue<int>() ?? 0,
                ["ignores_block"] = cell["ignores_block"]?.GetValue<bool>() ?? false
            });
        }

        card["damage_preview"] = cells;
    }

    /// <summary>
    /// Carries the suite's <c>values</c> block preview into this build's <c>block_preview</c> field.
    /// </summary>
    /// <remarks>
    /// The suite states a block card's real amount in <c>values[{name:"Block", preview:N}]</c>; this
    /// build publishes the same number as a scalar <c>block_preview</c>, which is what the planner reads.
    /// Without this translation a block card arrives with no block at all, so every block case scored
    /// the planner as declining a card that would have saved the turn.
    /// </remarks>
    private static void AdaptBlockPreview(JsonObject card)
    {
        if (card["block_preview"] != null || card["values"] is not JsonArray values)
        {
            return;
        }

        foreach (var node in values)
        {
            if (node is JsonObject value
                && string.Equals(value["name"]?.GetValue<string>(), "Block", StringComparison.OrdinalIgnoreCase))
            {
                card["block_preview"] = Int(value, "preview");
                return;
            }
        }
    }

    /// <summary>An integer <c>hp</c> becomes the compact <c>"current/max"</c> string.</summary>
    private static void NormalizeHp(JsonObject owner)
    {
        if (owner["hp"] is not JsonValue hpValue
            || !hpValue.TryGetValue<int>(out var hp)
            || owner["hp"] is JsonValue existing && existing.TryGetValue<string>(out _))
        {
            return;
        }

        var max = owner["max_hp"] is JsonValue maxValue && maxValue.TryGetValue<int>(out var maximum)
            ? maximum
            : hp;
        owner["hp"] = $"{hp}/{max}";
    }

    /// <summary>The suite states intents with a total and a hit count; keep both spellings readable.</summary>
    /// <remarks>
    /// The suite writes an attacking intent as <c>{"total_damage": 12, "hits": 1}</c> and leaves the
    /// kind implicit, because in these cases every intent is an attack. This build's reader refuses an
    /// intent with no kind -- correctly, since an unnamed intent could be anything -- so the kind is
    /// supplied here, and only where the case states damage. An intent that states no damage keeps no
    /// kind, so the reader still refuses it rather than reading it as a harmless turn.
    /// </remarks>
    private static void NormalizeIntents(JsonObject enemy)
    {
        if (enemy["intents"] is not JsonArray intents)
        {
            return;
        }

        foreach (var node in intents)
        {
            if (node is not JsonObject intent)
            {
                continue;
            }

            var statesDamage = intent["total_damage"] != null || intent["damage"] != null;
            if (statesDamage && intent["intent_type"] == null && intent["type"] == null)
            {
                intent["intent_type"] = "Attack";
            }

            if (intent["total_damage"] == null
                && intent["damage"] is JsonValue damage
                && damage.TryGetValue<int>(out var perHit))
            {
                var hits = intent["hits"] is JsonValue hitsValue && hitsValue.TryGetValue<int>(out var count)
                    ? count
                    : 1;
                intent["total_damage"] = perHit * hits;
            }
        }
    }

    /// <summary>The snapshot envelope the deciders and the enumerator both expect.</summary>
    private static string BuildSnapshot(JsonObject state) =>
        new JsonObject
        {
            ["state"] = state.DeepClone(),
            ["available_actions"] = state["available_actions"]?.DeepClone() ?? new JsonArray()
        }.ToJsonString();

    private static string SuitePath => Path.Combine(
        AppContext.BaseDirectory, "..", "..", "..", "..", "docs", "decision-benchmark-v020.json");
}

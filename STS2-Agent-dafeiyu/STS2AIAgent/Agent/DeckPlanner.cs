using System.Text.Json;
using System.Text.RegularExpressions;

namespace STS2AIAgent.Agent;

/// <summary>
/// Builds a deck rather than collecting cards: every offer is scored by the marginal value it adds to
/// the deck that already exists.
/// </summary>
/// <remarks>
/// The first version of this planner was a static tier list plus a deck-size penalty, ported from
/// <c>dbyrne/ClawTheSpire</c>. It answered "is this card good" while the deckbuilding question is
/// "does this deck need this part today", so it took a rare it could not use and skipped a common that
/// fixed its curve. Two community guides were read for the shape of the real rule --
/// <c>slaythespire2.com.co</c>'s take-or-skip framework and <c>spirebuilds.com</c>'s beginner
/// mistakes -- and both state it in numbers:
///
/// <list type="bullet">
/// <item><b>Jobs, in order: damage, then the answer, then lubricant, then a keystone.</b> The ladder
/// resets each act. A deck that cannot kill a ~60 HP act-1 fight in about two turns takes damage
/// whatever else is offered; one with damage and no block takes block.</item>
/// <item><b>Curve matters.</b> A 3-energy turn supports roughly one expensive card plus two cheap
/// actions, so a deck of 2-cost cards plays one card a turn and leaves energy on the table.</item>
/// <item><b>Size is a cost, not a goal.</b> 20-30 cards is the useful band and above ~35 is too many;
/// a 10-card deck sees any specific card about every other shuffle, a 20-card deck about every fourth.
/// Skipping is the cheapest removal in the game.</item>
/// </list>
///
/// <para>
/// The score is an explicit sum of terms -- damage against the deck's own damage card, block against
/// its own block card, area damage, draw, energy, scaling, self-damage, the conditional-hand penalty,
/// the cost curve and size -- and every term is written into the reason so a decision can be read
/// without re-deriving it. Skip is a candidate like any other: it wins whenever no offer clears the bar
/// the deck states, and it is reported with the same itemised reason.
/// </para>
///
/// <para>
/// What the score deliberately does not do: it does not treat the starter tag as a bonus. A starter is
/// only the card a real card replaces (<see cref="CardLibrary.Card.ReplacesStarter"/>), which is what
/// the exhaustion prompt needs; in the reward score a basic Strike is worth exactly its damage, so it
/// loses to any card that beats the starter baseline. Paying the starter itself a premium made a sixth
/// Strike outrank a real attack, which is the bug <see cref="BasicStrikeDoesNotOutrankReliableDamageImprovement"/>
/// pins.
/// </para>
///
/// Card type, cost and effect come from <see cref="CardLibrary"/>, which reads the catalogue this mod
/// already embeds. That is what makes "does this deck need damage or block" answerable: the deck's own
/// ids are classified by the same table.
/// </remarks>
internal static class DeckPlanner
{
    /// <summary>The chosen reward: a card option, a skip, or null when the frame is not a card reward.</summary>
    internal readonly record struct Pick(JevOption? Chosen, int Score, string Reason);

    /// <summary>What one card does for a deck.</summary>
    [Flags]
    internal enum Job
    {
        None = 0,
        Damage = 1,
        Block = 2,

        /// <summary>Draw or energy: what lets the rest of the hand be played.</summary>
        Lubricant = 4,

        /// <summary>Scaling that wins the long fight: strength, powers that compound, doubling.</summary>
        Keystone = 8,

        /// <summary>A card that hurts the deck: a curse or a status that is never playable.</summary>
        Burden = 16
    }

    /// <summary>How much of the deck is in each job, and how its costs are distributed.</summary>
    /// <remarks>
    /// <see cref="StarterDamage"/> / <see cref="StarterBlock"/> count the starter cards of each job.
    /// They are the baseline the deck is measured against, never a reason to take a card: a deck of
    /// five Strikes and four Defends is a placeholder, and what matters is whether an offer beats those
    /// numbers.
    ///
    /// <see cref="HasExhaustSource"/> / <see cref="HasHpLossSource"/> say whether the deck can fire the
    /// trigger an engine card waits for. Without one, Feel No Pain / Dark Embrace / Rupture do nothing.
    /// </remarks>
    internal readonly record struct DeckShape(
        int Size,
        int Damage,
        int Block,
        int Lubricant,
        int Keystone,
        int Expensive,
        int Picked = 0,
        int PickedDamage = 0,
        int PickedBlock = 0,
        int StarterDamage = 0,
        int StarterBlock = 0,
        bool HasExhaustSource = false,
        bool HasHpLossSource = false)
    {
        /// <summary>Every damage card over every card: what the deck holds, starters included.</summary>
        public double DamageShare => Size == 0 ? 0 : (double)Damage / Size;

        /// <summary>Every block card over every card, on the same basis.</summary>
        public double BlockShare => Size == 0 ? 0 : (double)Block / Size;

        /// <summary>
        /// The damage share of the cards this run actually picked, or the plain share when it has
        /// picked too few for the question to mean anything.
        /// </summary>
        /// <remarks>
        /// Kept as a fact about the deck. The marginal score reads <see cref="DeckFacts"/> instead,
        /// because a share of the whole deck says what the deck was built from and a starting Ironclad
        /// deck reads 60% damage before the run adds a card.
        /// </remarks>
        public double EffectiveDamageShare => Picked >= SaturationFloor
            ? (double)PickedDamage / Picked
            : DamageShare;

        /// <summary>The block share on the same picked-cards basis.</summary>
        public double EffectiveBlockShare => Picked >= SaturationFloor
            ? (double)PickedBlock / Picked
            : BlockShare;
    }

    /// <summary>
    /// How many cards a run must have picked before "already saturated" describes a deck rather than
    /// a starter set.
    /// </summary>
    private const int SaturationFloor = 4;

    // ---------------------------------------------------------------------------------------------
    // Marginal-value constants. Each is a price in points, stated in the units the guides use so it
    // can be argued with rather than tuned. A card's score is the sum of the terms below.
    // ---------------------------------------------------------------------------------------------

    /// <summary>
    /// One point of damage above the deck's own average damage card. A starter deck's damage cards
    /// average 6.3, so a 10-damage card is worth about +37 to it: "better than what I already draw" is
    /// the dominant term, which is what makes a real attack beat a sixth Strike.
    /// </summary>
    private const int DamagePoint = 10;

    /// <summary>
    /// One point of block above the deck's own average block card. Defend gives 5 block for 1 energy
    /// where Strike gives 6 damage, so block is priced at 5/6 of damage.
    /// </summary>
    private const int BlockPoint = 7;

    /// <summary>A card drawn is a card played: one draw is worth about one and a half energy.</summary>
    private const int DrawPoint = 15;

    /// <summary>Energy is the scarcest resource; one extra energy buys a whole extra play.</summary>
    private const int EnergyPoint = 25;

    /// <summary>Self-damage is a real cost in a run that has to reach the boss with its HP intact.</summary>
    private const int HpPoint = 6;

    /// <summary>The first area attack changes every multi-enemy fight, which is a role, not a number.</summary>
    private const int AreaRole = 60;

    /// <summary>
    /// A card that only works in a hand shape the player does not control (Clash: no Defends in hand)
    /// is one role weaker than its damage suggests. It is a penalty, not a veto: a 14-damage Clash is
    /// still a 14-damage card, it just is not worth paying a full slot for on price alone.
    /// </summary>
    private const int ConditionalPenalty = 60;

    /// <summary>A 0-cost card slots into leftover energy, so it is never a wasted draw.</summary>
    private const int FreeBonus = 10;

    /// <summary>
    /// Per energy above 1, once the deck is big enough for the turn to be the constraint: a 3-cost card
    /// in a deck with no energy cards eats a whole turn.
    /// </summary>
    private const int OverCurvePoint = 20;

    /// <summary>One more card past the ~35 a deck can still draw through.</summary>
    private const int SizePenalty = 50;

    /// <summary>A card that fills a hole the deck has is measured against this bar, not the size bar.</summary>
    private const int RoleBar = 30;

    /// <summary>Filling a hole is worth this much: it is the difference between a deck that works and one that does not.</summary>
    private const int RoleBonus = 40;

    /// <summary>A quarter of the deck at 2+ energy is when the cheap half starts to matter.</summary>
    private const double ThinCheapShare = 0.25;

    /// <summary>Damage at or above this is "reliable": it kills a small enemy without help.</summary>
    private const int ReliableDamage = 8;

    /// <summary>A reliable attack is worth a step over chip damage at the same number.</summary>
    private const int ReliableBonus = 5;

    /// <summary>Below this size the deck plays most of its hand anyway, so cost is not yet a constraint.</summary>
    private const int PerEnergyFloor = 15;

    /// <summary>An engine card that is fed is worth this base plus its feeders.</summary>
    private const int EngineBase = 25;

    /// <summary>Each card that feeds an engine is worth this much to it.</summary>
    private const int EnginePerFeeder = 7;

    /// <summary>An engine needs at least this many feeders before it does anything at all.</summary>
    private const int EngineFeeders = 2;

    /// <summary>
    /// Scores every offered card against the deck that already exists and returns the best, or a skip.
    /// </summary>
    /// <remarks>
    /// <paramref name="options"/> supplies the executable ids, so the pick is always an action the
    /// bridge accepts. <paramref name="deckCardIds"/> is the caller's deck when it has one; the frame's
    /// <c>run.deck</c> is the fallback.
    /// </remarks>
    internal static Pick Choose(
        string snapshotJson,
        List<JevOption> options,
        IReadOnlyList<string>? deckCardIds = null)
    {
        if (!TryReadOffers(snapshotJson, out var offers, out var frameDeck) || offers.Count == 0)
        {
            return new Pick(null, int.MinValue, "not a card reward");
        }

        var deck = deckCardIds is { Count: > 0 } ? deckCardIds : frameDeck;
        var shape = Analyze(deck);
        var facts = Facts(deck);
        var bar = Threshold(shape.Size);

        var best = (Option: (JevOption?)null, Value: default(CardValue), Bar: bar);
        foreach (var offer in offers)
        {
            var option = options.FirstOrDefault(candidate =>
                string.Equals(candidate.Id, offer.Id, StringComparison.Ordinal));
            if (option == null)
            {
                continue;
            }

            var card = CardLibrary.Lookup(offer.CardId, offer.Text);
            var value = TriggerWithoutSource(card, shape) is { } missingTrigger
                ? new CardValue(0, false, true,
                    $"{offer.CardId} needs {missingTrigger}, which this deck cannot produce")
                : Value(card, offer.Text, facts);

            if (best.Option == null || value.Score > best.Value.Score)
            {
                best = (option, value, value.FillsRole ? RoleBar : bar);
            }
        }

        if (best.Option == null)
        {
            return new Pick(null, int.MinValue, "no offered card matches an option");
        }

        // Skipping is only an answer once the offers are actually dealt. A reward screen that has not
        // revealed its cards yet offers skip_reward_cards, but taking it there ends nothing -- the frame
        // stays put. Measured on the 2026-12-03 run, the planner answered skip on such a frame and the
        // model answered "claim the reward first"; the two traded those answers for 31 requests without
        // the run advancing. An undealt screen is not this planner's question.
        if (!offers.Any(offer => offer.Dealt))
        {
            return new Pick(null, best.Value.Score, "the reward cards are not dealt yet");
        }

        if (best.Value.Worth(best.Bar))
        {
            return new Pick(best.Option, best.Value.Score, best.Value.Reason);
        }

        // The skip has to be the action that actually consumes the reward. `skip_reward_cards` does
        // not on this build: the frame comes back with the card row still claimable and the offers
        // empty, so the next frame claims it again and the pick reappears -- measured on the
        // 2026-12-03 run as eighteen claim/skip pairs on two alternating state fingerprints.
        // `resolve_rewards:-1` is the documented "decline this card reward and finish" command.
        var skip = options.FirstOrDefault(candidate =>
                string.Equals(candidate.Id, "resolve_rewards:skip", StringComparison.Ordinal))
            ?? options.FirstOrDefault(candidate =>
                string.Equals(candidate.Action, "skip_reward_cards", StringComparison.Ordinal));
        if (skip == null)
        {
            // No way to decline, and the best card is an explicit refusal: abstain rather than take it.
            return best.Value.Rejected
                ? new Pick(null, best.Value.Score, best.Value.Reason)
                : new Pick(best.Option, best.Value.Score, best.Value.Reason);
        }

        return new Pick(skip, best.Value.Score,
            $"skip: {best.Value.Reason}; it does not clear the {best.Bar} a {shape.Size}-card deck needs");
    }

    /// <summary>
    /// The score a card must beat to be worth a slot. Higher as the deck grows, because every addition
    /// makes the good cards rarer: 10 cards sees one card every other shuffle, 20 every fourth.
    /// </summary>
    internal static int Threshold(DeckShape shape) => Threshold(shape.Size);

    /// <summary>The size bar on its own, for callers that only have a card count.</summary>
    internal static int Threshold(int size) => size switch
    {
        >= 35 => 95,
        >= 30 => 85,
        >= 25 => 70,
        >= 20 => 55,
        >= 15 => 45,
        _ => 30
    };

    /// <summary>
    /// The facts a marginal score reads from the deck, as counts and averages rather than shares.
    /// </summary>
    /// <remarks>
    /// <see cref="AverageDamage"/> is what makes "better than my own cards" a comparison instead of a
    /// constant: the starter deck averages 6.3 damage per damage card, so a 10-damage card is +37 and
    /// a second Strike is -3. Past <see cref="PerEnergyFloor"/> cards the average is taken per energy,
    /// because from that size on a turn is the constraint and a 2-cost card has to pay for the turn it
    /// eats.
    ///
    /// <see cref="ExhaustFeeders"/> and <see cref="HpLossFeeders"/> count the cards that can fire an
    /// engine's trigger. An engine with none of them is a dead slot, not a scaling card.
    /// </remarks>
    internal readonly record struct DeckFacts(
        int Size,
        int DamageCards,
        int BlockCards,
        int DrawCards,
        int EnergyCards,
        int AreaCards,
        int KeystoneCards,
        int ReliableDamageCards,
        int ExpensiveCards,
        int ExhaustFeeders,
        int HpLossFeeders,
        double AverageDamage,
        double AverageBlock,
        bool PerEnergy);

    /// <summary>One offer's worth to one deck, itemised.</summary>
    internal readonly record struct CardValue(int Score, bool FillsRole, bool Rejected, string Reason)
    {
        /// <summary>Whether the score clears the bar this card is measured against.</summary>
        public bool Worth(int bar) => !Rejected && Score > bar;
    }

    /// <summary>Reads the deck's facts once, so every offer is scored against the same numbers.</summary>
    internal static DeckFacts Facts(IReadOnlyList<string> deck)
    {
        var size = deck.Count;
        var perEnergy = size >= PerEnergyFloor;
        int damage = 0, block = 0, draw = 0, energy = 0, area = 0, keystone = 0;
        int reliable = 0, expensive = 0, exhaust = 0, hpLoss = 0;
        double damageSum = 0, blockSum = 0;
        var damageCount = 0;
        var blockCount = 0;

        foreach (var id in deck)
        {
            var card = CardLibrary.Lookup(id, string.Empty);
            var numbers = ReadNumbers(card.Effect, string.Empty);

            if (numbers.Damage > 0)
            {
                damage++;
                damageSum += perEnergy ? (double)numbers.Damage / Math.Max(1, card.Cost) : numbers.Damage;
                damageCount++;
                if (!card.ReplacesStarter && numbers.Damage >= ReliableDamage && !numbers.Conditional)
                {
                    reliable++;
                }
            }

            if (numbers.Block > 0)
            {
                block++;
                blockSum += perEnergy ? (double)numbers.Block / Math.Max(1, card.Cost) : numbers.Block;
                blockCount++;
            }

            if (numbers.Draw > 0) draw++;
            if (numbers.Energy > 0) energy++;
            if (numbers.Area) area++;
            if (numbers.Strength > 0) keystone++;
            if (card.Cost >= 2) expensive++;

            // The source side of a payoff: a card that exhausts or costs HP is what fires the trigger
            // an engine waits for. The engine itself is not its own feeder.
            if (card.Engine == null && CardLibrary.HasExhaustSource(card.Effect)) exhaust++;
            if (numbers.HpLoss > 0) hpLoss++;
        }

        return new DeckFacts(size, damage, block, draw, energy, area, keystone, reliable, expensive,
            exhaust, hpLoss,
            damageCount == 0 ? 0 : damageSum / damageCount,
            blockCount == 0 ? 0 : blockSum / blockCount,
            perEnergy);
    }

    /// <summary>
    /// What one offer is worth to this deck, as an explicit sum of axes.
    /// </summary>
    /// <remarks>
    /// <see cref="CardValue.Rejected"/> is an explicit refusal, not a low score: a burden is "do not
    /// take this" rather than "this is worth very little". Everything else is a number, and the reason
    /// lists the axes that produced it.
    /// </remarks>
    internal static CardValue Value(CardLibrary.Card card, string offerText, DeckFacts facts)
    {
        var numbers = ReadNumbers(card.Effect, offerText);
        var axes = new List<string>();
        var fills = new List<string>();

        if (card.Jobs.HasFlag(Job.Burden))
        {
            return new CardValue(-1000, false, true, $"{card.Id}: burden, it dilutes every future draw");
        }

        if (card.Engine is { } engine)
        {
            var feeders = engine == CardLibrary.ExhaustEngine ? facts.ExhaustFeeders : facts.HpLossFeeders;
            var worth = EngineBase + (EnginePerFeeder * feeders);
            return new CardValue(worth, true, false,
                $"{card.Id}: {engine} engine fed by {feeders} cards +{worth}");
        }

        if (numbers.IsEmpty)
        {
            return new CardValue(0, false, false, $"{card.Id}: no job this build can read");
        }

        var score = 0;

        if (numbers.Damage > 0)
        {
            var scale = facts.PerEnergy ? Math.Max(1, card.Cost) : 1;
            var points = DamagePoint * (int)Math.Round(numbers.Damage / (double)scale - facts.AverageDamage);
            score += points;
            axes.Add($"damage {points:+0;-0}");
            if (facts.DamageCards == 0) fills.Add("damage");
            if (numbers.Damage >= ReliableDamage)
            {
                score += ReliableBonus;
                axes.Add($"reliable +{ReliableBonus}");
            }

            // The first area attack is a role of its own: it is the answer to the fight with three
            // enemies, and no amount of single-target damage substitutes for it. It only counts once
            // the deck already has reliable single-target damage to fall back on.
            if (numbers.Area && facts.AreaCards == 0 && facts.ReliableDamageCards >= 2)
            {
                score += AreaRole;
                fills.Add("area");
                axes.Add($"area role +{AreaRole}");
            }
        }

        if (numbers.Block > 0)
        {
            var scale = facts.PerEnergy ? Math.Max(1, card.Cost) : 1;
            var points = BlockPoint * (int)Math.Round(numbers.Block / (double)scale - facts.AverageBlock);
            score += points;
            axes.Add($"block {points:+0;-0}");
            if (facts.BlockCards == 0)
            {
                score += RoleBonus;
                fills.Add("block");
                axes.Add($"block role +{RoleBonus}");
            }
        }

        if (numbers.Draw > 0)
        {
            var points = DrawPoint * numbers.Draw * (facts.DrawCards == 0 ? 2 : 1);
            score += points;
            axes.Add($"draw +{points}");
            if (facts.DrawCards == 0) fills.Add("draw");
        }

        if (numbers.Energy > 0)
        {
            var points = EnergyPoint * numbers.Energy * (facts.EnergyCards == 0 ? 2 : 1);
            score += points;
            axes.Add($"energy +{points}");
            if (facts.EnergyCards == 0) fills.Add("energy");
        }

        if (numbers.Strength > 0)
        {
            // The keystone step is last and conditional: scaling is only worth a slot once the deck can
            // survive long enough to use it. "Survive" is the guide's three-offence-to-two-defence
            // balance, so it needs a quarter of the deck dealing damage and a sixth blocking.
            var survivable = facts.DamageCards >= 0.25 * facts.Size && facts.BlockCards >= 0.15 * facts.Size;
            if (survivable)
            {
                score += 10 * numbers.Strength;
                axes.Add($"scaling +{10 * numbers.Strength}");
                if (facts.KeystoneCards == 0) fills.Add("scaling");
            }
            else
            {
                axes.Add("scaling waits until the deck can survive");
            }
        }

        if (numbers.HpLoss > 0)
        {
            var points = -HpPoint * numbers.HpLoss;
            score += points;
            axes.Add($"self-damage {points}");
        }

        if (numbers.Conditional)
        {
            score -= ConditionalPenalty;
            axes.Add($"conditional -{ConditionalPenalty}");
        }

        if (card.Cost == 0)
        {
            score += FreeBonus;
            axes.Add($"free +{FreeBonus}");
        }

        if (card.Cost >= 2 && facts.PerEnergy && facts.EnergyCards == 0)
        {
            var points = -OverCurvePoint * (card.Cost - 1);
            score += points;
            axes.Add($"over-curve {points}");
        }

        if (card.Cost <= 1 && facts.Size >= PerEnergyFloor
            && (double)facts.ExpensiveCards / facts.Size >= ThinCheapShare)
        {
            score += RoleBonus;
            fills.Add("cheap");
            axes.Add($"cheap role +{RoleBonus}");
        }

        if (fills.Count == 0 && facts.Size >= 35)
        {
            score -= SizePenalty;
            axes.Add($"size -{SizePenalty}");
        }

        var reason = $"{card.Id}: {string.Join(", ", axes)} = {score}"
            + (fills.Count > 0 ? $" (fills {string.Join("+", fills)})" : string.Empty);
        return new CardValue(score, fills.Count > 0, false, reason);
    }

    /// <summary>
    /// The numbers a card's own text states. Only what the text says is read; a "?" amount is left as
    /// zero rather than guessed, which is why Body Slam contributes nothing to a damage total.
    /// </summary>
    internal readonly record struct Numbers(
        int Damage,
        int Block,
        int Draw,
        int Energy,
        int HpLoss,
        int Strength,
        bool Area,
        bool Conditional)
    {
        /// <summary>No readable number and no readable shape: the card states no job this build can price.</summary>
        public bool IsEmpty => Damage == 0 && Block == 0 && Draw == 0 && Energy == 0 && Strength == 0;
    }

    /// <summary>
    /// Reads the larger of the two texts' numbers, so a localized offer line can supply a value the
    /// catalogue's effect column states only as a name.
    /// </summary>
    internal static Numbers ReadNumbers(string effect, string offerText)
    {
        var fromEffect = NumbersOf(effect);
        var fromOffer = NumbersOf(offerText);
        return new Numbers(
            Math.Max(fromEffect.Damage, fromOffer.Damage),
            Math.Max(fromEffect.Block, fromOffer.Block),
            Math.Max(fromEffect.Draw, fromOffer.Draw),
            Math.Max(fromEffect.Energy, fromOffer.Energy),
            Math.Max(fromEffect.HpLoss, fromOffer.HpLoss),
            Math.Max(fromEffect.Strength, fromOffer.Strength),
            fromEffect.Area || fromOffer.Area,
            fromEffect.Conditional || fromOffer.Conditional);
    }

    private static Numbers NumbersOf(string text)
    {
        if (string.IsNullOrWhiteSpace(text))
        {
            return default;
        }

        var damage = 0;
        foreach (Match match in DamageText.Matches(text))
        {
            var amount = int.Parse(match.Groups["n"].Value);
            var start = match.Index + match.Length;
            var tail = text.Substring(start, Math.Min(16, text.Length - start));
            damage += amount * (HitCount.IsMatch(tail) ? 2 : 1);
        }

        return new Numbers(
            damage,
            Total(BlockText, text),
            Total(DrawText, text),
            Total(EnergyText, text),
            Total(HpLossText, text),
            Total(StrengthText, text),
            AreaText.IsMatch(text),
            ConditionalText.IsMatch(text));
    }

    private static int Total(Regex pattern, string text)
    {
        var total = 0;
        foreach (Match match in pattern.Matches(text))
        {
            total += int.Parse(match.Groups["n"].Value);
        }

        return total;
    }

    private static readonly Regex DamageText = new(
        @"(?:造成|deal)\s*(?<n>[0-9]+)\s*(?:点伤害|damage)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>"twice" after a damage clause: the card hits twice for the stated amount.</summary>
    private static readonly Regex HitCount = new(
        @"两次|2\s*(?:times|次)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex BlockText = new(
        @"(?:获得|gain)\s*(?<n>[0-9]+)\s*(?:点格挡|block)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex DrawText = new(
        @"(?:抽|draw)\s*(?<n>[0-9]+)\s*(?:张牌|cards?)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex EnergyText = new(
        @"(?:获得|gain)\s*(?<n>[0-9]+)\s*(?:点能量|energy)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex HpLossText = new(
        @"(?:失去|lose)\s*(?<n>[0-9]+)\s*(?:点生命|hp)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex StrengthText = new(
        @"(?:获得|gain)\s*(?<n>[0-9]+)\s*(?:点力量|strength)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex AreaText = new(
        @"all enemies|所有敌人",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>
    /// A restriction on when the card may be played ("only when your hand has no Defends"). It is a
    /// real cost: the player cannot control the hand shape the card needs, so it is priced below a card
    /// that always works, which is what stops a 0-cost Clash from being taken on price alone.
    /// </summary>
    private static readonly Regex ConditionalText = new(
        @"只能|\bonly\b",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>
    /// The trigger this offer's payoff depends on but the deck cannot produce, or null when the deck
    /// carries the source (or the card needs no trigger).
    /// </summary>
    /// <remarks>
    /// These cards are payoffs for a mechanic, not standalone value. "Whenever a card is exhausted"
    /// does nothing in a deck with no exhaust; "whenever you lose HP from a card" does nothing without
    /// a card that costs HP. Paying a slot for one of those is how a deck fills with cards that never
    /// fire, so the answer is skip until the source exists.
    ///
    /// This is the single gate for engine support: <see cref="Value"/> prices an engine once the gate
    /// has let it through, so there is one place that decides "supported" and one that decides "worth".
    /// </remarks>
    private static string? TriggerWithoutSource(CardLibrary.Card offer, DeckShape shape) => offer.Engine switch
    {
        CardLibrary.ExhaustEngine when !shape.HasExhaustSource => "a card that exhausts",
        CardLibrary.HpLossEngine when !shape.HasHpLossSource => "a card that costs HP",
        _ => null
    };

    /// <summary>Classifies a deck by the jobs its cards do and how many are expensive.</summary>
    internal static DeckShape Analyze(IReadOnlyList<string> deck)
    {
        var damage = 0;
        var block = 0;
        var lubricant = 0;
        var keystone = 0;
        var expensive = 0;
        var picked = 0;
        var pickedDamage = 0;
        var pickedBlock = 0;
        var starterDamage = 0;
        var starterBlock = 0;
        var hasExhaustSource = false;
        var hasHpLossSource = false;
        foreach (var id in deck)
        {
            var card = CardLibrary.Lookup(id, string.Empty);
            if (card.Jobs.HasFlag(Job.Damage)) damage++;
            if (card.Jobs.HasFlag(Job.Block)) block++;
            if (card.Jobs.HasFlag(Job.Lubricant)) lubricant++;
            if (card.Jobs.HasFlag(Job.Keystone)) keystone++;
            if (card.Cost >= 2) expensive++;

            // The source side of a payoff: a card that exhausts or costs HP is what makes the
            // corresponding engine worth a slot. The engine itself is not its own feeder.
            if (card.Engine == null && CardLibrary.HasExhaustSource(card.Effect)) hasExhaustSource = true;
            if (ReadNumbers(card.Effect, string.Empty).HpLoss > 0) hasHpLossSource = true;

            if (card.ReplacesStarter)
            {
                // A starter is the baseline, not a pick: it counts toward the deck's raw shares but
                // never toward "what this run chose". Its numbers are what an upgrade has to beat.
                if (card.Jobs.HasFlag(Job.Damage)) starterDamage++;
                if (card.Jobs.HasFlag(Job.Block)) starterBlock++;
                continue;
            }

            picked++;
            if (card.Jobs.HasFlag(Job.Damage)) pickedDamage++;
            if (card.Jobs.HasFlag(Job.Block)) pickedBlock++;
        }

        return new DeckShape(deck.Count, damage, block, lubricant, keystone, expensive,
            picked, pickedDamage, pickedBlock, starterDamage, starterBlock,
            hasExhaustSource, hasHpLossSource);
    }

    /// <summary>
    /// The tier of a card by its game id, for callers that rank cards without a deck context (a
    /// selection screen choosing which card to give up).
    /// </summary>
    /// <remarks>
    /// Derived from the same classification the reward scorer uses, so "worth taking as a reward" and
    /// "worth keeping in a discard prompt" cannot drift apart.
    /// </remarks>
    internal static int TierOfCardId(string cardId) => Tier(CardLibrary.Lookup(cardId, string.Empty));

    internal static int TierOf(string description)
    {
        if (string.IsNullOrWhiteSpace(description))
        {
            return 15;
        }

        return Tier(CardLibrary.Lookup(description, description));
    }

    /// <summary>
    /// A card's standing, for the screens that rank cards without a deck to compare against.
    /// </summary>
    /// <remarks>
    /// The first version of this method returned 70 for every Attack and 60 for every Skill, because
    /// having a job is not the same as being good at it. Measured consequence on the 2026-12-03 run: the
    /// exhaust prompt gave up a basic Strike (6 damage) at tier 70 while a real attack sat at the same
    /// tier, so "the least useful card" was decided by list order among equals -- the "it picks
    /// randomly" report.
    ///
    /// The starter cards are therefore pinned to the bottom by name, and a non-starter's standing comes
    /// from how much the catalogue says it does: the number of distinct jobs it performs, plus the
    /// premium for a card that replaces a starter. That is still a coarse ranking, which is why the
    /// reward screen does not use it -- it compares against the deck instead.
    /// </remarks>
    private static int Tier(CardLibrary.Card card)
    {
        if (card.Jobs.HasFlag(Job.Burden))
        {
            return 0;
        }

        if (card.ReplacesStarter)
        {
            // A Strike or a Defend: the card every deck is trying to stop drawing.
            return 30;
        }

        if (card.Jobs == Job.None)
        {
            return 15;
        }

        var jobs = 0;
        if (card.Jobs.HasFlag(Job.Damage)) jobs++;
        if (card.Jobs.HasFlag(Job.Block)) jobs++;
        if (card.Jobs.HasFlag(Job.Lubricant)) jobs++;
        if (card.Jobs.HasFlag(Job.Keystone)) jobs++;

        // One job is an ordinary card; each additional job is what makes a card worth keeping, and a
        // keystone is worth more than the others because it is what wins the long fight.
        var tier = jobs switch { 1 => 55, 2 => 75, _ => 90 };
        if (card.Jobs.HasFlag(Job.Keystone)) tier += 10;
        return Math.Min(100, tier);
    }

    /// <summary>
    /// One offered card. <see cref="Dealt"/> says whether the frame is actually asking for the pick
    /// now: a reward that still has to be claimed lists its cards but cannot be chosen from yet.
    /// </summary>
    private readonly record struct Offer(string Id, string CardId, string Text, bool Dealt);

    private static bool TryReadOffers(
        string snapshotJson,
        out List<Offer> offers,
        out IReadOnlyList<string> deck)
    {
        offers = [];
        deck = [];
        if (string.IsNullOrWhiteSpace(snapshotJson))
        {
            return false;
        }

        try
        {
            using var document = JsonDocument.Parse(snapshotJson);
            var root = document.RootElement;
            var state = root.TryGetProperty("state", out var nested) && nested.ValueKind == JsonValueKind.Object
                ? nested : root;
            if (state.ValueKind != JsonValueKind.Object
                || !state.TryGetProperty("run", out var run) || run.ValueKind != JsonValueKind.Object)
            {
                return false;
            }

            deck = ReadDeck(run);

            if (!state.TryGetProperty("reward", out var reward) || reward.ValueKind != JsonValueKind.Object
                || !reward.TryGetProperty("cards", out var cards) || cards.ValueKind != JsonValueKind.Array)
            {
                return false;
            }

            // A card reward is only choosable once it has been claimed: until then the frame lists the
            // cards but offers no pick, and answering "skip" there leaves the screen exactly as it was.
            var dealt = reward.TryGetProperty("pending_card_choice", out var pending)
                && pending.ValueKind == JsonValueKind.True;

            foreach (var card in cards.EnumerateArray())
            {
                if (card.ValueKind != JsonValueKind.Object
                    || !card.TryGetProperty("i", out var indexElement)
                    || !indexElement.TryGetInt32(out var index))
                {
                    continue;
                }

                var id = ReadString(card, "card_id") ?? string.Empty;
                var text = ReadString(card, "line") ?? ReadString(card, "resolved_rules_text") ?? string.Empty;
                offers.Add(new Offer($"choose_reward_card:{index}", id, text, dealt));
            }

            return offers.Count > 0;
        }
        catch (JsonException)
        {
            return false;
        }
    }

    /// <summary>
    /// The deck's card ids from <c>run.deck</c>. A compact frame stacks identical cards into one line
    /// with a <c>card_ids</c> array, so each id is repeated as many times as the line says.
    /// </summary>
    internal static IReadOnlyList<string> ReadDeck(JsonElement run)
    {
        if (!run.TryGetProperty("deck", out var deck) || deck.ValueKind != JsonValueKind.Array)
        {
            return [];
        }

        var ids = new List<string>();
        foreach (var entry in deck.EnumerateArray())
        {
            if (entry.ValueKind != JsonValueKind.Object)
            {
                continue;
            }

            var count = Math.Max(1, StackCount(ReadString(entry, "line") ?? string.Empty));
            if (entry.TryGetProperty("card_ids", out var cardIds) && cardIds.ValueKind == JsonValueKind.Array)
            {
                foreach (var id in cardIds.EnumerateArray())
                {
                    if (id.ValueKind == JsonValueKind.String && id.GetString() is { Length: > 0 } text)
                    {
                        for (var copy = 0; copy < count; copy++)
                        {
                            ids.Add(text);
                        }
                    }
                }

                continue;
            }

            if (ReadString(entry, "card_id") is { Length: > 0 } single)
            {
                for (var copy = 0; copy < count; copy++)
                {
                    ids.Add(single);
                }
            }
        }

        return ids;
    }

    /// <summary>The "×N" or "*N" count in a stacked deck line ("打击*5 [1费]..."), or 1 when absent.</summary>
    private static int StackCount(string line)
    {
        var match = StackedCount.Match(line);
        return match.Success && int.TryParse(match.Groups["n"].Value, out var count) ? count : 1;
    }

    private static readonly Regex StackedCount = new(
        @"(?:\*|×)\s*(?<n>[0-9]+)",
        RegexOptions.CultureInvariant);

    private static string? ReadString(JsonElement owner, string name) =>
        owner.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;
}

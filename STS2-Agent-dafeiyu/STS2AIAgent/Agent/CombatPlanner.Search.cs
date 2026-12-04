using System.Text;

namespace STS2AIAgent.Agent;

/// <summary>
/// Expands one candidate first play over the rest of the turn and scores where it ends.
/// </summary>
/// <remarks>
/// Split out of <see cref="CombatPlanner"/> to keep that file inside its line budget. The point of this
/// half is that every step is applied to the state the previous step left, not to the frame's preview:
/// a card's stated damage was computed for the board at the moment the frame was captured, so once Bash
/// has applied Vulnerable the next Strike is worth 9, not the 6 the frame still says.
///
/// The mechanisms advanced here are the ones this build can state exactly: Vulnerable (×1.5, applied
/// once), Strength (a flat per-hit delta), Dexterity and block, Weak, enemy block, multi-hit cards
/// (each hit rounded independently), and Rage's "gain block whenever you play an Attack" trigger.
/// Anything else is left to the frame's number rather than guessed.
/// </remarks>
internal static partial class CombatPlanner
{
    /// <summary>How deep one turn is searched. A hand is at most ten cards and energy bounds it.</summary>
    /// <remarks>
    /// Bounded for cost, not for correctness: every branch spends at least one energy or one card, so
    /// the search is finite, and six is above the longest line a starting deck can play.
    /// </remarks>
    private const int MaxLineDepth = 6;

    /// <summary>
    /// What one extra card in a line costs, so a tie between two equal positions goes to the shorter
    /// line instead of to whichever option the frame listed first.
    /// </summary>
    /// <remarks>
    /// Deliberately tiny: it only breaks ties, and must never outweigh a real board difference such as
    /// 1 point of enemy HP (which scores in the tens). After the last enemy dies every line scores the
    /// same, so this is what makes "Strike for the kill" beat "Defend, Defend, Strike for the kill".
    /// </remarks>
    private const double LineLengthCost = 0.01;

    /// <summary>
    /// A ceiling on expanded nodes for one candidate line.
    /// </summary>
    /// <remarks>
    /// Every distinct state is visited at most once (see <see cref="StateKey"/>), so the search is
    /// finite without this. The cap only stops a pathological hand -- ten zero-cost cards with energy
    /// to spare -- from spending a frame's budget on one option, and it is far above any line a real
    /// hand reaches, so it cannot truncate a decision this build makes.
    /// </remarks>
    private const int MaxExpansions = 50_000;

    /// <summary>
    /// The facts a line has established since the root frame: damage that actually reached HP, and the
    /// kills it caused.
    /// </summary>
    /// <remarks>
    /// Scored once, at the end, from this tally rather than from the last transition. Crediting only the
    /// final card made two orders of the same two attacks disagree -- "8 then 6" and "6 then 8" reach the
    /// same enemy HP but credited 8/24 against 6/22 for kill proximity -- so the same terminal position
    /// scored differently depending on which card happened to be last.
    /// </remarks>
    private readonly record struct Tally(
        int DamageThrough,
        int Kills,
        int BuffKills,
        int StrengthOnKills,
        int KilledEnemyIncoming,
        int RootHpTotal);

    /// <summary>
    /// The board after part of a turn, plus the turn-only facts a position cannot carry.
    /// </summary>
    /// <remarks>
    /// <see cref="PendingAttackBlock"/> is block a trigger such as Rage will grant for each Attack played
    /// after it, not block the player has. Keeping it off <see cref="CombatEvaluator.Position"/> is what
    /// makes Rage worth nothing until an Attack is actually played.
    /// </remarks>
    private readonly record struct Branch(
        CombatEvaluator.Position Board,
        int PendingAttackBlock,
        Tally Tally);

    /// <summary>
    /// What one play did, as both the board change and the line's running tally need it.
    /// </summary>
    /// <remarks>
    /// <see cref="DamageDealt"/> is the raw number the card states; <see cref="ThroughDamage"/> is what
    /// reached HP after block. Both are kept because the enemy's block is paid by the hit, not by the
    /// line, and a hit that ignores block must not be spent on it.
    /// </remarks>
    private readonly record struct PlayOutcome(
        int DamageDealt,
        int ThroughDamage,
        int Kills,
        int BuffKills,
        int StrengthOnKills,
        int KilledEnemyIncoming,
        int BlockGained,
        int VulnerableAdded,
        int WeakAdded,
        int StrengthGained,
        int DexterityGained,
        int SelfDamage,
        int TriggerInstalled,
        int TriggerBlockGranted,
        bool IgnoresBlock);

    /// <summary>
    /// The best position reachable by playing <paramref name="first"/> and then continuing the turn.
    /// </summary>
    /// <remarks>
    /// Depth-first with the remaining energy as the bound. Each level only considers cards still
    /// affordable, so the branching factor collapses as energy runs out. The score reported is the
    /// END of the line, because that is the position the enemies act against -- scoring an
    /// intermediate position would reward a card for damage it cannot follow up.
    /// </remarks>
    private static (double Score, string Reason)? BestLine(
        CombatEvaluator.Position board,
        Dictionary<int, Card> cards,
        JevOption first,
        CombatEvaluator.Weights w)
    {
        var root = new Branch(board, 0, new Tally(0, 0, 0, 0, 0, TotalHp(board)));
        var seen = new HashSet<string>(StringComparer.Ordinal);
        var played = new HashSet<int>();
        var budget = MaxExpansions;
        return Expand(board, root, cards, first, 0, w, seen, played, ref budget);
    }

    private static (double Score, string Reason)? Expand(
        CombatEvaluator.Position root,
        Branch branch,
        Dictionary<int, Card> cards,
        JevOption option,
        int depth,
        CombatEvaluator.Weights w,
        HashSet<string> seen,
        HashSet<int> played,
        ref int budget)
    {
        if (depth >= MaxLineDepth
            || option.CardIndex is not { } index
            || !cards.TryGetValue(index, out var card)
            || card.Cost > branch.Board.Energy
            || !card.Playable
            || --budget < 0)
        {
            return null;
        }

        // A state is only pruned when the WHOLE relevant position matches. The old key was
        // id + energy + enemy count, which is not enough to be a state: the same Body Slam at the same
        // energy is reachable with 3 block or 11 block, and visiting the weaker branch discarded the
        // stronger sibling. Every field a later play can read is in the key now.
        if (!seen.Add(StateKey(option, branch, played)))
        {
            return null;
        }

        var outcome = ReadEffect(card, option.TargetIndex, branch, root);
        if (outcome == null)
        {
            return null;
        }

        var after = Apply(branch, card, option.TargetIndex, outcome.Value);
        played.Add(index);

        // Score the position this play leaves, WITHOUT re-crediting the play's own effect.
        //
        // The effect is already in the position: damage is in the enemies' HP, block is in
        // PlayerBlock, strength is in the position's Strength. Crediting both let the same points be
        // counted twice, and the double count was order-dependent. A turn's value is the position it
        // ends in, plus the facts only a transition can state (a kill), and both are read from the
        // line's own tally so two orders that reach the same board score the same.
        var own = ScoreLine(after, w, depth + 1);
        var reason = Describe(card, outcome.Value);

        // Try to extend the turn; a line that cannot be extended is scored where it ends.
        // Candidates are rebuilt from the remaining energy rather than from the frame's option list,
        // because a card already played is gone and a card that was too expensive may not be.
        var bestFollowUp = (Score: double.NegativeInfinity, Reason: string.Empty);
        foreach (var next in NextCandidates(after, root, cards, played))
        {
            var line = Expand(root, after, cards, next, depth + 1, w, seen, played, ref budget);
            if (line is { } candidate && candidate.Score > bestFollowUp.Score)
            {
                bestFollowUp = candidate;
            }
        }

        // Undo this level so a sibling branch sees the same hand, not the one this branch consumed.
        played.Remove(index);

        return bestFollowUp.Score > own
            ? (bestFollowUp.Score, reason + "; then " + bestFollowUp.Reason)
            : (own, reason);
    }

    /// <summary>
    /// The value of a line: the position it reaches, plus what only the line's history can state.
    /// </summary>
    /// <remarks>
    /// <see cref="CombatEvaluator.ScorePosition"/> cannot tell "this enemy died" from "this enemy was
    /// never here", because a dead enemy is simply absent. The tally supplies that, once, from the root
    /// frame: every kill the line caused and the damage it actually put through block. The line-length
    /// cost is charged here so it is counted once per card, not once per recursion level.
    /// </remarks>
    private static double ScoreLine(Branch branch, CombatEvaluator.Weights w, int cardsPlayed)
    {
        var tally = branch.Tally;
        var effect = new CombatEvaluator.PlayEffect(
            DamageDealt: tally.DamageThrough,
            TargetHpBefore: tally.RootHpTotal,
            Overkill: 0,
            Kills: tally.Kills,
            BuffKills: tally.BuffKills,
            StrengthOnKills: tally.StrengthOnKills,
            BlockGained: 0,
            VulnerableAdded: 0,
            WeakAdded: 0,
            StrengthGained: 0,
            DexterityGained: 0,
            SelfDamage: 0,
            KilledEnemyIncoming: tally.KilledEnemyIncoming);

        return CombatEvaluator.ScorePosition(branch.Board, w)
            + CombatEvaluator.ScoreTransition(effect, w)
            - (cardsPlayed * LineLengthCost);
    }

    /// <summary>
    /// The plays still available after <paramref name="played"/>: every living-enemy target for each
    /// affordable attack, and one option for each affordable non-attack card.
    /// </summary>
    private static IEnumerable<JevOption> NextCandidates(
        Branch branch,
        CombatEvaluator.Position root,
        Dictionary<int, Card> cards,
        ISet<int> played)
    {
        foreach (var (index, card) in cards)
        {
            if (!card.Playable || card.Cost > branch.Board.Energy || played.Contains(index)
                || !HasKnownEffect(card))
            {
                // A card is played at most once per turn in this search: a real hand has one copy per
                // index, so re-offering an index already played would model a card that does not exist.
                // Checking only the immediately previous card was not enough -- the search played the
                // same Strike twice in one three-energy line, which inflated every long line.
                continue;
            }

            // A card whose damage is the player's block has no number to read from the frame, so it is
            // treated as a targeted attack whatever the current block is: at zero block it still must be
            // offered with a target, or the branch that stacks block first can never reach it.
            if (card.DamageFromBlock
                || card.Preview is { Count: > 0 }
                || EffectiveDamage(card, null, branch, root) > 0)
            {
                for (var target = 0; target < branch.Board.Enemies.Count; target++)
                {
                    if (branch.Board.Enemies[target].Alive)
                    {
                        yield return new JevOption
                        {
                            Id = $"play_card:{index}->{target}",
                            Action = "play_card",
                            Description = card.Name,
                            CardIndex = index,
                            TargetIndex = target
                        };
                    }
                }

                continue;
            }

            yield return new JevOption
            {
                Id = $"play_card:{index}",
                Action = "play_card",
                Description = card.Name,
                CardIndex = index
            };
        }
    }

    /// <summary>Reads the play's outcome, or null when any part of it is unreadable.</summary>
    private static PlayOutcome? ReadEffect(
        Card card,
        int? target,
        Branch branch,
        CombatEvaluator.Position root)
    {
        var board = branch.Board;
        var outcome = new PlayOutcome(
            DamageDealt: 0, ThroughDamage: 0, Kills: 0, BuffKills: 0, StrengthOnKills: 0,
            KilledEnemyIncoming: 0, BlockGained: card.BlockGained, VulnerableAdded: card.Vulnerable,
            WeakAdded: card.Weak, StrengthGained: card.Strength, DexterityGained: card.Dexterity,
            SelfDamage: card.SelfDamage, TriggerInstalled: card.AttackBlockTrigger,
            TriggerBlockGranted: 0, IgnoresBlock: false);

        // A trigger such as Rage grants block for each Attack played after it, never on its own play.
        if (branch.PendingAttackBlock > 0 && IsAttack(card))
        {
            outcome = outcome with { TriggerBlockGranted = branch.PendingAttackBlock };
        }

        var damage = EffectiveDamage(card, target, branch, root);
        if (damage <= 0)
        {
            return outcome;
        }

        if (target is not { } index || index < 0 || index >= board.Enemies.Count)
        {
            // A damage card whose target cannot be resolved is not scoreable against a board.
            return null;
        }

        var enemy = board.Enemies[index];
        if (!enemy.Alive)
        {
            return null;
        }

        // A previewed hit that ignores block is not reduced by it: the game already decided, and
        // subtracting block here turned a guaranteed kill into 0 damage -- and, worse, reported a kill
        // in the transition while the applied position still had the enemy alive.
        var ignoresBlock = IgnoresBlock(card, index);
        var absorbed = ignoresBlock ? 0 : Math.Min(enemy.Block, damage);
        var through = damage - absorbed;
        var killed = through >= enemy.Hp;
        return outcome with
        {
            DamageDealt = damage,
            ThroughDamage = Math.Min(through, enemy.Hp),
            Kills = killed ? 1 : 0,
            BuffKills = killed && enemy.IsBuffing ? 1 : 0,
            StrengthOnKills = killed ? enemy.Strength : 0,
            // The damage this enemy will no longer deal. This is what makes the target choice a
            // decision rather than a list order: killing the 11-damage attacker removes 11 a turn.
            KilledEnemyIncoming = killed ? enemy.IncomingDamage : 0,
            IgnoresBlock = ignoresBlock
        };
    }

    /// <summary>The position after <paramref name="card"/> resolves, assuming no further plays.</summary>
    private static Branch Apply(Branch branch, Card card, int? target, PlayOutcome outcome)
    {
        var board = branch.Board;
        var enemies = board.Enemies.ToArray();
        if (target is { } index && index >= 0 && index < enemies.Length)
        {
            var enemy = enemies[index];
            var absorbed = outcome.DamageDealt > 0 && !outcome.IgnoresBlock
                ? Math.Min(enemy.Block, outcome.DamageDealt)
                : 0;
            var through = Math.Max(0, outcome.DamageDealt - absorbed);
            var remaining = Math.Max(0, enemy.Hp - through);
            enemies[index] = enemy with
            {
                Hp = remaining,
                Block = Math.Max(0, enemy.Block - absorbed),
                Vulnerable = enemy.Vulnerable + outcome.VulnerableAdded,
                Weak = enemy.Weak + outcome.WeakAdded,
                // A killed enemy's shown attack does not land.
                IncomingDamage = remaining == 0 ? 0 : enemy.IncomingDamage
            };
        }

        var tally = branch.Tally with
        {
            DamageThrough = branch.Tally.DamageThrough + outcome.ThroughDamage,
            Kills = branch.Tally.Kills + outcome.Kills,
            BuffKills = branch.Tally.BuffKills + outcome.BuffKills,
            StrengthOnKills = branch.Tally.StrengthOnKills + outcome.StrengthOnKills,
            KilledEnemyIncoming = branch.Tally.KilledEnemyIncoming + outcome.KilledEnemyIncoming
        };

        return new Branch(
            board with
            {
                PlayerHp = board.PlayerHp - outcome.SelfDamage,
                PlayerBlock = board.PlayerBlock + outcome.BlockGained + outcome.TriggerBlockGranted,
                // Energy a card grants on play pays for the rest of the turn, so it is added back here.
                // Bloodletting spends 3 HP to gain 2 energy; without this term the search saw only the HP.
                Energy = Math.Max(0, board.Energy - card.Cost) + card.EnergyGained,
                Strength = board.Strength + outcome.StrengthGained,
                Dexterity = board.Dexterity + outcome.DexterityGained,
                Enemies = enemies,
                CardsDrawn = board.CardsDrawn + card.CardsDrawn
            },
            branch.PendingAttackBlock + outcome.TriggerInstalled,
            tally);
    }

    /// <summary>
    /// The damage this card deals to <paramref name="target"/> on the branch it is played in.
    /// </summary>
    /// <remarks>
    /// The frame's preview is authoritative for the state the frame captured, and only for that state.
    /// A branch that has since applied Vulnerable or gained Strength changes what the hit is worth, so
    /// the multiplier is applied here from the branch:
    /// <list type="bullet">
    /// <item>Vulnerable already on the frame is already inside the preview, so it is not applied again
    /// -- applying it twice invents kills the game will not grant.</item>
    /// <item>Vulnerable added during the line is applied once, per hit, rounding down the way the game
    /// rounds: a Strike the frame states as 6 becomes floor(6 × 1.5) = 9.</item>
    /// <item>Strength gained during the line is a flat per-hit delta, because the preview already
    /// includes the Strength the player had when the frame was captured.</item>
    /// </list>
    /// A card whose number is the player's current block is read from the branch, never from the
    /// preview: its preview is 0 whenever the frame's block is 0, which is exactly when a preceding
    /// Defend makes it lethal.
    /// </remarks>
    private static int EffectiveDamage(Card card, int? target, Branch branch, CombatEvaluator.Position root)
    {
        if (card.DamageFromBlock)
        {
            return Math.Max(0, branch.Board.PlayerBlock);
        }

        if (card.Preview != null && target is { } index && card.Preview.TryGetValue(index, out var cell))
        {
            var perHit = cell.PerHit > 0 ? cell.PerHit : cell.Damage;
            perHit += branch.Board.Strength - root.Strength;

            var rootVulnerable = index < root.Enemies.Count && root.Enemies[index].Vulnerable > 0;
            var branchVulnerable = index < branch.Board.Enemies.Count
                && branch.Board.Enemies[index].Vulnerable > 0;
            if (branchVulnerable && !rootVulnerable)
            {
                perHit = perHit * 3 / 2;
            }
            else if (!branchVulnerable && rootVulnerable)
            {
                // Vulnerable that the frame had and the line removed: undo the preview's multiplier.
                perHit = perHit * 2 / 3;
            }

            return Math.Max(0, perHit) * Math.Max(1, cell.Hits);
        }

        return card.Damage;
    }

    /// <summary>Whether this card is an Attack, for triggers that fire when one is played.</summary>
    private static bool IsAttack(Card card) =>
        card.Damage > 0
        || card.DamageFromBlock
        || card.Preview is { Count: > 0 } preview && preview.Values.Any(cell => cell.Damage > 0);

    private static bool IgnoresBlock(Card card, int target) =>
        card.Preview != null
        && card.Preview.TryGetValue(target, out var cell)
        && cell.IgnoresBlock;

    private static int TotalHp(CombatEvaluator.Position board)
    {
        var total = 0;
        foreach (var enemy in board.Enemies)
        {
            if (enemy.Alive)
            {
                total += enemy.Hp;
            }
        }

        return total;
    }

    /// <summary>
    /// Everything a later play can read, as a string, so two identical states are expanded once.
    /// </summary>
    /// <remarks>
    /// The old key was <c>id@energy/enemyCount</c>, which does not describe a state: the same Slam at the
    /// same energy is reachable with different block, enemy HP or Vulnerable, and pruning on the weak
    /// key discarded the stronger sibling. Every field the transition reads is in the key.
    /// </remarks>
    private static string StateKey(JevOption option, Branch branch, ISet<int> played)
    {
        var board = branch.Board;
        var builder = new StringBuilder(96);
        builder.Append(option.Id).Append('|')
            .Append(board.Energy).Append('|')
            .Append(board.PlayerHp).Append('|')
            .Append(board.PlayerBlock).Append('|')
            .Append(board.Strength).Append('|')
            .Append(board.Dexterity).Append('|')
            .Append(branch.PendingAttackBlock).Append('|');
        foreach (var enemy in board.Enemies)
        {
            builder.Append(enemy.Hp).Append(',')
                .Append(enemy.Block).Append(',')
                .Append(enemy.Vulnerable).Append(',')
                .Append(enemy.Weak).Append(',')
                .Append(enemy.IncomingDamage).Append(';');
        }

        builder.Append('|');
        foreach (var index in played.OrderBy(value => value))
        {
            builder.Append(index).Append(',');
        }

        return builder.ToString();
    }

    private static string Describe(Card card, PlayOutcome outcome)
    {
        var parts = new List<string>();
        if (outcome.Kills > 0) parts.Add($"kills {outcome.Kills}");
        if (outcome.DamageDealt > 0) parts.Add($"{outcome.DamageDealt} damage");
        if (outcome.BlockGained > 0) parts.Add($"{outcome.BlockGained} block");
        if (outcome.TriggerBlockGranted > 0) parts.Add($"{outcome.TriggerBlockGranted} block from the attack trigger");
        if (outcome.TriggerInstalled > 0) parts.Add($"{outcome.TriggerInstalled} block per later attack");
        if (outcome.VulnerableAdded > 0) parts.Add($"{outcome.VulnerableAdded} vulnerable");
        if (outcome.WeakAdded > 0) parts.Add($"{outcome.WeakAdded} weak");
        if (outcome.StrengthGained > 0) parts.Add($"{outcome.StrengthGained} strength");
        if (card.EnergyGained > 0) parts.Add($"{card.EnergyGained} energy");
        return $"{card.Name}: " + (parts.Count == 0 ? "no scored effect" : string.Join(", ", parts));
    }
}

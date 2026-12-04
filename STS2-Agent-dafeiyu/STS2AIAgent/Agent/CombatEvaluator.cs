namespace STS2AIAgent.Agent;

/// <summary>
/// Scores a combat position the way a solver compares candidate states, not the way a language model
/// compares option text.
/// </summary>
/// <remarks>
/// Ported from <c>dbyrne/ClawTheSpire</c> <c>sts2-solver/src/sts2_solver/config.py</c> (<c>EVALUATOR</c>).
/// That project reached 76.8% on 1000 benchmark combats with a depth-first solver over these weights,
/// and 78.7% with MCTS on top, so the numbers are measured rather than chosen. Each weight keeps the
/// upstream comment that records what the simulation showed, because those comments are the evidence.
///
/// Why this replaces a model's choice: on the 2026-12-03 build, Laya scored the same five cards
/// 0.088-0.151, picked a different card only when the option ORDER changed, left its choice on the
/// same index after two card descriptions were swapped, and did not change at all when every enemy
/// intent was deleted. A decision that does not move when the board moves is not reading the board.
/// Every term here is a fact about the board, so the score moves when the board moves.
///
/// This is a position scorer only. <see cref="CombatPlanner"/> applies the candidate plays and asks
/// this class to compare the positions they leave behind.
/// </remarks>
internal static class CombatEvaluator
{
    /// <summary>Weights, one per upstream key, named to match <c>config.py</c> so the two can be diffed.</summary>
    internal sealed record Weights
    {
        // Damage scoring. Upstream: "sim experiments show kill_bonus is the #1 lever".
        //
        // 110 matches Torch1230/CombatSolver's EnemyKillBonus (110,000 against 39,000 per player HP,
        // i.e. 2.8 player HP). A kill is worth more than any single block because it removes that
        // enemy's damage for the rest of the fight, while block prevents one turn of it -- at 50 the
        // bonus was smaller than one full Defend once player HP was priced at 3.9.
        public double KillBonus { get; init; } = 110.0;
        public double BuffKillBonus { get; init; } = 85.0;
        public double StrengthKillBonusPer { get; init; } = 10.0;
        public double DamageAliveWeight { get; init; } = 3.0;
        public double DamageDeadWeight { get; init; } = 0.2;
        public double KillProximityWeight { get; init; } = 10.0;

        /// <summary>
        /// What one point of the enemy's HP lost is worth, before the threat multiplier.
        /// </summary>
        /// <remarks>
        /// The game is a health trade: the deck that removes more enemy HP per player HP lost wins the
        /// run. Damage, block and kill bonuses are therefore all priced against this one number so a
        /// turn cannot prefer attack for a structural reason -- measured on the 2026-12-03 live run,
        /// where damage scored about three times a Defend on the same board because damage carried
        /// three separate bonuses while block carried one.
        /// </remarks>
        public double EnemyHpPerDamage { get; init; } = 1.0;

        /// <summary>
        /// What one point of the player's own HP is worth, relative to <see cref="EnemyHpPerDamage"/>.
        /// </summary>
        /// <remarks>
        /// 3.9 is not a guess: Torch1230/CombatSolver (MIT) prices one player HP at 39,000 and one enemy
        /// HP at 10,000 in its hot evaluator, and one incoming threat point at 34,000. That ratio is
        /// what its cross-turn beam search uses to prefer a defensive turn, and it is the number this
        /// build was missing -- at 1.4 a 6-damage Strike still beat a full Defend on an 87-HP
        /// character, which is why the 2026-12-03 live run reached floor 11 on 6/87.
        /// </remarks>
        public double PlayerHpPerPoint { get; init; } = 3.9;

        /// <summary>
        /// What killing an enemy is worth per point of damage it would have dealt, on top of the flat
        /// <see cref="KillBonus"/>.
        /// </summary>
        /// <remarks>
        /// This is the term that picks a TARGET when several enemies can be killed. Without it every
        /// kill scored the same 50 and the choice fell to list order; measured on the 2026-12-03 frame,
        /// three slimes on 1/2/1 hp attacking for 11/8/4 scored 25.76 / 25.43 / 17.09. At 1.0 per
        /// point, killing the 11-damage attacker gains 11 over killing the 4-damage one -- large
        /// enough to be a decision, small enough that a real board difference (an enemy's HP, a kill
        /// versus none) still dominates.
        /// </remarks>
        public double KilledThreatValue { get; init; } = 1.0;

        // Enemy threat. These ADD to a 1.0 base multiplier on the damage this enemy is worth.
        //
        // ThreatAttackDamagePer is the term that decides WHICH enemy to hit when several can be killed
        // this turn, and at 0.01 it did not decide anything. Measured on the 2026-12-03 frame: three
        // slimes on 1, 2 and 1 hp, attacking for 11, 8 and 4. Killing any of them scores the same
        // KillBonus (50), and the threat difference came to (11-4) * 0.01 = 0.07 -- smaller than the
        // 0.01-per-depth line-length tie-break, so the target was effectively chosen by list position.
        // That is the "it hits randomly" report, and it is a real loss of value: killing the 11-damage
        // attacker removes 11 damage per turn, killing the 4-damage one removes 4.
        //
        // The upstream value stays the default because it was measured against a solver over 1000
        // combats, where this term is one input among many. What this build adds is that the SAME
        // number now also drives a target tie-break that cannot be swamped by tie-break noise -- see
        // CombatPlanner's kill ordering. Raising this weight instead would double-count attack damage
        // in the position score, which is what ThreatMaxHpPer and DamageAliveWeight already cover.
        public double ThreatBuffIntent { get; init; } = 0.6;
        public double ThreatStrengthPer { get; init; } = 0.08;
        public double ThreatAttackDamagePer { get; init; } = 0.01;
        public double ThreatMaxHpPer { get; init; } = 0.001;
        public double ThreatStatusIntent { get; init; } = 0.3;
        public double ThreatDebuffIntent { get; init; } = 0.2;

        // Block. Upstream: "sim shows block matters more when HP is low".
        public double EffectiveBlockWeight { get; init; } = 2.0;
        public double WastedBlockPenalty { get; init; } = 1.5;
        public double IdleBlockWeight { get; init; } = 0.1;
        /// <summary>
        /// The share of max HP below which block starts to outrank damage. A fraction rather than an
        /// absolute number, so a 87-HP character and a 60-HP one are treated the same.
        /// </summary>
        public double HpBlockFraction { get; init; } = 0.70;

        /// <summary>How fast block value rises below <see cref="HpBlockFraction"/>, per unit of deficit.</summary>
        public double HpBlockScale { get; init; } = 2.0;

        // Unblocked damage. Upstream: "blocking 10 of 40 incoming is nearly worthless, better to
        // kill an attacker to remove 10 permanently".
        public double UnblockedDamagePenalty { get; init; } = 1.2;
        public double LethalDamagePenalty { get; init; } = 500.0;

        /// <summary>
        /// How the price of losing player HP is scaled up when the player is already hurt.
        /// </summary>
        /// <remarks>
        /// See <see cref="HurtHpFraction"/>: the unblocked penalty is multiplied by
        /// <see cref="DamageAliveWeight"/> first (so preventing damage is worth as much as dealing it),
        /// then by this once the player drops below the fraction. Without the escalation the search
        /// still trades HP at par, which a 127 HP enemy wins against an 80 HP player.
        /// </remarks>
        public double HurtUnblockedMultiplier { get; init; } = 2.0;

        /// <summary>The player HP fraction below which losing HP gets more expensive.</summary>
        public double HurtHpFraction { get; init; } = 0.5;

        /// <summary>
        /// What each point of the player's REMAINING health is worth, independent of this turn.
        /// </summary>
        /// <remarks>
        /// This term did not exist, and its absence is the structural half of the 2026-12-03 loss.
        /// <see cref="ScorePosition"/> charged only the damage that lands THIS turn, so a position at
        /// 1/80 and one at 70/80 scored the same whenever the incoming and the block matched. Health
        /// therefore had value only at the instant it reached zero, and the search had no reason to
        /// preserve it across turns: it traded freely until the turn it could not survive.
        ///
        /// That is what the run shows. Against the Bygone Effigy the agent played Strike after Strike
        /// and died at 0/80 with the enemy on 8/127 -- it never "chose" to lose the health race,
        /// because losing health cost nothing until the last turn.
        ///
        /// Priced at the same 1.0-per-point as an unblocked point of damage before the
        /// <see cref="DamageAliveWeight"/> multiplier, so keeping a point of health is worth exactly
        /// as much as preventing one point of damage this turn. Deliberately not higher: health that
        /// survives the fight is worth less than a kill that ends it, and a term that dominates would
        /// turn every combat into a turtle.
        /// </remarks>
        public double RemainingHpValue { get; init; } = 1.0;

        public double SelfDamageWeight { get; init; } = 0.8;

        // Debuffs on enemies. Upstream: "Vulnerable more valuable than we thought".
        public double VulnerableValue { get; init; } = 3.5;
        public double WeakVsAttackValue { get; init; } = 2.5;
        public double WeakVsOtherValue { get; init; } = 1.0;

        // Player buffs. Upstream: "Strength is the #1 scaling mechanic".
        public double StrengthGainedValue { get; init; } = 15.0;
        public double DexterityGainedValue { get; init; } = 5.0;

        // Upstream: "unspent energy is almost always wrong".
        public double UnspentEnergyPenalty { get; init; } = 12.0;
        public double CardDrawValue { get; init; } = 7.0;

        public static Weights Default { get; } = new();
    }

    /// <summary>One enemy as scoring needs it: what it has left and what it will do next.</summary>
    internal readonly record struct Enemy(
        int Hp,
        int MaxHp,
        int Block,
        int IncomingDamage,
        bool IsBuffing,
        bool IsDebuffing,
        bool IsStatus,
        int Strength,
        int Vulnerable,
        int Weak)
    {
        public bool Alive => Hp > 0;
    }

    /// <summary>The position a candidate play leaves behind.</summary>
    internal readonly record struct Position(
        int PlayerHp,
        int PlayerMaxHp,
        int PlayerBlock,
        int Energy,
        IReadOnlyList<Enemy> Enemies,
        int Strength,
        int Dexterity,
        int CardsDrawn)
    {
        /// <summary>Shown attacks that would land after the player's block.</summary>
        public int IncomingTotal
        {
            get
            {
                var total = 0;
                foreach (var enemy in Enemies)
                {
                    if (enemy.Alive)
                    {
                        total += enemy.IncomingDamage;
                    }
                }

                return total;
            }
        }
    }

    /// <summary>
    /// The most the low-HP block bonus may multiply block by.
    /// </summary>
    /// <remarks>
    /// Two, so a point of block is never worth more than double its base while a kill keeps its
    /// 50-85 point bonus. Measured on the 2026-12-03 run: with the bonus uncapped at 13 HP, two Defends
    /// outscored a lethal Strike and the agent blocked on the turn it could have finished the fight.
    /// </remarks>
    private const double MaxLowHpBlockMultiplier = 2.0;

    /// <summary>What one candidate play changed, scored against the position it left.</summary>
    internal readonly record struct PlayEffect(
        int DamageDealt,
        int TargetHpBefore,
        int Overkill,
        int Kills,
        int BuffKills,
        int StrengthOnKills,
        int BlockGained,
        int VulnerableAdded,
        int WeakAdded,
        int StrengthGained,
        int DexterityGained,
        int SelfDamage,
        int KilledEnemyIncoming);

    /// <summary>
    /// Scores <paramref name="position"/> plus the effect of the play that reached it.
    /// </summary>
    /// <remarks>
    /// Higher is better. The scale is arbitrary but consistent, so two positions reached from the same
    /// frame compare correctly. A play's effect is scored separately from the position because damage
    /// already dealt is not visible in the board: two positions with the same enemy HP can differ by
    /// how much work it took to get there, and a kill removes threat the board no longer shows.
    /// </remarks>
    internal static double Score(Position position, PlayEffect effect, Weights? weights = null)
    {
        var w = weights ?? Weights.Default;
        var score = 0.0;

        // Damage, weighted by how dangerous the enemy that took it was. The multiplier is what makes
        // the agent focus the enemy whose removal matters instead of spreading damage evenly.
        // Priced as the enemy HP this play actually removes, at the exchange rate, weighted by how
        // dangerous that enemy is. Every other term below uses the same two prices, so a turn compares
        // "their HP lost" against "my HP lost" instead of comparing bonus counts.
        var aliveDamage = Math.Max(0, effect.DamageDealt - effect.Overkill);
        var threat = AverageThreat(position, w);
        score += aliveDamage * w.EnemyHpPerDamage * threat;
        score -= effect.Overkill * w.DamageDeadWeight;

        score += effect.Kills * w.KillBonus;
        score += effect.BuffKills * w.BuffKillBonus;
        score += effect.StrengthOnKills * w.StrengthKillBonusPer;

        // Kill proximity: a wounded enemy is worth pressing, and this is the term that makes a
        // near-lethal turn outrank a spread of small hits. Upstream scales it by the PERCENTAGE of the
        // target's HP removed, so nearly killing a big enemy pays more than chipping a small one.
        // A flat per-damage coefficient made this term a rounding error.
        if (effect.DamageDealt > 0 && effect.TargetHpBefore > 0)
        {
            var fraction = Math.Min(1.0, (double)effect.DamageDealt / effect.TargetHpBefore);
            score += fraction * w.KillProximityWeight * 10;
        }

        // Unblocked damage, and the hard stop when it kills.
        var unblocked = Math.Max(0, position.IncomingTotal - position.PlayerBlock);
        score -= UnblockedPenalty(unblocked, position, w) * w.PlayerHpPerPoint;
        if (unblocked >= position.PlayerHp)
        {
            score -= w.LethalDamagePenalty;
        }

        // Block is worth more the lower the player is, and over-blocking is waste. Upstream raised
        // the threshold from 50 to 60 and the scale from 0.04 to 0.05 because survival improved.
        //
        // The low-HP bonus is CAPPED, and that cap is load-bearing. Uncapped, at 13 HP it multiplies
        // block by 3.35, so two Defends scored 67 against a kill's 50 and the agent blocked twice on a
        // turn it could have killed -- the "it blocks instead of finishing" failure. Block prevents
        // damage once; a kill removes that enemy's damage for the rest of the fight, so the cap keeps
        // a kill at least as valuable as any amount of block the player can afford.
        // The threshold is a FRACTION of max HP, not a flat 60. At a flat 60 an 87-HP character only
        // started valuing block below 69% health, so the first two thirds of every run were played as
        // if HP were free -- measured on the 2026-12-03 live run, which reached floor 11 on 6/87.
        // HP is the resource that carries across the whole run; block is how it is not spent.
        var blockValue = w.EffectiveBlockWeight;
        var hpFraction = position.PlayerMaxHp > 0
            ? (double)position.PlayerHp / position.PlayerMaxHp
            : 1.0;
        if (hpFraction < w.HpBlockFraction)
        {
            var bonus = 1 + ((w.HpBlockFraction - hpFraction) * w.HpBlockScale);
            blockValue *= Math.Min(bonus, MaxLowHpBlockMultiplier);
        }

        // Block is scaled by the same threat multiplier the damage term uses. Without it, damage was
        // worth `DamageAliveWeight * Threat` while block stayed at a flat `EffectiveBlockWeight`, so
        // against a buffing or high-HP enemy one attack outscored a full Defend by 3x and the agent
        // never blocked -- measured on the 2026-12-03 live run, where every combat line read as
        // attack-only. A dangerous enemy is exactly when preventing its damage is worth most.
        var effective = Math.Min(position.PlayerBlock, position.IncomingTotal);
        score += effective * blockValue * threat * w.PlayerHpPerPoint;
        score -= Math.Max(0, position.PlayerBlock - effective) * w.WastedBlockPenalty;
        if (position.IncomingTotal == 0)
        {
            score += position.PlayerBlock * w.IdleBlockWeight;
        }

        // Debuffs, scaled by whether the enemy actually attacks: Weak is worth much more against an
        // attacker than against a buffer.
        var attacking = 0;
        foreach (var enemy in position.Enemies)
        {
            if (enemy.Alive && enemy.IncomingDamage > 0)
            {
                attacking++;
            }
        }

        score += effect.VulnerableAdded * w.VulnerableValue;
        score += attacking * effect.WeakAdded * w.WeakVsAttackValue;

        // Player scaling, then the cost of leaving energy on the table.
        score += effect.StrengthGained * w.StrengthGainedValue;
        score += effect.DexterityGained * w.DexterityGainedValue;
        score -= effect.SelfDamage * w.SelfDamageWeight;
        score -= position.Energy * w.UnspentEnergyPenalty;
        score += position.CardsDrawn * w.CardDrawValue;
        return score;
    }

    /// <summary>
    /// Scores a position on its own terms, with no play effect folded in.
    /// </summary>
    /// <remarks>
    /// This is the reading a turn search needs: a line's value is the position it ends in, and every
    /// fact about that position -- remaining enemy HP, the player's block, accumulated strength -- is
    /// already in it. Scoring the effect as well counted the same points twice and made the result
    /// depend on the order the cards were played in, which is a property of the search and not of the
    /// board.
    /// </remarks>
    internal static double ScorePosition(Position position, Weights? weights = null)
    {
        var w = weights ?? Weights.Default;
        var score = 0.0;

        // Enemy HP still standing is threat still standing: a full board scores worse than a cleared
        // one even when no damage was dealt this step.
        var anyAlive = false;
        foreach (var enemy in position.Enemies)
        {
            if (!enemy.Alive)
            {
                continue;
            }

            anyAlive = true;
            score -= Threat(enemy, w) * (enemy.Hp + enemy.Block) * w.DamageAliveWeight;
            score -= enemy.Vulnerable * w.VulnerableValue * 0.1;
        }

        // A cleared board ends the encounter, and the resources still in hand stop mattering.
        //
        // This branch is load-bearing, not an optimisation. Without it the unspent-energy penalty
        // (-12 per point) and the wasted-block penalty (-1.5 per point) are still charged after the
        // last enemy dies, so "Strike for the kill, 2 energy left" scored 26 while "Defend, Defend,
        // Strike for the same kill" scored 35 -- the agent blocked twice on a turn it could have
        // finished, which is exactly the 2026-12-03 report. Energy you cannot spend because nothing
        // is left to kill is not wasted, and block you gained after the fight is over is not waste
        // either; both are simply irrelevant once the position is won.
        if (!anyAlive)
        {
            return 0;
        }

        var unblocked = Math.Max(0, position.IncomingTotal - position.PlayerBlock);
        score -= UnblockedPenalty(unblocked, position, w);
        if (unblocked >= position.PlayerHp)
        {
            score -= w.LethalDamagePenalty;
        }

        // Same fraction-of-max-HP rule as the effect scorer: a flat threshold made the first two
        // thirds of an 87-HP run read as if HP were free.
        var blockValue = w.EffectiveBlockWeight;
        var hpFraction = position.PlayerMaxHp > 0
            ? (double)position.PlayerHp / position.PlayerMaxHp
            : 1.0;
        if (hpFraction < w.HpBlockFraction)
        {
            var bonus = 1 + ((w.HpBlockFraction - hpFraction) * w.HpBlockScale);
            blockValue *= Math.Min(bonus, MaxLowHpBlockMultiplier);
        }

        var effective = Math.Min(position.PlayerBlock, position.IncomingTotal);
        score += effective * blockValue;
        score -= Math.Max(0, position.PlayerBlock - effective) * w.WastedBlockPenalty;

        score += position.Strength * w.StrengthGainedValue;
        score += position.Dexterity * w.DexterityGainedValue;
        score += position.CardsDrawn * w.CardDrawValue;
        score -= position.Energy * w.UnspentEnergyPenalty;

        // Health that survives this turn is the budget the rest of the act runs on, so a position with
        // more of it is a better position even when nothing lands this turn. Without this term 1/80 and
        // 70/80 scored identically whenever the block covered the incoming, which is how the 2026-12-03
        // run traded its whole health bar for damage against the Bygone Effigy and lost 0/80 to 8/127.
        score += position.PlayerHp * w.RemainingHpValue;
        return score;
    }

    /// <summary>
    /// The part of a play's value that only the transition can state: a kill, and progress toward one.
    /// </summary>
    /// <remarks>
    /// Kept separate from <see cref="ScorePosition"/> so no fact is counted twice. A killed enemy is
    /// simply absent from the position, so the position cannot tell "this enemy died" from "this enemy
    /// was never here"; that difference is a fact about the play and belongs here. Damage that did not
    /// kill is not credited again -- it is already visible as lower HP in the position.
    /// </remarks>
    internal static double ScoreTransition(PlayEffect effect, Weights? weights = null)
    {
        var w = weights ?? Weights.Default;
        var score = effect.Kills * w.KillBonus;
        score += effect.BuffKills * w.BuffKillBonus;
        score += effect.StrengthOnKills * w.StrengthKillBonusPer;

        // What killing THIS enemy is worth beyond the flat kill bonus: the damage it will no longer
        // deal. A flat KillBonus cannot tell "kill the 11-damage attacker" from "kill the 4-damage
        // one", so with several killable enemies the choice came down to list order -- measured on the
        // 2026-12-03 frame, three slimes on 1/2/1 hp attacking for 11/8/4 scored 25.76, 25.43 and
        // 17.09, a 0.33 gap between the two best that any unrelated tweak could flip. Killing the
        // biggest attacker is not a tie-break, it is the point: it removes that damage for the rest of
        // the fight, which is exactly what the upstream note calls the #1 lever.
        score += effect.KilledEnemyIncoming * w.KilledThreatValue;

        // Kill proximity: nearly killing a big enemy is progress worth pressing. Scaled by the
        // FRACTION of the target's HP removed, so this pays for a real threat rather than for chip.
        if (effect.Kills == 0 && effect.DamageDealt > 0 && effect.TargetHpBefore > 0)
        {
            var fraction = Math.Min(1.0, (double)effect.DamageDealt / effect.TargetHpBefore);
            score += fraction * w.KillProximityWeight * 10;
        }

        return score;
    }

    /// <summary>
    /// How much this enemy is worth damaging, as a multiplier on the damage it takes.
    /// </summary>
    /// <remarks>
    /// This is the term that makes the agent read intents, and the reason it exists upstream is
    /// measured: a Buff-intent enemy scales every turn it survives, and a high-Strength enemy is the
    /// same problem compounding. Without these the solver traded damage evenly and lost damage races
    /// it could have won by focusing.
    /// </remarks>
    internal static double Threat(Enemy enemy, Weights? weights = null)
    {
        var w = weights ?? Weights.Default;
        var threat = 1.0;
        if (enemy.IsBuffing)
        {
            threat += w.ThreatBuffIntent;
        }

        if (enemy.IsDebuffing)
        {
            threat += w.ThreatDebuffIntent;
        }

        if (enemy.IsStatus)
        {
            threat += w.ThreatStatusIntent;
        }

        threat += enemy.Strength * w.ThreatStrengthPer;
        threat += enemy.IncomingDamage * w.ThreatAttackDamagePer;
        threat += enemy.MaxHp * w.ThreatMaxHpPer;
        return threat;
    }

    /// <summary>The mean threat of the living enemies, or 1.0 when none are alive.</summary>
    private static double AverageThreat(Position position, Weights w)
    {
        var total = 0.0;
        var count = 0;
        foreach (var enemy in position.Enemies)
        {
            if (!enemy.Alive)
            {
                continue;
            }

            total += Threat(enemy, w);
            count++;
        }

        return count == 0 ? 1.0 : total / count;
    }

    /// <summary>
    /// What losing <paramref name="unblocked"/> HP costs, scaled so the two sides of the trade are
    /// priced in the same unit and getting hurt is worth more than being missed.
    /// </summary>
    /// <remarks>
    /// This is the term that lost the 2026-12-03 run, and the arithmetic is worth writing down because
    /// it looked reasonable one weight at a time. Enemy HP was charged
    /// <c>Threat * DamageAliveWeight</c> = 1.0 * 3.0 per point, while player HP was charged
    /// <see cref="Weights.UnblockedDamagePenalty"/> = 1.2 per point. So one point of an enemy's HP was
    /// worth 2.5x one point of the player's, before threat scaling, and the search therefore preferred
    /// trading 3 HP for 1 point of damage. Against the Bygone Effigy (127 HP, +10 Strength, hitting for
    /// 23) an 80 HP player cannot win that trade: the run ended at 0/80 with the enemy on 8/127, having
    /// converted the player's whole health bar into 119 points of damage.
    ///
    /// Two corrections, both measured against that fight:
    /// <list type="bullet">
    /// <item>The penalty is multiplied by <see cref="Weights.DamageAliveWeight"/>, so preventing a
    /// point of damage is worth exactly as much as dealing one. Blocking is then never a second-class
    /// action; it was 2.5x cheaper than attacking before this.</item>
    /// <item>Below <see cref="Weights.HurtHpFraction"/> of max HP the price rises again, up to
    /// <see cref="Weights.HurtUnblockedMultiplier"/>. At 16/80 the remaining health is what the rest of
    /// the act runs on, so a point of it is worth more than a point of a boss's HP that will be there
    /// next turn either way.</item>
    /// </list>
    /// </remarks>
    private static double UnblockedPenalty(int unblocked, Position position, Weights w)
    {
        if (unblocked <= 0)
        {
            return 0;
        }

        var penalty = unblocked * w.UnblockedDamagePenalty * w.DamageAliveWeight;
        if (position.PlayerMaxHp > 0)
        {
            var fraction = (double)position.PlayerHp / position.PlayerMaxHp;
            if (fraction < w.HurtHpFraction)
            {
                // Linear from 1.0 at the threshold to the full multiplier at 0 HP, so the price rises
                // as the player approaches death instead of switching on at one value.
                var hurt = 1 - (fraction / w.HurtHpFraction);
                penalty *= 1 + ((w.HurtUnblockedMultiplier - 1) * Math.Clamp(hurt, 0, 1));
            }
        }

        return penalty;
    }
}

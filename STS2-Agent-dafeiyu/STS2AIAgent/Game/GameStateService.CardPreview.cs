using System.Text.Json;
using MegaCrit.Sts2.Core.Combat;
using MegaCrit.Sts2.Core.Entities.Cards;
using MegaCrit.Sts2.Core.Localization.DynamicVars;
using MegaCrit.Sts2.Core.Models;
using MegaCrit.Sts2.Core.ValueProps;

namespace STS2AIAgent.Game;

/// <summary>
/// The damage a hand card would actually deal to each enemy, from the game's own preview.
/// </summary>
/// <remarks>
/// Kept in its own file because <c>GameStateService.Combat.cs</c> is at its line budget, and because
/// this is a self-contained question: given a card and the living enemies, what numbers does the game
/// itself state? Nothing here reads rules text.
/// </remarks>
internal static partial class GameStateService
{
    /// <summary>
    /// What this card would deal to each enemy it can hit, from the game's own preview.
    /// </summary>
    /// <remarks>
    /// Ported from <c>CharTyr/STS2-Agent</c> v0.20.0
    /// (<c>GameStateService.CombatMath.cs</c> <c>PreviewCardAgainstEnemies</c>). That project does not
    /// re-derive damage from rules text; it calls <c>UpdateDynamicVarPreview</c> once per enemy and
    /// reads the number the game would show on the tooltip. The difference is not cosmetic: a regex
    /// reads "造成6点伤害" as 6 whether or not the player has strength, whether or not the enemy is
    /// vulnerable, and whether or not the card is upgraded. Every one of those changes the real number,
    /// and a kill decision made on the wrong number is the failure this exists to remove.
    ///
    /// Cells are omitted rather than guessed. A card with no damage variable, or whose targets are not
    /// guaranteed (random-target, self-damage), returns an empty list -- advertising a per-enemy total
    /// for a random hit would read as a guaranteed kill.
    /// </remarks>
    private static CombatCardDamagePreviewPayload[] BuildCardDamagePreview(
        CombatState combatState,
        CardModel card,
        int[] validTargetIndices,
        bool targetSupported)
    {
        if (!targetSupported
            || card.TargetType is not (TargetType.AnyEnemy or TargetType.AllEnemies)
            || (!card.DynamicVars.ContainsKey("Damage") && !card.DynamicVars.ContainsKey("CalculatedDamage")))
        {
            return Array.Empty<CombatCardDamagePreviewPayload>();
        }

        var enemies = combatState.Enemies.ToList();
        IEnumerable<int> candidates = CardRequiresTarget(card)
            ? validTargetIndices
            : Enumerable.Range(0, enemies.Count);
        var cells = new List<CombatCardDamagePreviewPayload>();
        foreach (var enemyIndex in candidates)
        {
            if (enemyIndex < 0 || enemyIndex >= enemies.Count)
            {
                continue;
            }

            var enemy = enemies[enemyIndex];
            if (!enemy.IsAlive || !enemy.IsHittable)
            {
                continue;
            }

            try
            {
                var preview = card.DynamicVars.Clone(card);
                card.UpdateDynamicVarPreview(CardPreviewMode.Normal, enemy, preview);
                decimal perHit;
                bool unblockable;
                if (preview.TryGetValue("CalculatedDamage", out var calculated) && calculated is CalculatedDamageVar calculatedDamage)
                {
                    perHit = calculatedDamage.PreviewValue;
                    unblockable = calculatedDamage.Props.HasFlag(ValueProp.Unblockable);
                }
                else if (preview.TryGetValue("Damage", out var plain) && plain is DamageVar damage)
                {
                    perHit = damage.PreviewValue;
                    unblockable = damage.Props.HasFlag(ValueProp.Unblockable);
                }
                else
                {
                    continue;
                }

                var hits = ReadPreviewHitCount(card, preview);
                cells.Add(new CombatCardDamagePreviewPayload
                {
                    enemy_index = enemyIndex,
                    per_hit = Math.Max(0, (int)perHit),
                    hits = hits,
                    total_damage = hits is { } known ? Math.Max(0, (int)perHit) * known : null,
                    ignores_block = unblockable
                });
            }
            catch
            {
                // This cell is omitted rather than guessed.
            }
        }

        return cells.ToArray();
    }

    /// <summary>
    /// How many times this card hits, or null when the game does not state it.
    /// </summary>
    /// <remarks>
    /// Null is the answer for an X-cost card and for any attack whose repetitions are decided in its
    /// play code: a generic "one hit" assumption would understate a multi-hit card's damage, and the
    /// only cards this build can confirm as single hits are the basic Strikes and Bash.
    /// </remarks>
    private static int? ReadPreviewHitCount(CardModel card, DynamicVarSet preview)
    {
        if (preview.TryGetValue("CalculatedHits", out var calculatedHits))
        {
            return Math.Max(0, (int)calculatedHits.PreviewValue);
        }

        if (card.EnergyCost.CostsX || card.HasStarCostX)
        {
            return null;
        }

        if (card.Type == CardType.Attack && preview.TryGetValue("HitCount", out var hitCount))
        {
            return Math.Max(0, (int)hitCount.PreviewValue);
        }

        if (card.Type == CardType.Attack && preview.TryGetValue("Repeat", out var repeat))
        {
            return Math.Max(0, (int)repeat.PreviewValue);
        }

        return card.GetType().Name is "StrikeIronclad" or "StrikeSilent" or "StrikeDefect"
            or "StrikeRegent" or "StrikeNecrobinder" or "StrikeFool" or "Bash" ? 1 : null;
    }

    /// <summary>
    /// The block this card would actually grant, from the game's own preview, or null when it grants none.
    /// </summary>
    /// <remarks>
    /// Damage had a preview and block did not, which is half a combat model: Dexterity adds to every
    /// block card, and a relic can too, so a Defend that states 5 in its rules text grants more on a
    /// board with Dexterity. A block decision made on the text number understates the defence available
    /// and spends energy on the wrong card. The game computes the real number for the tooltip, so it is
    /// asked for here rather than re-derived.
    ///
    /// Null means "this card grants no block", which is a fact and not an unknown: the presence of the
    /// Block variable is what decides it, so no sentinel value is needed.
    /// </remarks>
    private static int? BuildCardBlockPreview(CardModel card)
    {
        if (!card.DynamicVars.ContainsKey("Block"))
        {
            return null;
        }

        try
        {
            var preview = card.DynamicVars.Clone(card);
            card.UpdateDynamicVarPreview(CardPreviewMode.Normal, null, preview);
            if (preview.TryGetValue("Block", out var block))
            {
                return Math.Max(0, (int)block.PreviewValue);
            }
        }
        catch
        {
            // An unreadable preview is omitted rather than guessed; the rules-text value stands.
        }

        return null;
    }

}

/// <summary>
/// What one card would deal to one enemy, as the game's own damage preview states it.
/// </summary>
/// <remarks>
/// This exists because parsing rules text cannot keep up with the mechanics. A regex reads
/// "造成6点伤害" but not strength, vulnerable, an upgraded dynamic var, or a card whose damage is
/// computed at play time; the game already computes all of that for the card tooltip, so the number is
/// asked for rather than re-derived. <see cref="total_damage"/> is null when the hit count is not
/// stated, which is the honest answer for a card whose repetitions are decided in its play code.
/// </remarks>
internal sealed class CombatCardDamagePreviewPayload
{
    public int enemy_index { get; init; }

    public int per_hit { get; init; }

    public int? hits { get; init; }

    public int? total_damage { get; init; }

    public bool ignores_block { get; init; }
}

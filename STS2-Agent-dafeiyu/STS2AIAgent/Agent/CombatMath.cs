using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>
/// The two questions the scorer answers approximately and arithmetic can answer exactly: can this hand
/// kill every enemy this turn, and how much block can the energy buy.
/// </summary>
/// <remarks>
/// Ported from <c>CharTyr/STS2-Agent</c> v0.20.0 <c>Game/CombatMathPolicy.cs</c>. The planner's
/// one-ply search compares positions, which is right for choosing between two survivable lines; it is
/// the wrong tool for "is this fight over this turn", because a line that clears the board and a line
/// that leaves one enemy on 1 HP can score within a rounding error of each other once the tie-break and
/// the unspent-energy penalty are applied.
///
/// The numbers come from the game's own <c>damage_preview</c>, so strength, vulnerable, upgrades and
/// multi-hit are already in them. The search is an exhaustive subset enumeration over at most
/// <see cref="MaxCardsSearched"/> cards -- 4,096 subsets, microseconds -- and it deliberately ignores
/// draw and on-play effects, which is why it only ever answers a question it can answer without them:
/// "these exact cards, in some order, and nothing else".
/// </remarks>
internal static class CombatMath
{
    /// <summary>Above this many cards the subset search stops being cheap; a hand is at most ten.</summary>
    internal const int MaxCardsSearched = 12;

    /// <summary>One hand card as the arithmetic needs it.</summary>
    /// <remarks>
    /// <see cref="StatesDamage"/> is what keeps an unstated card from reading as a zero: a card with no
    /// preview entry for the target might deal nothing or might deal 20, and only the preview knows. A
    /// zero-damage card (a Defend) states its damage honestly, so the two cases are not the same.
    /// </remarks>
    internal readonly record struct Card(
        int Index,
        int Cost,
        bool CostsX,
        int Block,
        int HpDamageTo,
        bool IgnoresBlock,
        bool StatesDamage,
        bool ChangesDamageContext);

    /// <summary>
    /// Whether some affordable subset of the hand deals at least <paramref name="enemyHp"/> to the
    /// enemy at <paramref name="target"/>.
    /// </summary>
    /// <remarks>
    /// Returns null when the frame does not state enough to answer -- no preview for that enemy, or no
    /// energy field. Null means "not known", and the caller must not read it as "cannot kill": the
    /// scorer still has an opinion, and this class only overrides it when it has a fact.
    /// </remarks>
    internal static bool? CanKillThisTurn(string snapshotJson, int target)
    {
        if (!TryRead(snapshotJson, target, out var energy, out var enemyHp, out var enemyBlock, out var cards))
        {
            return null;
        }

        if (enemyHp <= 0)
        {
            return true;
        }

        // The subset search stops at MaxCardsSearched. With more playable cards than that, the card it
        // did not consider might be the one that finishes the enemy, so the hand cannot be called a
        // non-kill. Reporting false here is how a lethal turn gets passed.
        if (cards.Count > MaxCardsSearched)
        {
            return null;
        }

        // A hand with an unstated damage card cannot be called a kill OR a non-kill: the missing card
        // might be the one that finishes it. Only an affordable card can join a line, so an expensive
        // unreadable card does not hide a lethal line the energy can actually pay for.
        if (cards.Any(card => !card.StatesDamage && Affordable(card, energy)))
        {
            return null;
        }

        // A card that changes Strength, Vulnerable or Dexterity invalidates every other card's printed
        // preview: Bash states 8 and a Strike states 6, but after Bash the Strike hits for 9. Adding the
        // stale numbers is arithmetic on numbers that will no longer be true, so this hand is unknown.
        if (cards.Any(card => card.ChangesDamageContext && Affordable(card, energy)))
        {
            return null;
        }

        return BestDamage(cards, energy, enemyBlock) >= enemyHp;
    }

    /// <summary>Whether the energy can pay for this card, counting X-cost as always payable.</summary>
    private static bool Affordable(Card card, int energy) => card.CostsX || Math.Max(0, card.Cost) <= energy;

    /// <summary>
    /// The most block the current energy can buy from this hand, or null when the frame does not say.
    /// </summary>
    internal static int? MaxBlockThisTurn(string snapshotJson)
    {
        if (!TryRead(snapshotJson, target: null, out var energy, out _, out _, out var cards))
        {
            return null;
        }

        var best = 0;
        foreach (var subset in Subsets(cards, energy))
        {
            var block = 0;
            foreach (var card in subset)
            {
                block += card.Block;
            }

            if (block > best)
            {
                best = block;
            }
        }

        return best;
    }

    /// <summary>
    /// The most HP damage any affordable subset deals to the target, after the enemy's block.
    /// </summary>
    /// <remarks>
    /// Block is paid once, by the whole line, and only by damage that does not ignore it: an
    /// unblockable hit must not be spent on the shield. Overkill is not modelled -- two Strikes into a
    /// 3 HP enemy still count as 12 -- which is the safe direction for a kill check, because the
    /// caller compares the result against the enemy's real HP.
    /// </remarks>
    private static int BestDamage(List<Card> cards, int energy, int enemyBlock)
    {
        var best = 0;
        foreach (var subset in Subsets(cards, energy))
        {
            var blocked = 0;
            var unblockable = 0;
            foreach (var card in subset)
            {
                if (card.IgnoresBlock)
                {
                    unblockable += card.HpDamageTo;
                }
                else
                {
                    blocked += card.HpDamageTo;
                }
            }

            var damage = Math.Max(0, blocked - enemyBlock) + unblockable;
            if (damage > best)
            {
                best = damage;
            }
        }

        return best;
    }

    /// <summary>
    /// Every affordable subset of the hand, as the cards it would play.
    /// </summary>
    /// <remarks>
    /// An X-cost card spends all current energy and therefore never combines with a card that costs
    /// energy; at most one may appear, and only beside zero-cost cards.
    /// </remarks>
    private static IEnumerable<List<Card>> Subsets(List<Card> cards, int energy)
    {
        var count = Math.Min(cards.Count, MaxCardsSearched);
        for (var mask = 1; mask < 1 << count; mask++)
        {
            var subset = new List<Card>();
            var spent = 0;
            var xCards = 0;
            var affordable = true;
            for (var bit = 0; bit < count; bit++)
            {
                if ((mask & (1 << bit)) == 0)
                {
                    continue;
                }

                var card = cards[bit];
                subset.Add(card);
                if (card.CostsX)
                {
                    xCards++;
                }
                else
                {
                    spent += card.Cost;
                }
            }

            if (xCards > 1 || (xCards == 1 && spent > 0))
            {
                affordable = false;
            }
            else if (spent > energy)
            {
                affordable = false;
            }

            if (affordable)
            {
                yield return subset;
            }
        }
    }

    /// <summary>
    /// Reads the energy, the target enemy's HP and block, and every hand card's cost, block and damage
    /// to that enemy. False when any of it is missing, so a partial read never becomes a confident
    /// answer.
    /// </summary>
    private static bool TryRead(
        string snapshotJson,
        int? target,
        out int energy,
        out int enemyHp,
        out int enemyBlock,
        out List<Card> cards)
    {
        energy = 0;
        enemyHp = 0;
        enemyBlock = 0;
        cards = [];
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
                || !string.Equals(ReadString(state, "screen"), "COMBAT", StringComparison.OrdinalIgnoreCase)
                || !state.TryGetProperty("combat", out var combat) || combat.ValueKind != JsonValueKind.Object
                || !combat.TryGetProperty("player", out var player) || player.ValueKind != JsonValueKind.Object
                || !TryReadInt(player, "energy", out energy))
            {
                return false;
            }

            if (target is { } index)
            {
                if (!combat.TryGetProperty("enemies", out var enemies)
                    || enemies.ValueKind != JsonValueKind.Array
                    || index < 0 || index >= enemies.GetArrayLength())
                {
                    return false;
                }

                var enemy = enemies[index];
                if (enemy.ValueKind != JsonValueKind.Object
                    || !TryReadHp(enemy, out enemyHp, out _)
                    || !TryReadInt(enemy, "block", out enemyBlock))
                {
                    return false;
                }
            }

            if (!combat.TryGetProperty("hand", out var hand) || hand.ValueKind != JsonValueKind.Array)
            {
                return false;
            }

            foreach (var element in hand.EnumerateArray())
            {
                if (element.ValueKind != JsonValueKind.Object
                    || !TryReadInt(element, "i", out var cardIndex) && !TryReadInt(element, "index", out cardIndex)
                    || !TryReadInt(element, "energy_cost", out var cost)
                    || element.TryGetProperty("playable", out var playable) && playable.ValueKind == JsonValueKind.False)
                {
                    continue;
                }

                var costsX = element.TryGetProperty("costs_x", out var x) && x.ValueKind == JsonValueKind.True;
                var block = TryReadInt(element, "block", out var statedBlock)
                    ? statedBlock
                    : Match(BlockPattern, ReadString(element, "line") ?? string.Empty);

                var (damage, ignoresBlock, stated) = DamageTo(element, target);
                cards.Add(new Card(
                    cardIndex,
                    Math.Max(0, cost),
                    costsX,
                    block,
                    damage,
                    ignoresBlock,
                    stated,
                    ChangesDamageContext(element)));
            }

            // A frame with no readable card is not evidence about anything.
            return cards.Count > 0;
        }
        catch (JsonException)
        {
            return false;
        }
    }

    /// <summary>
    /// How much this card deals to <paramref name="target"/>, from the game's preview when it has one.
    /// </summary>
    /// <remarks>
    /// A card that targets an enemy but carries no preview cell for it states nothing about its
    /// damage, and the caller must treat that as unknown rather than as zero: the preview is the only
    /// number that includes strength and vulnerable, and calling an unstated card "0 damage" turns a
    /// hand that kills into a hand that cannot.
    /// </remarks>
    private static (int Damage, bool IgnoresBlock, bool Stated) DamageTo(JsonElement card, int? target)
    {
        if (target is not { } index)
        {
            // A card that takes no target deals no damage to the target being asked about, and that is
            // a fact rather than an absence.
            return (0, false, true);
        }

        if (!card.TryGetProperty("damage_preview", out var preview) || preview.ValueKind != JsonValueKind.Array)
        {
            return (0, false, false);
        }

        foreach (var cell in preview.EnumerateArray())
        {
            if (cell.ValueKind == JsonValueKind.Object
                && TryReadInt(cell, "enemy_index", out var enemyIndex)
                && enemyIndex == index
                && TryReadInt(cell, "total_damage", out var total))
            {
                var ignoresBlock = cell.TryGetProperty("ignores_block", out var flag)
                    && flag.ValueKind == JsonValueKind.True;
                return (Math.Max(0, total), ignoresBlock, true);
            }
        }

        return (0, false, false);
    }

    /// <summary>
    /// Whether playing this card changes a number another card's damage preview was computed from.
    /// </summary>
    /// <remarks>
    /// The preview is a snapshot of this frame. Strength raises every later hit and Vulnerable raises
    /// the damage the target takes, so after such a card the remaining cards' stated numbers are stale
    /// and a sum over them can only be an estimate -- and this class answers only what the numbers
    /// prove. Dexterity and Weak are deliberately not listed: they move block and the enemy's damage,
    /// never the damage this hand deals, so treating them as context changes would abstain on hands it
    /// can still prove.
    /// </remarks>
    private static bool ChangesDamageContext(JsonElement card)
    {
        var text = ReadString(card, "resolved_rules_text")
            ?? ReadString(card, "rules_text")
            ?? ReadString(card, "line")
            ?? string.Empty;
        return ContextPattern.IsMatch(text);
    }

    private static readonly System.Text.RegularExpressions.Regex ContextPattern = new(
        @"(?:力量|strength|易伤|vulnerable)",
        System.Text.RegularExpressions.RegexOptions.IgnoreCase
            | System.Text.RegularExpressions.RegexOptions.CultureInvariant);

    private static readonly System.Text.RegularExpressions.Regex BlockPattern = new(
        @"(?:获得|gain)\s*(?<n>[0-9]+)\s*(?:点格挡|block)",
        System.Text.RegularExpressions.RegexOptions.IgnoreCase
            | System.Text.RegularExpressions.RegexOptions.CultureInvariant);

    private static int Match(System.Text.RegularExpressions.Regex pattern, string text)
    {
        var match = pattern.Match(text);
        return match.Success && int.TryParse(match.Groups["n"].Value, out var value) ? value : 0;
    }

    private static bool TryReadHp(JsonElement owner, out int hp, out int maxHp)
    {
        hp = 0;
        maxHp = 0;
        if (TryReadInt(owner, "current_hp", out var current) && TryReadInt(owner, "max_hp", out maxHp))
        {
            hp = current;
            return true;
        }

        if (!owner.TryGetProperty("hp", out var element) || element.ValueKind != JsonValueKind.String)
        {
            return false;
        }

        var parts = (element.GetString() ?? string.Empty).Split('/');
        return parts.Length == 2 && int.TryParse(parts[0], out hp) && int.TryParse(parts[1], out maxHp);
    }

    private static string? ReadString(JsonElement owner, string name) =>
        owner.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;

    private static bool TryReadInt(JsonElement owner, string name, out int value)
    {
        value = 0;
        return owner.TryGetProperty(name, out var element)
            && element.ValueKind == JsonValueKind.Number
            && element.TryGetInt32(out value);
    }
}

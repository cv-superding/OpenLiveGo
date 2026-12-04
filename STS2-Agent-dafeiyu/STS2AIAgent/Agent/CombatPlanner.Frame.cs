using System.Globalization;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace STS2AIAgent.Agent;

/// <summary>
/// Reads one frame into the board and the hand cards the planner reasons about.
/// </summary>
/// <remarks>
/// Split out of <see cref="CombatPlanner"/> to keep that file inside its line budget, the same way
/// <c>GameStateService.CardPreview.cs</c> was split out of the state builder. Nothing here decides
/// anything: it turns a snapshot into a <see cref="CombatEvaluator.Position"/> and a set of
/// <see cref="Card"/> values, or refuses the frame when a field it needs is missing or unreadable.
/// </remarks>
internal static partial class CombatPlanner
{
    private static readonly Regex DamageEffect = new(
        @"(?:造成|deal)\s*(?<n>[0-9]+)\s*(?:点伤害|damage)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex BlockEffect = new(
        @"(?:获得|gain)\s*(?<n>[0-9]+)\s*(?:点格挡|block)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex StrengthEffect = new(
        @"(?:获得|gain)\s*(?<n>[0-9]+)\s*(?:点力量|strength)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex DexterityEffect = new(
        @"(?:获得|gain)\s*(?<n>[0-9]+)\s*(?:点敏捷|dexterity)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex VulnerableEffect = new(
        @"(?:给予|apply)\s*(?<n>[0-9]+)\s*(?:层易伤|vulnerable)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex WeakEffect = new(
        @"(?:给予|apply)\s*(?<n>[0-9]+)\s*(?:层虚弱|weak)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex SelfDamageEffect = new(
        @"(?:失去|lose)\s*(?<n>[0-9]+)\s*(?:点生命|hp)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    private static readonly Regex DrawEffect = new(
        @"(?:抽|draw)\s*(?<n>[0-9]+)\s*(?:张牌|card)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>
    /// Energy a card adds on play ("获得2点能量", "Gain 2 energy").
    /// </summary>
    /// <remarks>
    /// Without this a card like Bloodletting reads as "lose 3 HP, nothing else": its whole value is the
    /// two energy that pays for the rest of the turn, and the scorer priced it as pure self-damage. The
    /// 2026-12-03 log shows it played as <c>BLOODLETTING: no scored effect</c> -- the planner could not
    /// see what it bought.
    /// </remarks>
    private static readonly Regex EnergyEffect = new(
        @"(?:获得|gain)\s*(?<n>[0-9]+)\s*(?:点能量|energy)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>
    /// A card whose damage is the player's current block, such as Body Slam ("造成你当前格挡值的伤害").
    /// </summary>
    /// <remarks>
    /// This cannot be read as a fixed number, because the number is whatever block the player has when
    /// the card resolves -- and that is exactly what makes it strong after a defensive turn. The 2026-12-03
    /// run logged it as <c>BODY_SLAM: no scored effect</c> and skipped it every time, which is the
    /// worst reading of the one card whose value the board decides.
    /// </remarks>
    private static readonly Regex BlockAsDamage = new(
        @"(?:造成你当前格挡值的伤害|damage equal to your (?:current )?block)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>
    /// A card that installs "whenever you play an Attack, gain N Block" for the rest of the turn.
    /// </summary>
    /// <remarks>
    /// This is a trigger, not block on play. Rage's own text ("Whenever you play an Attack this turn,
    /// gain 3 Block") matched the plain block pattern, so the planner credited it 3 block immediately
    /// and treated the turn as defended -- while the game grants nothing until an Attack is actually
    /// played. Reading it here and suppressing <see cref="BlockEffect"/> is what separates the two.
    /// </remarks>
    private static readonly Regex AttackBlockTrigger = new(
        @"whenever you play an? attack[^.]*?gain\s+(?<n>[0-9]+)\s+block"
        + @"|每当你?打出(?:一张)?攻击牌[^。]*?获得\s*(?<n>[0-9]+)\s*点格挡",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>
    /// Whether this card states at least one effect the scorer can read.
    /// </summary>
    /// <remarks>
    /// A card the planner cannot read is not a card worth nothing -- it is a card whose value is
    /// unknown, and the two must not be confused. Measured on the 2026-12-03 build: an unparsed
    /// <c>INFERNAL_BLADE</c> scored 116 against a real kill's 104, because spending its energy removed
    /// the unspent-energy penalty while its unread effect cost nothing. That is the scorer rewarding
    /// ignorance, so an unreadable card is excluded instead of scored as zero.
    ///
    /// The game's own preview counts as a known effect, and is a better one than the text parse: it is
    /// the number the tooltip shows, with strength, vulnerable and upgrades already applied. It was not
    /// consulted here, so a card whose rules text this build cannot parse was dropped from the
    /// candidate set even when the frame stated its exact damage -- the offline benchmark's
    /// <c>BENCHMARK_PREVIEW</c> cards carry a preview and no text, dealt 0, and lost every math case.
    /// </remarks>
    private static bool HasKnownEffect(Card card) =>
        card.Damage > 0
        || card.DamageFromBlock
        || card.BlockGained > 0
        || card.Strength > 0
        || card.Dexterity > 0
        || card.Vulnerable > 0
        || card.Weak > 0
        || card.SelfDamage > 0
        || card.CardsDrawn > 0
        || card.EnergyGained > 0
        || card.AttackBlockTrigger > 0
        || card.Preview is { Count: > 0 } preview && preview.Values.Any(cell => cell.Damage > 0);

    /// <summary>A hand card as the planner reads it.</summary>
    /// <remarks>
    /// <see cref="Damage"/> and <see cref="DamageFromBlock"/> come from the rules text and are the
    /// fallback. <see cref="Preview"/> is the game's own answer -- per enemy, with strength, vulnerable
    /// and upgrades already applied -- and wins whenever it is present. Parsing text cannot see those
    /// modifiers, so a kill decided on <see cref="Damage"/> alone is a guess; the preview is the same
    /// number the card's tooltip would show.
    ///
    /// <see cref="AttackBlockTrigger"/> is the amount of block a later Attack would grant, not block
    /// this card grants now. Keeping it separate is what stops Rage from reading as an immediate Defend.
    /// </remarks>
    private readonly record struct Card(
        int Index,
        string Name,
        int Cost,
        int Damage,
        int BlockGained,
        int Strength,
        int Dexterity,
        int Vulnerable,
        int Weak,
        int SelfDamage,
        int CardsDrawn,
        int EnergyGained,
        bool Playable,
        bool DamageFromBlock,
        int AttackBlockTrigger,
        IReadOnlyDictionary<int, PreviewCell>? Preview);

    /// <summary>
    /// One enemy's previewed damage: the total, the per-hit number, how many hits, and whether the hit
    /// ignores block.
    /// </summary>
    /// <remarks>
    /// The per-hit number and the hit count are kept beside the total because a branch can change what
    /// each hit is worth (Vulnerable, Strength) and the game rounds per hit, not per total. Re-deriving
    /// the per-hit value from the total after the fact would round in the wrong place.
    ///
    /// <see cref="IgnoresBlock"/> is part of the number, not a footnote: a hit that ignores block deals
    /// its full damage whatever the enemy's block is, and a planner that subtracts block from it sees 0
    /// where the game would see a kill.
    /// </remarks>
    internal readonly record struct PreviewCell(int Damage, int PerHit, int Hits, bool IgnoresBlock);

    /// <summary>
    /// Reads the player, the enemies and every hand card. Returns false when the frame is not a
    /// readable combat, so the caller falls back instead of scoring a guess.
    /// </summary>
    private static bool TryReadBoard(
        string snapshotJson,
        out CombatEvaluator.Position board,
        out Dictionary<int, Card> cards)
    {
        board = default;
        cards = new Dictionary<int, Card>();
        if (string.IsNullOrWhiteSpace(snapshotJson))
        {
            return false;
        }

        try
        {
            using var document = JsonDocument.Parse(snapshotJson);
            var root = document.RootElement;
            if (root.ValueKind != JsonValueKind.Object)
            {
                return false;
            }

            var state = root.TryGetProperty("state", out var nested) && nested.ValueKind == JsonValueKind.Object
                ? nested
                : root;
            if (!string.Equals(ReadString(state, "screen"), "COMBAT", StringComparison.OrdinalIgnoreCase)
                || !state.TryGetProperty("combat", out var combat) || combat.ValueKind != JsonValueKind.Object
                || !combat.TryGetProperty("player", out var player) || player.ValueKind != JsonValueKind.Object
                || !TryReadHp(player, out var hp, out var maxHp)
                || !TryReadInt(player, "block", out var block)
                || !TryReadInt(player, "energy", out var energy))
            {
                return false;
            }

            var enemies = ReadEnemies(combat);
            if (enemies == null)
            {
                return false;
            }

            board = new CombatEvaluator.Position(hp, maxHp, block, energy, enemies,
                Strength: 0, Dexterity: 0, CardsDrawn: 0);

            if (combat.TryGetProperty("hand", out var hand) && hand.ValueKind == JsonValueKind.Array)
            {
                foreach (var element in hand.EnumerateArray())
                {
                    if (element.ValueKind != JsonValueKind.Object
                        || !TryReadInt(element, "i", out var index)
                        && !TryReadInt(element, "index", out index))
                    {
                        continue;
                    }

                    cards[index] = ReadCard(element, index);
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
    /// Reads every living enemy, or null when any of them states something this build cannot interpret.
    /// </summary>
    /// <remarks>
    /// An unknown intent makes the whole board unreadable rather than reading as "no attack". Treating
    /// a hidden intent as zero damage is how a blocker decides it is safe and dies.
    /// </remarks>
    private static CombatEvaluator.Enemy[]? ReadEnemies(JsonElement combat)
    {
        if (!combat.TryGetProperty("enemies", out var enemies) || enemies.ValueKind != JsonValueKind.Array)
        {
            return null;
        }

        var living = new List<CombatEvaluator.Enemy>();
        foreach (var enemy in enemies.EnumerateArray())
        {
            if (enemy.ValueKind != JsonValueKind.Object)
            {
                return null;
            }

            var dead = enemy.TryGetProperty("is_alive", out var isAlive) && isAlive.ValueKind == JsonValueKind.False
                || enemy.TryGetProperty("alive", out var alive) && alive.ValueKind == JsonValueKind.False;
            if (dead)
            {
                continue;
            }

            if (!TryReadHp(enemy, out var hp, out var maxHp) || hp <= 0
                || !TryReadInt(enemy, "block", out var block)
                || !TryReadIntents(enemy, out var incoming, out var buffing, out var debuffing, out var status)
                || !TryReadPowers(enemy, out var strength, out var vulnerable, out var weak))
            {
                return null;
            }

            living.Add(new CombatEvaluator.Enemy(hp, maxHp, block, incoming,
                buffing, debuffing, status, strength, vulnerable, weak));
        }

        return living.ToArray();
    }

    /// <summary>Shown attack total plus the intent kinds the threat model cares about.</summary>
    private static bool TryReadIntents(
        JsonElement enemy,
        out int incoming,
        out bool buffing,
        out bool debuffing,
        out bool status)
    {
        incoming = 0;
        buffing = false;
        debuffing = false;
        status = false;
        if (!enemy.TryGetProperty("intents", out var intents) || intents.ValueKind != JsonValueKind.Array)
        {
            return false;
        }

        var any = false;
        foreach (var intent in intents.EnumerateArray())
        {
            if (intent.ValueKind != JsonValueKind.Object)
            {
                return false;
            }

            any = true;
            var kind = ReadString(intent, "intent_type") ?? ReadString(intent, "type");
            if (string.IsNullOrEmpty(kind))
            {
                return false;
            }

            if (string.Equals(kind, "Attack", StringComparison.OrdinalIgnoreCase))
            {
                if (!TryReadInt(intent, "total_damage", out var total))
                {
                    if (!TryReadInt(intent, "damage", out var single)
                        || !TryReadInt(intent, "hits", out var hits) || hits <= 0)
                    {
                        return false;
                    }

                    total = single * hits;
                }

                incoming += total;
                continue;
            }

            if (string.Equals(kind, "Buff", StringComparison.OrdinalIgnoreCase))
            {
                buffing = true;
            }
            else if (string.Equals(kind, "Debuff", StringComparison.OrdinalIgnoreCase)
                || string.Equals(kind, "DebuffStrong", StringComparison.OrdinalIgnoreCase))
            {
                debuffing = true;
            }
            else if (string.Equals(kind, "Status", StringComparison.OrdinalIgnoreCase)
                || string.Equals(kind, "StatusCard", StringComparison.OrdinalIgnoreCase)
                || string.Equals(kind, "CardDebuff", StringComparison.OrdinalIgnoreCase))
            {
                // The game sends several spellings for "no damage, puts cards in my deck". Slimes use
                // StatusCard ("1"/"2" status cards into the discard) and it was not in this list, so a
                // four-slime fight made the whole board unreadable: the planner returned Plan.None, the
                // decider reported "not scoreable yet", and the loop burned its 150 s limit on a frame
                // holding three energy and four playable cards. CardDebuff is the same shape -- cards
                // added, no damage -- so it is read rather than refused.
                status = true;
            }
            else if (kind is not ("Defend" or "Escape" or "Heal" or "Sleep" or "Stun" or "Summon"))
            {
                // The rest of IntentType, checked against the enum rather than guessed at:
                // Attack, Buff, Debuff, DebuffStrong, Defend, Escape, Heal, Hidden, Summon, Sleep,
                // Stun, StatusCard, CardDebuff, DeathBlow, Unknown.
                //
                // Hidden and Unknown are refused on purpose: they can be anything, including an attack,
                // and reading a hidden intent as zero damage is how a blocker decides it is safe and
                // dies. DeathBlow is refused for the same reason -- it is a large attack this build
                // cannot size, and understating it is the dangerous direction. Everything else that
                // deals no direct damage is listed above and accepted.
                return false;
            }
        }

        return any;
    }

    /// <summary>Strength, Vulnerable and Weak from the compact power strings.</summary>
    private static bool TryReadPowers(
        JsonElement enemy,
        out int strength,
        out int vulnerable,
        out int weak)
    {
        strength = 0;
        vulnerable = 0;
        weak = 0;
        if (!enemy.TryGetProperty("powers", out var powers))
        {
            return true;
        }

        if (powers.ValueKind != JsonValueKind.Array)
        {
            return false;
        }

        foreach (var power in powers.EnumerateArray())
        {
            if (power.ValueKind == JsonValueKind.String)
            {
                // The compact view uses "STRENGTH_POWER 3"; raw frames use objects.
                var text = power.GetString() ?? string.Empty;
                var space = text.LastIndexOf(' ');
                if (space <= 0 || !int.TryParse(text[(space + 1)..], NumberStyles.Integer,
                        CultureInfo.InvariantCulture, out var amount))
                {
                    continue;
                }

                var id = text[..space];
                if (id.Contains("STRENGTH", StringComparison.Ordinal)) strength += amount;
                else if (id.Contains("VULNERABLE", StringComparison.Ordinal)) vulnerable += amount;
                else if (id.Contains("WEAK", StringComparison.Ordinal)) weak += amount;
                continue;
            }

            if (power.ValueKind != JsonValueKind.Object)
            {
                return false;
            }

            var powerId = ReadString(power, "power_id") ?? ReadString(power, "id") ?? string.Empty;
            if (!TryReadInt(power, "amount", out var value))
            {
                continue;
            }

            if (powerId.Contains("STRENGTH", StringComparison.Ordinal)) strength += value;
            else if (powerId.Contains("VULNERABLE", StringComparison.Ordinal)) vulnerable += value;
            else if (powerId.Contains("WEAK", StringComparison.Ordinal)) weak += value;
        }

        return true;
    }

    private static Card ReadCard(JsonElement element, int index)
    {
        var name = ReadString(element, "name") ?? ReadString(element, "card_id") ?? $"card {index}";
        var line = ReadString(element, "line") ?? string.Empty;
        var rules = ReadString(element, "resolved_rules_text") ?? ReadString(element, "rules_text");
        var text = string.IsNullOrWhiteSpace(rules) ? line : rules;
        var playable = !element.TryGetProperty("playable", out var flag) || flag.ValueKind != JsonValueKind.False;

        // A trigger is read before the plain block pattern, because the trigger's own wording contains
        // "gain 3 Block" and would otherwise be credited as block on play.
        var trigger = Match(AttackBlockTrigger, text);
        var blockGained = trigger > 0
            ? 0
            // The game's block preview wins over the rules-text number, for the same reason the damage
            // preview wins: Dexterity and relics change the real amount, and the text does not say so.
            : TryReadInt(element, "block_preview", out var blockPreview) ? blockPreview : Match(BlockEffect, text);

        return new Card(
            index,
            name,
            TryReadInt(element, "energy_cost", out var cost) ? cost : 0,
            Match(DamageEffect, text),
            blockGained,
            Match(StrengthEffect, text),
            Match(DexterityEffect, text),
            Match(VulnerableEffect, text),
            Match(WeakEffect, text),
            Match(SelfDamageEffect, text),
            Match(DrawEffect, text),
            Match(EnergyEffect, text),
            playable,
            BlockAsDamage.IsMatch(text),
            trigger,
            ReadDamagePreview(element));
    }

    /// <summary>
    /// Per-enemy damage from the game's own preview, or null when the frame carries none.
    /// </summary>
    /// <remarks>
    /// The game-side half builds this by calling <c>UpdateDynamicVarPreview</c> once per enemy, so the
    /// numbers already include strength, vulnerable, upgrades and any other modifier the card applies.
    /// A cell with no stated hit count contributes its per-hit damage only: understating a multi-hit
    /// card can only hide a kill, never invent one.
    /// </remarks>
    private static IReadOnlyDictionary<int, PreviewCell>? ReadDamagePreview(JsonElement element)
    {
        if (!element.TryGetProperty("damage_preview", out var array) || array.ValueKind != JsonValueKind.Array)
        {
            return null;
        }

        Dictionary<int, PreviewCell>? cells = null;
        foreach (var cell in array.EnumerateArray())
        {
            if (cell.ValueKind != JsonValueKind.Object
                || !TryReadInt(cell, "enemy_index", out var enemyIndex))
            {
                continue;
            }

            var statedPerHit = TryReadInt(cell, "per_hit", out var hit) ? hit : 0;
            var total = TryReadInt(cell, "total_damage", out var summed) ? summed : statedPerHit;
            var hits = TryReadInt(cell, "hits", out var statedHits) && statedHits > 0 ? statedHits : 1;

            // The per-hit number is what a branch rescales, because the game rounds each hit. When the
            // frame states only a total that does not divide evenly by the hit count, the per-hit value
            // is not recoverable, so the total is kept as a single hit: understating a multi-hit card
            // can only hide a kill, never invent one.
            var perHit = statedPerHit > 0
                ? statedPerHit
                : hits > 1 && total % hits == 0 ? total / hits : total;
            if (statedPerHit <= 0 && perHit == total)
            {
                hits = 1;
            }

            var unblockable = cell.TryGetProperty("ignores_block", out var flag)
                && flag.ValueKind == JsonValueKind.True;
            cells ??= new Dictionary<int, PreviewCell>();
            cells[enemyIndex] = new PreviewCell(Math.Max(0, total), Math.Max(0, perHit), hits, unblockable);
        }

        return cells;
    }

    private static int Match(Regex pattern, string text)
    {
        var match = pattern.Match(text);
        return match.Success && int.TryParse(match.Groups["n"].Value, NumberStyles.Integer,
            CultureInfo.InvariantCulture, out var value)
            ? value
            : 0;
    }

    private static bool TryReadHp(JsonElement owner, out int hp, out int maxHp)
    {
        hp = 0;
        maxHp = 0;
        // The compact view sends "34/80"; the raw frame sends current_hp and max_hp as numbers.
        if (TryReadInt(owner, "current_hp", out var current) && TryReadInt(owner, "max_hp", out maxHp))
        {
            hp = current;
            return true;
        }

        if (!owner.TryGetProperty("hp", out var element))
        {
            return false;
        }

        if (element.ValueKind == JsonValueKind.Number && element.TryGetInt32(out var numeric))
        {
            hp = numeric;
            maxHp = numeric;
            return true;
        }

        if (element.ValueKind != JsonValueKind.String)
        {
            return false;
        }

        var parts = (element.GetString() ?? string.Empty).Split('/');
        if (parts.Length != 2
            || !int.TryParse(parts[0], NumberStyles.Integer, CultureInfo.InvariantCulture, out hp)
            || !int.TryParse(parts[1], NumberStyles.Integer, CultureInfo.InvariantCulture, out maxHp))
        {
            return false;
        }

        return true;
    }

    private static bool TryReadInt(JsonElement owner, string name, out int value)
    {
        value = 0;
        if (owner.ValueKind != JsonValueKind.Object || !owner.TryGetProperty(name, out var element))
        {
            return false;
        }

        return element.ValueKind switch
        {
            JsonValueKind.Number => element.TryGetInt32(out value),
            JsonValueKind.String => int.TryParse(element.GetString(), NumberStyles.Integer,
                CultureInfo.InvariantCulture, out value),
            _ => false
        };
    }

    private static string? ReadString(JsonElement owner, string name) =>
        owner.ValueKind == JsonValueKind.Object
        && owner.TryGetProperty(name, out var element)
        && element.ValueKind == JsonValueKind.String
            ? element.GetString()
            : null;
}

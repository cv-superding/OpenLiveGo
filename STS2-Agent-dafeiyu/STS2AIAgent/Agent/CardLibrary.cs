using System.Text;
using System.Text.RegularExpressions;

namespace STS2AIAgent.Agent;

/// <summary>
/// The card catalogue: what each card id costs, what type it is, and what job it does.
/// </summary>
/// <remarks>
/// Read from <c>docs/game-knowledge/cards.md</c>, which the mod already embeds for the mechanics
/// lookup. Deckbuilding needs exactly these three facts and nothing else:
///
/// <list type="bullet">
/// <item><b>Cost</b>, because a 3-energy turn supports one expensive card plus two cheap actions and a
/// deck of 2-cost cards plays one card a turn.</item>
/// <item><b>Type</b> (Attack / Skill / Power), because that is what separates damage from block from a
/// scaling keystone without guessing at effect text.</item>
/// <item><b>Effect</b>, for the two jobs the type does not settle: draw and energy ("lubricant") and
/// scaling ("keystone").</item>
/// </list>
///
/// A card the catalogue does not carry is not guessed at. Its jobs come back as
/// <see cref="DeckPlanner.Job.None"/> unless its own text states them, and a reward scorer treats that
/// as worth almost nothing -- the same abstention the rest of this build uses. Inventing a job for an
/// unknown card is how a deck ends up full of cards nobody chose on purpose.
/// </remarks>
internal static class CardLibrary
{
    private const string CardsResource = "STS2AIAgent.GameKnowledge.cards.md";

    /// <summary>One card as the deckbuilder needs it.</summary>
    /// <remarks>
    /// <see cref="Effect"/> is the catalogue's own effect column, kept because the marginal scorer reads
    /// numbers out of it (damage, block, draw, energy, HP cost, strength) rather than only the job flags.
    /// <see cref="Engine"/> names the payoff mechanic a card is, or null for an ordinary card.
    /// </remarks>
    internal readonly record struct Card(
        string Id,
        int Cost,
        string Type,
        DeckPlanner.Job Jobs,
        bool ReplacesStarter,
        string Effect,
        string? Engine);

    /// <summary>Draw or energy: the cards that make the rest of a hand playable.</summary>
    private static readonly Regex LubricantText = new(
        @"(?:抽|draw)\s*[0-9]+\s*(?:张牌|card)|(?:获得|gain)\s*[0-9]+\s*(?:点能量|energy)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>
    /// Scaling that wins a long fight: strength, dexterity, and powers that compound every turn.
    /// </summary>
    /// <remarks>
    /// The guide's "keystone" step, kept to the mechanisms this build can read from the catalogue's
    /// effect column. A Power whose effect the catalogue does not spell out is not assumed to scale.
    ///
    /// Three things that used to sit in this pattern are deliberately gone, because each one turned a
    /// one-shot effect into a claim about the long fight:
    /// <list type="bullet">
    /// <item><b>Vulnerable.</b> Bash applies 2 Vulnerable for a few turns; that is an immediate debuff
    /// the deck cashes once, not a card that grows the deck's output over the fight. It stays
    /// <see cref="DeckPlanner.Job.Damage"/> and nothing else.</item>
    /// <item><b>"Copy" / "generated card".</b> Anger puts a copy of itself in the discard pile. That
    /// makes the deck wider, not stronger: the copy is the same 6 damage, so the card is still
    /// <see cref="DeckPlanner.Job.Damage"/>.</item>
    /// <item><b>Temporary block.</b> Rage's block lasts until the end of the turn, so it is
    /// <see cref="DeckPlanner.Job.Block"/> (see <see cref="RageText"/>) and never a keystone.</item>
    /// </list>
    /// </remarks>
    private static readonly Regex KeystoneText = new(
        @"(?:力量|strength|敏捷|dexterity|每回合|each turn|双倍|double)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>
    /// Rage's named effect: temporary block that triggers when an attack is played and expires at the
    /// end of the turn.
    /// </summary>
    /// <remarks>
    /// The catalogue states it as <c>Gain 3 Rage</c> with no "Block" word, so the block regex missed
    /// it and the card classified as no job at all. It is a defensive card -- that is its whole use --
    /// but a one-turn one, which is why this adds <see cref="DeckPlanner.Job.Block"/> and never
    /// <see cref="DeckPlanner.Job.Keystone"/>.
    /// </remarks>
    private static readonly Regex RageText = new(
        @"(?:获得|gain)\s*[0-9]+\s*(?:点)?\s*Rage\b",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>Block, read from the effect column rather than the type, because Skills can deal damage.</summary>
    private static readonly Regex BlockText = new(
        @"(?:获得|gain)\s*[0-9]+\s*(?:点格挡|block)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>Damage in the effect column, including "deal ? damage" for computed amounts.</summary>
    private static readonly Regex DamageText = new(
        @"(?:造成|deal)\s*[0-9?]+\s*(?:点伤害|damage)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>An effect that consumes a card, which is what an exhaust engine needs to be fed by.</summary>
    private static readonly Regex ExhaustText = new(
        @"消耗|exhaust",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>HP lost to a card: what a Rupture-style engine is fed by.</summary>
    private static readonly Regex HpLossText = new(
        @"失去\s*[0-9]+\s*点生命|lose\s*[0-9]+\s*hp",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>A trigger word: the effect happens on an event rather than once when played.</summary>
    private static readonly Regex TriggerText = new(
        @"每当|whenever",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    /// <summary>
    /// Cards that are never worth a slot: curses, statuses, and the starter cards a real deck replaces.
    /// </summary>
    private static readonly HashSet<string> Burdens = new(StringComparer.OrdinalIgnoreCase)
    {
        "ASCENDERS_BANE", "CLUMSY", "DECAY", "DOUBT", "INJURY", "NORMALITY", "PAIN", "PARASITE",
        "REGRET", "SHAME", "WRITHE", "BURN", "DAZED", "SLIMED", "WOUND"
    };

    /// <summary>Cards the starting deck is built from: any offer that does the job better replaces one.</summary>
    private static readonly HashSet<string> Starters = new(StringComparer.OrdinalIgnoreCase)
    {
        "STRIKE_IRONCLAD", "DEFEND_IRONCLAD", "BASH"
    };

    private static readonly Lazy<Dictionary<string, Card>> Catalogue = new(Load);

    /// <summary>
    /// The card with this id, or a card built from its own text when the catalogue does not carry it.
    /// </summary>
    /// <remarks>
    /// <paramref name="text"/> is the fallback: a reward option's line states the card's effect, so an
    /// uncatalogued card can still be classified by what it says. An id with neither is
    /// <see cref="DeckPlanner.Job.None"/>, which is the honest answer.
    /// </remarks>
    internal static Card Lookup(string? cardId, string? text)
    {
        var id = (cardId ?? string.Empty).Trim();
        if (id.Length > 0 && Catalogue.Value.TryGetValue(Normalize(id), out var known))
        {
            // The catalogue's effect column is the authority, but a card the caller names with its own
            // text may be a variant (upgraded) the catalogue lists once. Classifying the stated text as
            // well can only add a job the card actually does.
            return text is { Length: > 0 }
                ? known with { Jobs = known.Jobs | JobsOf(text) }
                : known;
        }

        return new Card(id, CostOf(text), string.Empty, JobsOf(text), false, text ?? string.Empty,
            EngineOf(id, text ?? string.Empty));
    }

    /// <summary>Classifies one card's effect text into the jobs it does.</summary>
    internal static DeckPlanner.Job JobsOf(string text)
    {
        if (string.IsNullOrWhiteSpace(text))
        {
            return DeckPlanner.Job.None;
        }

        var jobs = DeckPlanner.Job.None;
        if (DamageText.IsMatch(text)) jobs |= DeckPlanner.Job.Damage;
        if (BlockText.IsMatch(text) || RageText.IsMatch(text)) jobs |= DeckPlanner.Job.Block;
        if (LubricantText.IsMatch(text)) jobs |= DeckPlanner.Job.Lubricant;
        if (KeystoneText.IsMatch(text)) jobs |= DeckPlanner.Job.Keystone;
        return jobs;
    }

    /// <summary>The engine kinds this build can price: a payoff, and the resource that feeds it.</summary>
    internal const string ExhaustEngine = "exhaust";
    internal const string HpLossEngine = "hploss";

    /// <summary>
    /// The engine a card is the payoff FOR, or null when it is an ordinary card or a feeder.
    /// </summary>
    /// <remarks>
    /// An engine card is one whose stated effect only pays out when something else happens: Feel No
    /// Pain gains block whenever a card is exhausted, Dark Embrace draws whenever a card is exhausted,
    /// Rupture gains strength whenever HP is lost to a card. On its own such a card does nothing, so its
    /// worth is decided by how many feeders the deck already carries.
    ///
    /// This deliberately answers only the payoff side. A card that exhausts something is a FEEDER, and
    /// <see cref="HasExhaustSource"/> is what says so; listing feeders here as engines would make the
    /// deck count its own engines as support and pay for a payoff that still has nothing to fire on.
    ///
    /// Two facts are required before an uncatalogued card counts as an engine, and both come from its
    /// own text: a trigger word (<c>每当</c>/<c>whenever</c>) and the resource it reacts to.
    /// </remarks>
    internal static string? EngineOf(string cardId, string text)
    {
        var id = Normalize(cardId);
        if (KnownEngines.TryGetValue(id, out var known))
        {
            return known;
        }

        if (string.IsNullOrWhiteSpace(text) || !TriggerText.IsMatch(text))
        {
            return null;
        }

        if (ExhaustText.IsMatch(text)) return ExhaustEngine;
        if (HpLossText.IsMatch(text)) return HpLossEngine;
        return null;
    }

    /// <summary>
    /// The engine payoffs this build knows by id, because their catalogue line names the mechanic
    /// ("Gain 3 Feel No Pain") without restating the trigger the effect text carries in game.
    /// </summary>
    private static readonly Dictionary<string, string> KnownEngines = new(StringComparer.Ordinal)
    {
        ["feelnopain"] = ExhaustEngine,
        ["darkembrace"] = ExhaustEngine,
        ["rupture"] = HpLossEngine
    };

    /// <summary>Whether this card can exhaust something, which is what an exhaust payoff needs.</summary>
    internal static bool HasExhaustSource(string effect) =>
        !string.IsNullOrEmpty(effect) && ExhaustText.IsMatch(effect);

    /// <summary>Whether this card costs HP, which is what an HP-loss payoff needs.</summary>
    internal static bool HasHpLossSource(string effect) =>
        !string.IsNullOrEmpty(effect) && HpLossText.IsMatch(effect);

    /// <summary>The cost stated in a card line ("打击 [1费]" / "Bash [2]"), or 0 when none is stated.</summary>
    private static int CostOf(string? text)
    {
        if (string.IsNullOrEmpty(text))
        {
            return 0;
        }

        var match = CostText.Match(text);
        return match.Success && int.TryParse(match.Groups["n"].Value, out var cost) ? cost : 0;
    }

    private static readonly Regex CostText = new(
        @"\[\s*(?<n>[0-9]+)\s*(?:费)?\s*\]",
        RegexOptions.CultureInvariant);

    /// <summary>
    /// The frame's spelling of a catalogue name: "StrikeIronclad" becomes "STRIKE_IRONCLAD", which is
    /// the id the game sends.
    /// </summary>
    private static string IdOf(string pascalName)
    {
        var builder = new StringBuilder(pascalName.Length + 4);
        for (var i = 0; i < pascalName.Length; i++)
        {
            var c = pascalName[i];
            if (char.IsUpper(c) && i > 0)
            {
                builder.Append('_');
            }

            builder.Append(char.ToUpperInvariant(c));
        }

        return builder.ToString();
    }

    private static string Normalize(string id)
    {
        var builder = new StringBuilder(id.Length);
        foreach (var c in id)
        {
            if (char.IsLetterOrDigit(c))
            {
                builder.Append(char.ToLowerInvariant(c));
            }
        }

        return builder.ToString();
    }

    /// <summary>
    /// Reads the card table into <c>normalized name -> card</c>.
    /// </summary>
    /// <remarks>
    /// The table is Name | Cost | Type | Rarity | Target | Owner | Effect, so cost is cell 1, type is
    /// cell 2 and the effect is the last cell. A row with fewer cells is skipped rather than shifted.
    /// </remarks>
    private static Dictionary<string, Card> Load()
    {
        var table = new Dictionary<string, Card>(StringComparer.Ordinal);
        var text = ReadEmbedded(CardsResource);
        if (text == null)
        {
            // Missing resource: an empty catalogue means the deckbuilder falls back to effect text on
            // every card. That is degraded, not wrong, and it must not throw from a decision path.
            return table;
        }

        foreach (var line in text.Split('\n'))
        {
            if (line.Length == 0 || line[0] != '|')
            {
                continue;
            }

            var cells = SplitRow(line);
            if (cells.Count < 4)
            {
                continue;
            }

            var name = cells[0];
            if (name is "Name" || name.Length == 0 || name.All(c => c == '-'))
            {
                continue;
            }

            if (!int.TryParse(cells[1], out var cost))
            {
                // "X" and "?" are costs this build cannot price as a number; they still classify by
                // type and effect, and cost 0 keeps them out of the "too many expensive" count.
                cost = 0;
            }

            var type = cells[2];
            var effect = cells[^1];
            var jobs = JobsOf(effect);
            if (type is "Attack") jobs |= DeckPlanner.Job.Damage;

            // A Power is not automatically scaling. Feel No Pain and Dark Embrace are Powers whose
            // payoff is conditional on the deck feeding them; calling every Power a keystone is what
            // let an unsupported exhaust engine score like a finished one.
            var engine = EngineOf(IdOf(name), effect);
            if (type is "Power" && engine == null) jobs |= DeckPlanner.Job.Keystone;
            if (Burdens.Contains(name)) jobs |= DeckPlanner.Job.Burden;

            // The starters are named with the frame's SCREAMING_SNAKE ids while the catalogue keys are
            // PascalCase, so the comparison goes through the same normalization the lookup uses.
            var isStarter = Starters.Contains(name) || Starters.Contains(IdOf(name));
            table[Normalize(name)] = new Card(name, cost, type, jobs, isStarter, effect, engine);
        }

        return table;
    }

    /// <summary>The cells of one Markdown table row, with the pipes removed and each trimmed.</summary>
    private static List<string> SplitRow(string line)
    {
        var cells = new List<string>();
        var start = 1;
        for (var i = 1; i < line.Length; i++)
        {
            if (line[i] != '|')
            {
                continue;
            }

            if (line[i - 1] == '\\')
            {
                continue;
            }

            cells.Add(line[start..i].Trim());
            start = i + 1;
        }

        if (start < line.Length)
        {
            var tail = line[start..].Trim();
            if (tail.Length > 0)
            {
                cells.Add(tail);
            }
        }

        return cells;
    }

    private static string? ReadEmbedded(string name)
    {
        var assembly = typeof(CardLibrary).Assembly;
        using var stream = assembly.GetManifestResourceStream(name);
        if (stream == null)
        {
            return null;
        }

        using var reader = new StreamReader(stream, Encoding.UTF8, detectEncodingFromByteOrderMarks: true);
        return reader.ReadToEnd();
    }
}

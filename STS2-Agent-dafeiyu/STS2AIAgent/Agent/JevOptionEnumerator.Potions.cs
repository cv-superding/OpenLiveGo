using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>
/// How a potion becomes an option description.
/// </summary>
/// <remarks>
/// Kept apart from the enumerator because the enumerator is at its line budget, and because this is a
/// different question: the enumerator decides which options exist, while this decides what one of them
/// says. A potion's <c>line</c> is <c>"0: 爆炸安瓿：CombatOnly"</c> -- a slot number and a usage tag --
/// so the effect has to be read from <c>resolved_description</c>, whose placeholders the game fills
/// from the potion's own dynamic vars.
/// </remarks>
internal static partial class JevOptionEnumerator
{
    /// <summary>
    /// A potion's display line, built from the name and the RESOLVED description.
    /// </summary>
    /// <remarks>
    /// Measured on the 2026-12-03 run, the Explosive Ampoule arrived as
    /// "对所有敌人造成[blue]{Damage}[/blue]点伤害。" with no number, so nothing downstream could tell
    /// how much damage it dealt. With the placeholder resolved the line states the number, and the
    /// lethal arithmetic can use it.
    /// </remarks>
    internal static string ReadPotionLine(JsonElement potion)
    {
        var name = ReadString(potion, "name");
        var effect = ReadPotionEffect(potion);

        if (string.IsNullOrWhiteSpace(name))
        {
            // The compact view used to publish only `line` here, which is a slot number and a usage
            // tag. With `resolved_description` published too, the effect alone is worth more than
            // that line, so it is used when there is no name to prefix it with.
            return string.IsNullOrWhiteSpace(effect) ? ReadItemLine(potion) : effect!;
        }

        return string.IsNullOrWhiteSpace(effect) ? name : $"{name}：{effect}";
    }

    /// <summary>
    /// The effect text a potion's own numbers can be read from.
    /// </summary>
    /// <remarks>
    /// <c>resolved_description</c> is the game's description with its dynamic vars filled in, and it is
    /// the only field that states a number. <c>line</c> is a slot number and a usage tag
    /// ("0: 爆炸安瓿：CombatOnly"), and <c>description</c> keeps the raw <c>{Damage}</c> placeholder.
    /// The lethal-turn rescue regexes this text, so reading the wrong field means it never fires --
    /// which is what happened on the 2026-12-03 run, where three potions went undrunk through a fight
    /// that ended at 0/80.
    /// </remarks>
    internal static string? ReadPotionEffect(JsonElement potion)
    {
        foreach (var field in new[] { "resolved_description", "description" })
        {
            var text = ReadString(potion, field);
            if (!string.IsNullOrWhiteSpace(text))
            {
                return text.Trim();
            }
        }

        return null;
    }
}

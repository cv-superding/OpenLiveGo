using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>
/// Expands a pending card reward into one option per offered card plus an explicit skip.
/// </summary>
/// <remarks>
/// Split out of <see cref="JevOptionEnumerator"/> to keep that file inside its line budget. The 2026-12-03
/// run stalled here: the frame offered <c>choose_reward_card</c> with <c>pending_card_choice: true</c>
/// and <c>can_proceed: false</c>, the enumerator only knew <c>resolve_rewards</c>, and the loop picked
/// <c>collect_rewards_and_proceed</c> three times without the state moving. The offered cards were
/// never an option, so no deck could ever be built.
/// </remarks>
internal static class RewardOptions
{
    /// <summary>
    /// Expands the pending card-reward choice into one option per offered card plus a skip.
    /// </summary>
    /// <remarks>
    /// The 2026-12-03 run stalled on this screen: the frame offered <c>choose_reward_card</c> with
    /// <c>pending_card_choice: true</c> and <c>can_proceed: false</c>, but the enumerator only knew
    /// <c>resolve_rewards</c>, which is a different action for a different phase. The loop picked
    /// <c>collect_rewards_and_proceed</c> -- also not usable while a card is pending -- three times
    /// without the state moving, and stopped itself. The offered cards were never an option, so no
    /// deck could ever be built.
    /// </remarks>
    internal static void Expand(JsonElement state, List<JevOption> options)
    {
        if (!JevOptionEnumerator.TryGetProperty(state, "reward", out var reward)
            || reward.ValueKind != JsonValueKind.Object
            || !JevOptionEnumerator.TryGetArray(reward, "cards", out var cards))
        {
            return;
        }

        var expanded = 0;
        foreach (var card in cards.EnumerateArray())
        {
            if (card.ValueKind != JsonValueKind.Object || !JevOptionEnumerator.TryReadIndex(card, out var index))
            {
                continue;
            }

            expanded++;
            var line = JevOptionEnumerator.ReadCardLine(card);
            JevOptionEnumerator.AddOption(
                options,
                id: $"choose_reward_card:{index}",
                action: "choose_reward_card",
                description: string.IsNullOrEmpty(line) ? $"Take card {index}" : $"Take {line}",
                optionIndex: index);
        }

        if (expanded > 0)
        {
            JevOptionEnumerator.AddOption(
                options,
                id: "skip_reward_cards",
                action: "skip_reward_cards",
                description: "Skip these cards");
        }
    }

}

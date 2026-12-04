using System.Text.Json;
using STS2AIAgent.Config;
using STS2AIAgent.Llm;
using STS2AIAgent.Localization;

namespace STS2AIAgent.Agent;

/// <summary>
/// The prompt-side half of the tool loop: what a request may carry and how much of it fits.
/// </summary>
internal sealed partial class AgentLoop
{
    /// <summary>
    /// Why this request must not be sent, or null when it fits.
    /// </summary>
    /// <remarks>
    /// A provider that silently truncates a state section produces a decision made from a half-read
    /// board, and nothing downstream can tell that apart from a complete read. Estimating here turns
    /// that silent truncation into a named failure. Only <see cref="ContextPart.History"/> is
    /// droppable, so a request still too large after trimming has no legal answer but to stop.
    /// </remarks>
    private static string? OverWindowReason(
        List<LlmMessage> messages,
        ResolvedModel resolved,
        IReadOnlyList<LlmTool> tools,
        int round)
    {
        var context = ContextBudget.Prepare(
            messages,
            resolved.Model.SupportsTools ? tools : null,
            ContextCompaction.ResolveWindow(resolved.Model),
            maxOutput: null,
            round);
        return ContextBudget.Fits(context)
            ? null
            : Loc.T("模型上下文估算超出窗口，已停止发送。请检查模型窗口或输出上限。");
    }

    /// <summary>
    /// Tells a model that cannot call tools how to answer instead, by appending to the static system
    /// prompt at index 0. It belongs there rather than near the final instruction: it is part of the
    /// unchanging prefix, so it does not cost the steps that follow a cacheable message.
    /// </summary>
    private static void AppendJsonActFallbackIfNeeded(List<LlmMessage> messages, ResolvedModel resolved, bool allowAct)
    {
        if (resolved.Model.SupportsTools || !allowAct || messages.Count == 0 || messages[0].Role != "system")
        {
            return;
        }

        messages[0] = LlmMessage.System((messages[0].Content ?? string.Empty) + "\n\n" + PlayPrompt.JsonActFallback);
    }
}

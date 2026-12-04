using Godot;
using STS2AIAgent.Localization;

namespace STS2AIAgent.Ui;

/// <summary>
/// The "use a local decision model" shortcut on the Jev section of the settings page.
/// </summary>
/// <remarks>
/// Split out of AgentOverlayHost.Settings.cs, which is at its line budget. The Jev execution layer was
/// built around the hosted TypeSafe service, where a key is mandatory; a local model on loopback has no
/// auth, so pointing the layer at one means filling three fields at once -- base URL, model id and
/// protocol -- and clearing the key. Doing that by hand is where the layer silently stayed unusable.
///
/// Only the three Jev fields are touched. The play and conversation models are configured elsewhere on
/// purpose: this button must never be able to change which model plans strategy.
/// </remarks>
internal sealed partial class AgentOverlayHost
{
    /// <summary>Where llama-server serves Laya-Q8_0.gguf. Matches the model install notes.</summary>
    internal const string LocalLayaBaseUrl = "http://127.0.0.1:9931";

    /// <summary>llama-server reports its single loaded model as <c>local</c>.</summary>
    internal const string LocalLayaModel = "local";

    /// <summary>
    /// Fill in the loopback Laya endpoint and test it.
    /// </summary>
    private void UseLocalLaya()
    {
        if (_jevBaseUrlEdit == null || _jevModelEdit == null || _jevProtocolOption == null)
        {
            return;
        }

        _jevBaseUrlEdit.Text = LocalLayaBaseUrl;
        _jevModelEdit.Text = LocalLayaModel;
        // Laya speaks the TypeSafe /v1/systemone shape natively, not OpenAI chat.
        _jevProtocolOption.Selected = 0;
        if (_jevApiKeyEdit != null)
        {
            _jevApiKeyEdit.Text = string.Empty;
        }

        if (_jevTestStatus != null && _jevTestStatus.IsInsideTree())
        {
            _jevTestStatus.Text = Loc.T("已填入本地 Laya：") + LocalLayaBaseUrl +
                                  Loc.T("（无需 API Key，保存后点「测试 Jev 连接」）");
        }

        _ = TestJevConnectionAsync();
    }
}

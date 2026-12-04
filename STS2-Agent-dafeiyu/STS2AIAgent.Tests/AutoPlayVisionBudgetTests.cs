using System.Text.Json;
using STS2AIAgent.Agent;
using STS2AIAgent.Config;
using STS2AIAgent.Llm;

namespace STS2AIAgent.Tests;

/// <summary>
/// Auto-play must not spend a screenshot on a frame the compact state already describes.
/// </summary>
/// <remarks>
/// The live 2026-12-03 run recorded one fallback decision at 83,109 ms in the <c>decision</c> stage
/// while the same endpoint answered the same frame in 6-7 s from a text prompt. The play model
/// declares <c>supportsVision</c>, and the fallback path passed <c>attachRequested: true</c>
/// unconditionally, so every low-confidence turn captured the game view and attached it. The
/// player's <c>attachScreenshotInChat</c> switch governs chat and never reaches this path.
/// </remarks>
internal static class AutoPlayVisionBudgetTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> All()
    {
        yield return ("Vision.AutoPlaySendsNoScreenshot", () => Task.Run(AutoPlaySendsNoScreenshot));
    }

    private static async Task AutoPlaySendsNoScreenshot()
    {
        var settings = AgentSettings.CreateDefault();
        settings.DualLayerSoloEnabled = false;
        // The live play model declares vision support; that is what put a screenshot on every turn.
        settings.Models[0].SupportsVision = true;
        var bridge = new CountingBridge();
        var model = new RecordingModel();
        var loop = new AgentLoop(bridge, model, () => settings,
            narration: new NarrationDispatcher((_, _) => Task.CompletedTask))
        {
            GuidanceSource = _ => Task.FromResult<ViewerGuidance?>(null)
        };

        await loop.PlayOnceAsync(CancellationToken.None);

        Assert.Equal(1, model.Calls);
        Assert.Equal(0, bridge.ScreenshotCalls);
        Assert.False(model.LastRequest!.Messages.Any(message => message.ImageJpeg is { Length: > 0 }),
            "an auto-play turn must not carry a screenshot the compact state already describes");
    }

    private sealed class RecordingModel : ILlmClientFactory, ILlmClient
    {
        public int Calls { get; private set; }
        public LlmRequest? LastRequest { get; private set; }
        public ILlmClient Create(LlmEndpoint endpoint, TimeSpan? requestTimeout = null) => this;
        public Task<LlmCompletion> CompleteAsync(LlmRequest request, CancellationToken token)
        {
            Calls++;
            LastRequest = request;
            return Task.FromResult(new LlmCompletion
            {
                ToolCalls = new[] { new LlmToolCall { Id = "a", Name = "act", ArgumentsJson = "{\"action\":\"end_turn\"}" } },
                Usage = new LlmUsage { PromptTokens = 5, CompletionTokens = 1, TotalTokens = 6 }
            });
        }
        public Task<string> PingAsync(string model, CancellationToken token) => Task.FromResult("ok");
        public Task<bool> ProbeToolCallingAsync(string model, LlmTool tool, string prompt, CancellationToken token) => Task.FromResult(true);
    }

    private sealed class CountingBridge : IGameBridge
    {
        private const string State = "{\"screen\":\"COMBAT\",\"turn\":2,\"available_actions\":[\"play_card\",\"end_turn\"],"
            + "\"combat\":{\"hand\":[{\"i\":0,\"targets\":[]}],\"player\":{\"hp\":\"70/80\",\"block\":0,\"energy\":3}}}";
        private const string Actions = "[{\"name\":\"play_card\",\"requires_index\":true},{\"name\":\"end_turn\"}]";
        public int ScreenshotCalls { get; private set; }
        public Task<string> GetCompactStateJsonAsync(CancellationToken token) => Task.FromResult(State);
        public Task<string> GetRawStateJsonAsync(CancellationToken token) => Task.FromResult(State);
        public Task<string> GetAvailableActionsJsonAsync(CancellationToken token) => Task.FromResult(Actions);
        public Task<string> GetActionSnapshotJsonAsync(CancellationToken token) =>
            Task.FromResult("{\"state\":" + State + ",\"available_actions\":" + Actions + "}");
        public Task<string> GetScreenAsync(CancellationToken token) => Task.FromResult("COMBAT");
        public Task<string> ActAsync(string action, int? cardIndex, int? targetIndex, int? optionIndex,
            int? x, int? y, string? tool, CancellationToken token, bool rawState = false) =>
            Task.FromResult("{\"status\":\"completed\",\"stable\":true}");
        public Task<bool> WaitUntilActionableAsync(TimeSpan timeout, CancellationToken token) => Task.FromResult(true);
        public Task<string> GetGameDataItemJsonAsync(string collection, string itemId, CancellationToken token) => Task.FromResult("null");
        public Task<string> GetGameDataItemsJsonAsync(string collection, IReadOnlyList<string> ids, CancellationToken token) => Task.FromResult("{}");
        public Task<string> GetRelevantGameDataJsonAsync(string collection, IReadOnlyList<string> ids, CancellationToken token) => Task.FromResult("{}");
        public Task<byte[]?> CaptureScreenshotJpegAsync(CancellationToken token)
        {
            ScreenshotCalls++;
            return Task.FromResult<byte[]?>(new byte[] { 1, 2, 3 });
        }
    }
}

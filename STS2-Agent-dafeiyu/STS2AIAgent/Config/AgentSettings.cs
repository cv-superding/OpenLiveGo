namespace STS2AIAgent.Config;

internal sealed class AgentSettings
{
    public List<LlmEndpoint> Endpoints { get; set; } = new();

    public List<LlmModelConfig> Models { get; set; } = new();

    public string? ConversationModelId { get; set; }

    public string? PlayModelId { get; set; }

    public string? VisionModelId { get; set; }

    public string ThinkingIntensity { get; set; } = "medium";

    /// <summary>
    /// Per-request timeout for LLM completions, in seconds. Null or non-positive uses the client
    /// default (10 minutes). A provider that stalls a stream used to hold a turn for the full ten
    /// minutes with the status line frozen on "requesting the model"; a configurable cap lets a
    /// slow deployment fail visibly instead.
    /// </summary>
    public int? LlmRequestTimeoutSeconds { get; set; }

    /// <summary>Per-request timeout for Jev system-one calls, in seconds. Null or non-positive means 90.</summary>
    public int? JevRequestTimeoutSeconds { get; set; }

    /// <summary>
    /// Minimum wait between two auto-play turn actions, in milliseconds. Null or non-positive uses
    /// the default (1200ms). The turn loop used to move straight on when nothing failed, which read
    /// as the agent slamming through cards faster than a viewer can follow.
    /// </summary>
    public int? AutoPlayStepMs { get; set; }

    /// <summary>Opt-in fluid pacing and non-blocking post-action narration. False preserves legacy behavior.</summary>
    public bool FluidPlayEnabled { get; set; }

    /// <summary>Wait briefly for actual audio start, then play while speech continues. Opt-in only.</summary>
    public bool NarrationOverlapEnabled { get; set; }

    /// <summary>Maximum pre-action wait for the narrator's audio-start ACK, in milliseconds.</summary>
    public int NarrationStartBudgetMs { get; set; } = 300;

    public int ResolveNarrationStartBudgetMs() => NarrationStartBudgetMs > 0
        ? Math.Clamp(NarrationStartBudgetMs, 1, 2000) : 300;

    public string ResolveNarrationMode() => NarrationOverlapEnabled ? "overlap" : FluidPlayEnabled ? "fluidafter" : "before";

    /// <summary>
    /// Records a restricted evidence receipt with each accepted decision (build id, run/turn, card
    /// identity, pre/post state references). Off by default: the references are hashes and the
    /// payload is bounded, but they are still per-decision disk writes.
    /// </summary>
    public bool DecisionEvidenceEnabled { get; set; }

    /// <summary>Upper bound on <see cref="SpectatorHighlightMs"/>; anything larger is a stalled turn.</summary>
    public const int MaxSpectatorHighlightMs = 2000;

    /// <summary>
    /// A pause between highlighting a play and making it, so a viewer can follow the move. Off by
    /// default; this is the fallback beat when no narrator is speaking, because a real audio start
    /// already provides one. Ported from CharTyr/STS2-Agent v0.20.0.
    /// </summary>
    public int SpectatorHighlightMs { get; set; }

    public int ResolveSpectatorHighlightMs() => SpectatorHighlightMs > 0
        ? Math.Clamp(SpectatorHighlightMs, 1, MaxSpectatorHighlightMs) : 0;

    /// <summary>A preset supplies defaults only; explicit timeout overrides remain reversible.</summary>
    public int ResolveLlmRequestTimeoutSeconds() =>
        LlmRequestTimeoutSeconds is > 0 ? LlmRequestTimeoutSeconds.Value : FluidPlayEnabled ? 90 : 600;

    public TimeSpan ResolveAutoPlayStepDelay(int requestsSpent, TimeSpan elapsed)
    {
        var interval = TimeSpan.FromMilliseconds(AutoPlayStepMs is > 0
            ? AutoPlayStepMs.Value : FluidPlayEnabled ? 250 : 1200);
        // A cached plan did not wait for the model, so retain a small, visible post-settle gap.
        // For model turns, count the time already spent instead of stacking an unconditional pause.
        if (!FluidPlayEnabled || requestsSpent <= 0) return interval;
        var spent = elapsed > TimeSpan.Zero ? elapsed : TimeSpan.Zero;
        return spent < interval ? interval - spent : TimeSpan.Zero;
    }

    public string Hotkey { get; set; } = "F8";

    /// <summary>
    /// The overlay's colour theme id. Stored as a plain string so Config does not depend on the UI
    /// assembly; the overlay normalises an unknown value to the default when it reads it, which is
    /// what keeps a hand-edited settings file from leaving the panel unthemed.
    /// </summary>
    public string OverlayTheme { get; set; } = "slate";

    public bool AttachStateInChat { get; set; } = true;

    public bool AttachScreenshotInChat { get; set; }

    public bool OverlayVisibleOnStart { get; set; }

    public bool HasSeenFirstRunGuide { get; set; }

    /// <summary>Companion picks the preselected character and readies up by itself. Set false to choose for it via the companion API.</summary>
    public bool CompanionAutoSelectCharacter { get; set; } = true;

    /// <summary>
    /// After a run ends, clear the timeline unlock screens and start the next run without waiting for
    /// the player.
    /// </summary>
    /// <remarks>
    /// Measured on 2026-12-03: the run ended, the game opened the timeline, and the session stopped with
    /// <c>run_end</c> and parked there. Nothing in the build answered a timeline epoch, the unlock
    /// screen it opens, or the character-select embark, so the only way forward was the player's mouse.
    /// Off by default: starting runs is the one action here that spends the player's time and changes
    /// their progress, and it must be asked for.
    /// </remarks>
    public bool AutoStartNextRun { get; set; }

    /// <summary>
    /// Character id to play when <see cref="AutoStartNextRun"/> starts a run. Null keeps whichever
    /// character the game preselects.
    /// </summary>
    public string? AutoStartCharacterId { get; set; }

    public List<ModelRoleTestRecord> RoleTests { get; set; } = new();

    /// <summary>Per-model verification results, keyed by model id. Written by the per-model test.</summary>
    public List<ModelTestRecord> ModelTests { get; set; } = new();

    public float? OverlayLeft { get; set; }

    public float? OverlayTop { get; set; }

    public string McpServerPath { get; set; } = string.Empty;

    public int McpPort { get; set; } = 8765;

    public bool McpEnabled { get; set; }

    public int? MaxSessionTokens { get; set; }

    public int? MaxSessionRequests { get; set; }

    public bool ProactiveChatEnabled { get; set; }

    public string ProactiveChatTone { get; set; } = STS2AIAgent.Agent.ProactiveChatTones.Default;

    /// <summary>
    /// Which mode the overlay's play page shows: <c>"solo"</c> (single-player AI play) or
    /// <c>"coop"</c> (multiplayer AI teammate). Only one mode is active at a time; the play page
    /// switches its whole content area on this value.
    /// </summary>
    public string OverlayPlayMode { get; set; } = "solo";

    /// <summary>Whether the play-page conversation renders the model's reasoning alongside its replies.</summary>
    public bool ShowThinkingInChat { get; set; }

    /// <summary>
    /// The language the model replies in: <c>"auto"</c> (follow the player), <c>"zh"</c> or
    /// <c>"en"</c>. Injected into the system prompt for both chat and play turns.
    /// </summary>
    public string ReplyLanguage { get; set; } = "auto";

    /// <summary>Dual-layer decision mode for solo play: Jev executes each action, the LLM only plans strategy.</summary>
    public bool DualLayerSoloEnabled { get; set; }

    /// <summary>Dual-layer decision mode for the multiplayer AI teammate.</summary>
    public bool DualLayerCoopEnabled { get; set; }

    /// <summary>TypeSafe API base URL for the Jev execution model.</summary>
    public string JevBaseUrl { get; set; } = "https://api.typesafe.ai";

    /// <summary>TypeSafe API key for the Jev execution model. Secret; never logged or exported.</summary>
    public string JevApiKey { get; set; } = string.Empty;

    /// <summary>Jev model id or alias (for example <c>jev-latest</c>).</summary>
    public string JevModel { get; set; } = "jev-latest";

    /// <summary>
    /// Wire protocol the Jev execution layer speaks. <c>systemone</c> is the TypeSafe
    /// <c>/v1/systemone</c> service; <c>chat</c> asks an ordinary OpenAI-compatible endpoint the same
    /// typed questions, so an endpoint the player already has can execute actions.
    /// </summary>
    /// <remarks>
    /// A separate setting rather than a second endpoint list on purpose: the play and conversation
    /// models are configured elsewhere, and this layer must not be able to change them. Switching it
    /// only changes how the execution layer is asked, never which model plans strategy.
    /// </remarks>
    public string JevProtocol { get; set; } = JevProtocols.SystemOne;

    /// <summary>
    /// Confidence below which a Jev decision falls back to the LLM for that turn. Clamped to 0..1.
    /// </summary>
    public double JevConfidenceThreshold { get; set; } = 0.35;

    /// <summary>True when the Jev execution model has enough configuration to be usable.</summary>
    /// <remarks>
    /// A base URL alone is enough. The hosted TypeSafe service needs a key, but a local decision model
    /// (Laya behind llama-server on 127.0.0.1) has no auth at all, and requiring one made the whole
    /// execution layer refuse to start against it. Whether a key is actually needed is the endpoint's
    /// call: it answers 401 if it wants one, which the settings page reports.
    /// </remarks>
    public bool HasJevConfigured()
    {
        return !string.IsNullOrWhiteSpace(JevBaseUrl);
    }

    public STS2AIAgent.Agent.SessionBudgetGuard CreateBudgetGuard(int initialTokens = 0, int initialRequests = 0)
    {
        return new STS2AIAgent.Agent.SessionBudgetGuard(MaxSessionTokens, MaxSessionRequests, initialTokens, initialRequests);
    }

    public LlmModelConfig? FindModel(string? modelId)
    {
        if (string.IsNullOrWhiteSpace(modelId))
        {
            return null;
        }

        return Models.FirstOrDefault(model =>
            string.Equals(model.Id, modelId, StringComparison.OrdinalIgnoreCase));
    }

    public LlmEndpoint? FindEndpoint(string? endpointId)
    {
        if (string.IsNullOrWhiteSpace(endpointId))
        {
            return null;
        }

        return Endpoints.FirstOrDefault(endpoint =>
            string.Equals(endpoint.Id, endpointId, StringComparison.OrdinalIgnoreCase));
    }

    public ResolvedModel? TryResolveConversationModel()
    {
        return TryResolveRoleModel(ConversationModelId);
    }

    public ResolvedModel ResolveConversationModel()
    {
        return ResolveRoleModel(ConversationModelId, required: true, roleName: "conversation");
    }

    public ResolvedModel? TryResolvePlayModel()
    {
        var playId = string.IsNullOrWhiteSpace(PlayModelId) ? ConversationModelId : PlayModelId;
        return TryResolveRoleModel(playId);
    }

    public ResolvedModel? TryResolveVisionModel()
    {
        return TryResolveRoleModel(VisionModelId);
    }

    public ResolvedModel ResolvePlayModel()
    {
        return TryResolvePlayModel()
            ?? throw new InvalidOperationException("Select a conversation or play model in the agent settings.");
    }

    public static AgentSettings CreateDefault()
    {
        var endpoint = new LlmEndpoint
        {
            Id = "default",
            Name = "OpenAI Compatible",
            BaseUrl = "https://api.openai.com/v1",
            ApiKey = string.Empty,
            Enabled = true
        };
        var model = new LlmModelConfig
        {
            Id = "default-model",
            EndpointId = endpoint.Id,
            Model = "gpt-4o",
            DisplayName = "gpt-4o",
            SupportsVision = false,
            SupportsTools = true,
            ThinkingMode = "auto",
            ThinkingIntensity = "medium"
        };

        return new AgentSettings
        {
            Endpoints = { endpoint },
            Models = { model },
            ConversationModelId = model.Id,
            Hotkey = "F8",
            AttachStateInChat = true,
            OverlayVisibleOnStart = false,
            HasSeenFirstRunGuide = false
        };
    }

    public void EnsureValidShape()
    {
        Endpoints ??= new List<LlmEndpoint>();
        Models ??= new List<LlmModelConfig>();
        RoleTests ??= new List<ModelRoleTestRecord>();
        ModelTests ??= new List<ModelTestRecord>();
        if (Endpoints.Count == 0 && Models.Count == 0)
        {
            var defaults = CreateDefault();
            Endpoints = defaults.Endpoints;
            Models = defaults.Models;
            ConversationModelId ??= defaults.ConversationModelId;
        }

        foreach (var endpoint in Endpoints)
        {
            if (string.IsNullOrWhiteSpace(endpoint.Id))
            {
                endpoint.Id = Guid.NewGuid().ToString("N")[..8];
            }
        }

        foreach (var model in Models)
        {
            if (string.IsNullOrWhiteSpace(model.Id))
            {
                model.Id = Guid.NewGuid().ToString("N")[..8];
            }

            if (string.IsNullOrWhiteSpace(model.ThinkingIntensity))
            {
                model.ThinkingIntensity = string.IsNullOrWhiteSpace(ThinkingIntensity)
                    ? "medium"
                    : ThinkingIntensity;
            }

            if (model.ContextWindow is <= 0)
            {
                model.ContextWindow = null;
            }
        }

        if (string.IsNullOrWhiteSpace(ThinkingIntensity))
        {
            ThinkingIntensity = "medium";
        }

        if (string.IsNullOrWhiteSpace(Hotkey))
        {
            Hotkey = "F8";
        }

        if (OverlayLeft is float left && (float.IsNaN(left) || float.IsInfinity(left)))
        {
            OverlayLeft = null;
        }

        if (OverlayTop is float top && (float.IsNaN(top) || float.IsInfinity(top)))
        {
            OverlayTop = null;
        }

        if (McpPort is < 1 or > 65535)
        {
            McpPort = 8765;
        }

        McpServerPath = McpServerPath?.Trim() ?? string.Empty;

        if (MaxSessionTokens is <= 0)
        {
            MaxSessionTokens = null;
        }

        if (MaxSessionRequests is <= 0)
        {
            MaxSessionRequests = null;
        }

        if (LlmRequestTimeoutSeconds is <= 0)
        {
            LlmRequestTimeoutSeconds = null;
        }

        if (JevRequestTimeoutSeconds is <= 0)
        {
            JevRequestTimeoutSeconds = null;
        }

        ProactiveChatTone = STS2AIAgent.Agent.ProactiveChatTones.Normalize(ProactiveChatTone);

        if (string.IsNullOrWhiteSpace(OverlayPlayMode) ||
            (OverlayPlayMode != "solo" && OverlayPlayMode != "coop"))
        {
            OverlayPlayMode = "solo";
        }

        if (ReplyLanguage is not ("auto" or "zh" or "en"))
        {
            ReplyLanguage = "auto";
        }

        JevBaseUrl = string.IsNullOrWhiteSpace(JevBaseUrl)
            ? "https://api.typesafe.ai"
            : JevBaseUrl.Trim().TrimEnd('/');
        JevApiKey = JevApiKey?.Trim() ?? string.Empty;
        if (string.IsNullOrWhiteSpace(JevModel))
        {
            JevModel = "jev-latest";
        }

        // An unrecognised protocol falls back to the service this setting has always meant, so a
        // hand-edited or older settings file keeps working instead of pointing the layer nowhere.
        JevProtocol = string.Equals(JevProtocol?.Trim(), JevProtocols.Chat, StringComparison.OrdinalIgnoreCase)
            ? JevProtocols.Chat
            : JevProtocols.SystemOne;

        if (double.IsNaN(JevConfidenceThreshold) || double.IsInfinity(JevConfidenceThreshold))
        {
            JevConfidenceThreshold = 0.35;
        }

        JevConfidenceThreshold = Math.Clamp(JevConfidenceThreshold, 0.0, 1.0);
    }

    private ResolvedModel ResolveRoleModel(string? modelId, bool required, string roleName)
    {
        var resolved = TryResolveRoleModel(modelId);
        if (resolved != null)
        {
            return resolved;
        }

        if (!required)
        {
            throw new InvalidOperationException($"Model for role '{roleName}' is not configured.");
        }

        throw new InvalidOperationException($"Select a {roleName} model in the agent settings.");
    }

    private ResolvedModel? TryResolveRoleModel(string? modelId)
    {
        var model = FindModel(modelId);
        if (model == null)
        {
            return null;
        }

        var endpoint = FindEndpoint(model.EndpointId);
        if (endpoint == null || !endpoint.Enabled)
        {
            return null;
        }

        return new ResolvedModel(endpoint, model);
    }
}

/// <summary>
/// The wire protocols the Jev execution layer can speak. Kept beside the settings that store one so
/// the config, the runtime and the settings page cannot drift onto different spellings.
/// </summary>
internal static class JevProtocols
{
    /// <summary>The TypeSafe <c>/v1/systemone</c> decision service.</summary>
    public const string SystemOne = "systemone";

    /// <summary>An ordinary OpenAI-compatible <c>/chat/completions</c> endpoint.</summary>
    public const string Chat = "chat";
}

internal sealed class LlmEndpoint
{
    public string Id { get; set; } = Guid.NewGuid().ToString("N")[..8];

    public string Name { get; set; } = "Endpoint";

    public string BaseUrl { get; set; } = "https://api.openai.com/v1";

    public string ApiKey { get; set; } = string.Empty;

    public bool Enabled { get; set; } = true;
}

internal sealed class LlmModelConfig
{
    public string Id { get; set; } = Guid.NewGuid().ToString("N")[..8];

    public string EndpointId { get; set; } = string.Empty;

    public string Model { get; set; } = "gpt-4o";

    public string DisplayName { get; set; } = string.Empty;

    public bool SupportsVision { get; set; }

    public bool SupportsTools { get; set; } = true;

    public string ThinkingMode { get; set; } = "auto";

    public string ThinkingIntensity { get; set; } = string.Empty;

    /// <summary>
    /// This model's input context window, in tokens. Null or a non-positive value means the default
    /// 256,000. It is a model capability, not a spend cap.
    /// </summary>
    public int? ContextWindow { get; set; }

    public string Label => string.IsNullOrWhiteSpace(DisplayName) ? Model : DisplayName;

    public ThinkingIntensity GetThinkingIntensity()
    {
        return ThinkingIntensityMap.Parse(ThinkingIntensity);
    }
}

internal sealed record ResolvedModel(LlmEndpoint Endpoint, LlmModelConfig Model);

/// <summary>
/// The per-model verification record: connectivity plus a real tool-calling probe. Keyed by model
/// id with a fingerprint of endpoint/model/key, so editing any of those invalidates the badge.
/// </summary>
internal sealed class ModelTestRecord
{
    public string ModelId { get; set; } = string.Empty;

    /// <summary>unverified | verified | failed</summary>
    public string Status { get; set; } = "unverified";

    /// <summary>unknown | supported | unsupported — the tool-calling probe's answer.</summary>
    public string Tools { get; set; } = "unknown";

    public string? Fingerprint { get; set; }

    public string? Error { get; set; }

    public string? TestedAt { get; set; }
}

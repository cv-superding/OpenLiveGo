using STS2AIAgent.Config;

namespace STS2AIAgent.Tests;

internal static class SettingsExperienceRegressionTests
{
    public static IEnumerable<(string Name, Func<Task> Body)> AllFluid()
    {
        yield return ("Fluid.Settings.LegacyDefaults", () => Task.Run(FluidLegacyDefaults));
        yield return ("Fluid.Settings.RoundTripAndRollback", () => Task.Run(FluidRoundTripAndRollback));
        yield return ("Fluid.Settings.ClonePreservesPacing", () => Task.Run(FluidClonePreservesPacing));
        yield return ("Fluid.Settings.TimeoutAndSpacingOverrides", () => Task.Run(FluidTimeoutAndSpacingOverrides));
    }

    private static AgentSettings FluidSettings(bool enabled = true) =>
        System.Text.Json.JsonSerializer.Deserialize<AgentSettings>(
            "{\"FluidPlayEnabled\":" + (enabled ? "true" : "false") + "}")!;

    // Reflection keeps the pre-feature suite executable: a missing setting is a failed behavior,
    // not a compiler error that could be mistaken for the requested regression red light.
    private static T Resolve<T>(AgentSettings settings, string method, params object[] args)
    {
        var member = typeof(AgentSettings).GetMethod(method);
        Assert.NotNull(member);
        return (T)member!.Invoke(settings, args)!;
    }

    private static void FluidLegacyDefaults()
    {
        var legacy = System.Text.Json.JsonSerializer.Deserialize<AgentSettings>("{}")!;
        Assert.Equal("before", Resolve<string>(legacy, "ResolveNarrationMode"));
        Assert.Equal(600, Resolve<int>(legacy, "ResolveLlmRequestTimeoutSeconds"));
        Assert.Equal(TimeSpan.FromMilliseconds(1200),
            Resolve<TimeSpan>(legacy, "ResolveAutoPlayStepDelay", 1, TimeSpan.FromSeconds(5)));
    }

    private static void FluidRoundTripAndRollback()
    {
        var settings = FluidSettings();
        settings.Endpoints.Add(new LlmEndpoint { Id = "chosen", ApiKey = "keep-key", BaseUrl = "https://example.test/v1" });
        settings.Models.Add(new LlmModelConfig { Id = "chosen-model", EndpointId = "chosen", Model = "keep-model" });
        settings.ConversationModelId = "chosen-model";
        settings.JevApiKey = "keep-jev-key";
        var json = System.Text.Json.JsonSerializer.Serialize(SettingsClone.Clone(settings));
        var restored = System.Text.Json.JsonSerializer.Deserialize<AgentSettings>(json)!;
        Assert.Equal("fluidafter", Resolve<string>(restored, "ResolveNarrationMode"));
        Assert.Equal(90, Resolve<int>(restored, "ResolveLlmRequestTimeoutSeconds"));
        Assert.Null(restored.LlmRequestTimeoutSeconds);
        Assert.Equal("chosen-model", restored.ConversationModelId);
        Assert.Equal("keep-model", restored.Models[0].Model);
        Assert.Equal("keep-key", restored.Endpoints[0].ApiKey);
        Assert.Equal("keep-jev-key", restored.JevApiKey);
        Assert.False(restored.DualLayerSoloEnabled);
        Assert.False(restored.DualLayerCoopEnabled);
        var enabled = typeof(AgentSettings).GetProperty("FluidPlayEnabled");
        Assert.NotNull(enabled);
        enabled!.SetValue(restored, false);
        Assert.Equal("before", Resolve<string>(restored, "ResolveNarrationMode"));
        Assert.Equal(600, Resolve<int>(restored, "ResolveLlmRequestTimeoutSeconds"));
        Assert.Equal(TimeSpan.FromMilliseconds(1200),
            Resolve<TimeSpan>(restored, "ResolveAutoPlayStepDelay", 0, TimeSpan.Zero));
    }

    private static void FluidClonePreservesPacing()
    {
        var source = FluidSettings();
        source.AutoPlayStepMs = 875;
        source.LlmRequestTimeoutSeconds = 45;
        source.JevRequestTimeoutSeconds = 17;
        var clone = SettingsClone.Clone(source);
        Assert.Equal<int?>(875, clone.AutoPlayStepMs);
        Assert.Equal<int?>(45, clone.LlmRequestTimeoutSeconds);
        Assert.Equal<int?>(17, clone.JevRequestTimeoutSeconds);
        Assert.Equal("fluidafter", Resolve<string>(clone, "ResolveNarrationMode"));
    }

    private static void FluidTimeoutAndSpacingOverrides()
    {
        var settings = FluidSettings();
        foreach (var invalid in new int?[] { null, 0, -1 })
        {
            settings.LlmRequestTimeoutSeconds = invalid;
            settings.AutoPlayStepMs = invalid;
            settings.EnsureValidShape();
            Assert.Equal(90, Resolve<int>(settings, "ResolveLlmRequestTimeoutSeconds"));
            Assert.Equal(TimeSpan.FromMilliseconds(250),
                Resolve<TimeSpan>(settings, "ResolveAutoPlayStepDelay", 0, TimeSpan.FromSeconds(5)));
            Assert.Equal(TimeSpan.Zero,
                Resolve<TimeSpan>(settings, "ResolveAutoPlayStepDelay", 1, TimeSpan.FromSeconds(5)));
            Assert.Equal(TimeSpan.FromMilliseconds(150),
                Resolve<TimeSpan>(settings, "ResolveAutoPlayStepDelay", 1, TimeSpan.FromMilliseconds(100)));
        }
        Assert.Equal(TimeSpan.FromMilliseconds(250),
            Resolve<TimeSpan>(settings, "ResolveAutoPlayStepDelay", 1, TimeSpan.FromMilliseconds(-100)));
        settings.AutoPlayStepMs = 900;
        settings.LlmRequestTimeoutSeconds = 180;
        Assert.Equal(180, Resolve<int>(settings, "ResolveLlmRequestTimeoutSeconds"));
        Assert.Equal(TimeSpan.FromMilliseconds(900),
            Resolve<TimeSpan>(settings, "ResolveAutoPlayStepDelay", 0, TimeSpan.FromSeconds(5)));
        Assert.Equal(TimeSpan.FromMilliseconds(600),
            Resolve<TimeSpan>(settings, "ResolveAutoPlayStepDelay", 1, TimeSpan.FromMilliseconds(300)));
    }

    public static void EndpointRemovalBlocksDisabledEndpointReferences()
    {
        var settings = AgentSettings.CreateDefault();
        settings.Endpoints[0].Enabled = false;

        var impact = SettingsBinding.EndpointRemoval(settings, settings.Endpoints[0].Id);

        Assert.True(impact.Blocked);
        Assert.Contains("模型绑定此端点", impact.Message);
    }

    public static void EndpointRemovalIncludesFallbackPlayReference()
    {
        var settings = AgentSettings.CreateDefault();
        settings.PlayModelId = null;

        var impact = SettingsBinding.EndpointRemoval(settings, settings.Endpoints[0].Id);

        Assert.True(impact.Blocked);
        Assert.Contains("对话模型", impact.Message);
        Assert.Contains("游玩模型", impact.Message);
    }

    public static void ModelRemovalReportsEveryRoleReference()
    {
        var settings = AgentSettings.CreateDefault();
        var model = settings.Models[0];
        settings.VisionModelId = model.Id;
        settings.PlayModelId = model.Id;

        var impact = SettingsBinding.ModelRemoval(settings, model.Id);

        Assert.True(impact.Blocked);
        Assert.Contains("对话模型", impact.Message);
        Assert.Contains("游玩模型", impact.Message);
        Assert.Contains("视觉模型", impact.Message);
    }

    public static void ModelRemovalAllowsUnreferencedModel()
    {
        var settings = AgentSettings.CreateDefault();
        var unreferenced = new LlmModelConfig
        {
            EndpointId = settings.Endpoints[0].Id,
            Model = "unreferenced-model"
        };
        settings.Models.Add(unreferenced);

        var impact = SettingsBinding.ModelRemoval(settings, unreferenced.Id);

        Assert.False(impact.Blocked);
    }
}

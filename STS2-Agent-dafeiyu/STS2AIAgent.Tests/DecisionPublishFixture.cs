using System.Reflection;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using STS2AIAgent.Agent;

namespace STS2AIAgent.Tests;

/// <summary>
/// Executes the actual PublishDecision body, not a string-presence contract. Only the game service's
/// lock and transport sink are hosted offline. Entry DTO types unavailable in the dynamic assembly
/// become JsonElement; the production publish body is not rewritten or simulated.
/// </summary>
internal static class DecisionPublishFixture
{
    private static readonly Lazy<MethodInfo> Publish = new(Compile);

    public static string Invoke(DecisionLogEntry entry) =>
        (string)Publish.Value.Invoke(null, new object[] { JsonSerializer.Serialize(entry) })!;

    private static MethodInfo Compile()
    {
        var service = CSharpSyntaxTree.ParseText(AgentSourceFixture.Read("STS2AIAgent/Server/GameEventService.cs")).GetRoot();
        var method = service.DescendantNodes().OfType<MethodDeclarationSyntax>()
            .Single(m => m.Identifier.ValueText == "PublishDecision");
        var log = CSharpSyntaxTree.ParseText(AgentSourceFixture.Read("STS2AIAgent/Agent/DecisionLog.cs")).GetRoot();
        var record = log.DescendantNodes().OfType<RecordDeclarationSyntax>()
            .Single(r => r.Identifier.ValueText == nameof(DecisionLogEntry));
        record = record.WithParameterList(record.ParameterList!.WithParameters(
            new SeparatedSyntaxList<ParameterSyntax>().AddRange(record.ParameterList.Parameters.Select(p =>
                p.Identifier.ValueText is "timings" or "evidence" ? p.WithType(SyntaxFactory.ParseTypeName("JsonElement? ")) : p))));
        var source = """
            using System;
            using System.Collections.Generic;
            using System.Linq;
            using System.Text.Json;
            namespace STS2AIAgent.Agent
            {
            """ + record.ToFullString() + """
            internal sealed class DecisionPublishHost
            {
                private readonly object _gate = new();
                private string _sent = "";
                private void Publish(string type, object data) => _sent = JsonSerializer.Serialize(new { type, data });
            """ + method.ToFullString() + """
                public static string Run(string json)
                {
                    var host = new DecisionPublishHost();
                    host.PublishDecision(JsonSerializer.Deserialize<DecisionLogEntry>(json)!);
                    return host._sent;
                }
            }
            }
            """;
        var trusted = ((string?)AppContext.GetData("TRUSTED_PLATFORM_ASSEMBLIES"))!.Split(Path.PathSeparator);
        var compilation = CSharpCompilation.Create("DecisionPublishProbe_" + Guid.NewGuid().ToString("N"),
            new[] { CSharpSyntaxTree.ParseText(source) }, trusted.Select(p => MetadataReference.CreateFromFile(p)),
            new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary).WithNullableContextOptions(NullableContextOptions.Enable));
        using var output = new MemoryStream();
        var result = compilation.Emit(output);
        Assert.True(result.Success, "Offline PublishDecision host did not compile: " + string.Join("; ", result.Diagnostics
            .Where(d => d.Severity == DiagnosticSeverity.Error).Take(4)));
        return Assembly.Load(output.ToArray()).GetType("STS2AIAgent.Agent.DecisionPublishHost")!.GetMethod("Run")!;
    }
}

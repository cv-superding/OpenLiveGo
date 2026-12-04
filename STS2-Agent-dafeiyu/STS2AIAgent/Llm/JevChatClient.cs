using System.Net;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace STS2AIAgent.Llm;

/// <summary>
/// An <see cref="IJevClient"/> that answers Jev's typed questions with an ordinary OpenAI-compatible
/// chat completion instead of the TypeSafe <c>/v1/systemone</c> service.
/// </summary>
/// <remarks>
/// <para>
/// The dual-layer engine only needs "pick one of these legal options, with a confidence" -- it does not
/// need TypeSafe's specific host. This transport turns each <see cref="JevQuestion"/> into one chat
/// request and reads a small JSON object back, so an endpoint the player already has can stand in for
/// the execution layer. It is selected by the Jev protocol setting; nothing here reads the play or
/// conversation model configuration, so choosing it cannot change what the LLM layer uses.
/// </para>
/// <para>
/// Answers are requested as a single-line JSON object, and the probability distribution is normalised
/// before it is handed back, because the decider compares <c>confidence</c> against a threshold and an
/// unnormalised distribution would make that comparison meaningless. A model that answers with only a
/// choice and no distribution gets full confidence: it committed to one option and reported nothing
/// that could lower it, and inventing a number there would fabricate a signal the model never gave.
/// </para>
/// <para>
/// The API key is never logged: no exception message and no body snapshot carries it.
/// </para>
/// </remarks>
internal sealed class JevChatClient : IJevClient
{
    /// <summary>The protocol id this client serves, as stored in the Jev protocol setting.</summary>
    internal const string ProtocolId = "chat";

    private const string ChatPath = "/chat/completions";

    private const string ModelsPath = "/models";

    /// <summary>
    /// Caps the state text sent per question. A combat frame is a few kilobytes; this bound only stops
    /// a pathological snapshot from turning one decision into an expensive request.
    /// </summary>
    internal const int MaxStateChars = 60_000;

    /// <summary>
    /// Output ceiling per question. The answer is a short JSON object, so this leaves room for the
    /// shape plus a little slack without inviting a long explanation the parser would have to discard.
    /// </summary>
    internal const int MaxOutputTokens = 256;

    private static readonly HttpClient SharedHttp = new() { Timeout = Timeout.InfiniteTimeSpan };

    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = null,
        DefaultIgnoreCondition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull
    };

    private readonly HttpClient _http;
    private readonly string _baseUrl;
    private readonly string _apiKey;
    private readonly string _model;
    private readonly int _maxRetries;
    private readonly Func<int, TimeSpan> _retryDelay;
    private readonly TimeSpan _requestTimeout;

    /// <param name="baseUrl">
    /// OpenAI-compatible base URL, for example <c>https://host/v1</c>. A bare host with no path gets
    /// <c>/v1</c> appended, which is the shape every documented deployment of this protocol uses.
    /// </param>
    /// <param name="apiKey">Bearer token. Secret: never logged, never rendered in an exception.</param>
    /// <param name="model">Model id sent with each question.</param>
    public JevChatClient(
        string baseUrl,
        string apiKey,
        string model,
        HttpClient? httpClient = null,
        int maxRetries = JevClient.DefaultMaxRetries,
        Func<int, TimeSpan>? retryDelay = null,
        TimeSpan? requestTimeout = null)
    {
        _apiKey = (apiKey ?? string.Empty).Trim();
        _model = (model ?? string.Empty).Trim();
        _maxRetries = maxRetries;
        _retryDelay = retryDelay ?? JevClient.DefaultRetryDelay;
        _http = httpClient ?? SharedHttp;
        _requestTimeout = requestTimeout is { } timeout && timeout > TimeSpan.Zero
            ? timeout
            : JevClient.DefaultRequestTimeout;

        var trimmed = (baseUrl ?? string.Empty).Trim().TrimEnd('/');
        if (trimmed.Length == 0)
        {
            throw new JevException("Jev base URL is empty.", JevExceptionKind.Config);
        }

        if (!Uri.TryCreate(trimmed, UriKind.Absolute, out var uri)
            || uri.Scheme is not ("http" or "https") || uri.UserInfo.Length != 0
            || uri.Query.Length != 0 || uri.Fragment.Length != 0)
        {
            throw new JevException("Jev base URL must be an HTTP(S) service URL without credentials, query, or fragment.", JevExceptionKind.Config);
        }

        // A key is optional: a loopback decision model has no auth. See JevClient for the same note.

        if (_model.Length == 0)
        {
            throw new JevException("Jev model id is empty.", JevExceptionKind.Config);
        }

        _baseUrl = uri.AbsolutePath is "" or "/" ? trimmed + "/v1" : trimmed;
    }

    public async Task<JevResponse> SystemOneAsync(JevRequest request, CancellationToken cancellationToken)
    {
        ArgumentNullException.ThrowIfNull(request);
        if (request.Questions.Count == 0)
        {
            return new JevResponse { Model = _model, Answers = new Dictionary<string, JevAnswer>() };
        }

        var stateText = BoundedState(request.State);
        var model = string.IsNullOrWhiteSpace(request.Model) ? _model : request.Model;

        // The questions in one Jev call are independent, so they run together: two round trips in
        // series would make a single frame cost double the latency for no benefit.
        var pending = request.Questions.Select(pair =>
            AnswerAsync(model, stateText, pair.Key, pair.Value, cancellationToken)).ToArray();
        var results = await Task.WhenAll(pending).ConfigureAwait(false);

        var answers = new Dictionary<string, JevAnswer>(StringComparer.Ordinal);
        var input = 0;
        var output = 0;
        foreach (var (id, answer, promptTokens, completionTokens) in results)
        {
            answers[id] = answer;
            input += promptTokens;
            output += completionTokens;
        }

        return new JevResponse
        {
            Model = model,
            Answers = answers,
            Usage = new JevUsage { InputTokens = input, OutputTokens = output }
        };
    }

    public async Task<string> PingAsync(CancellationToken cancellationToken)
    {
        try
        {
            return await SendAsync(
                () => CreateRequest(HttpMethod.Get, _baseUrl + ModelsPath, body: null),
                DescribeModels,
                cancellationToken).ConfigureAwait(false);
        }
        catch (JevException ex)
        {
            // A settings screen shows this string; it is a status line, not a stack trace.
            return ex.Message;
        }
    }

    /// <summary>Answers one question, returning its id, the parsed answer and its token accounting.</summary>
    private async Task<(string Id, JevAnswer Answer, int InputTokens, int OutputTokens)> AnswerAsync(
        string model, string stateText, string id, JevQuestion question, CancellationToken cancellationToken)
    {
        var (system, user, keys) = BuildPrompt(stateText, question);
        // Built per attempt, not once: a deployment that rejects response_format or enable_thinking
        // makes SendAsync retry, and the retry has to leave that field out rather than resend the body.
        string Body() => JsonSerializer.Serialize(new Dictionary<string, object?>
        {
            ["model"] = model,
            ["messages"] = new object[]
            {
                new Dictionary<string, string> { ["role"] = "system", ["content"] = system },
                new Dictionary<string, string> { ["role"] = "user", ["content"] = user }
            },
            ["temperature"] = 0,
            ["max_tokens"] = MaxOutputTokens,
            // A reasoning model spends this budget on hidden thinking and truncates before the JSON,
            // which reads as "no choice" rather than as an error. Measured on the DeepSeek flash
            // channel: thinking on, ~2000ms and 256 tokens burned; off, ~650ms and 9-12 tokens.
            ["enable_thinking"] = _withoutEnableThinking ? null : false,
            ["response_format"] = _withoutResponseFormat
                ? null
                : new Dictionary<string, string> { ["type"] = "json_object" }
        }, JsonOptions);

        var payload = await SendAsync(
            () => CreateRequest(HttpMethod.Post, _baseUrl + ChatPath, Body()),
            text => text,
            cancellationToken).ConfigureAwait(false);

        var parsed = ReadCompletion(payload, id);
        var answer = question.Type switch
        {
            "choice" => ChoiceAnswer(parsed, keys),
            "score" => ScoreAnswer(parsed, keys, question.Criteria),
            _ => new JevAnswer { Type = question.Type, Noul = Clamp01(parsed.Noul) }
        };
        return (id, answer, parsed.PromptTokens, parsed.CompletionTokens);
    }

    private static JevAnswer ChoiceAnswer(Completion parsed, List<string>? keys)
    {
        var probabilities = Normalize(parsed.Probabilities, keys);
        var choice = parsed.Choice ?? string.Empty;
        if (!probabilities.ContainsKey(choice))
        {
            // A model that names no option it was offered cannot be trusted with its own confidence:
            // take the distribution's peak so the decider still sees what the model actually ranked.
            choice = probabilities.Count == 0
                ? string.Empty
                : probabilities.Aggregate((left, right) => left.Value >= right.Value ? left : right).Key;
        }

        return new JevAnswer
        {
            Type = "choice",
            Choice = choice,
            Probabilities = probabilities,
            Confidence = probabilities.TryGetValue(choice, out var confidence) ? confidence : null
        };
    }

    private static JevAnswer ScoreAnswer(Completion parsed, List<string>? keys, object? criteria)
    {
        var probabilities = Normalize(parsed.Probabilities, keys);
        double? score = parsed.Score;
        if (score == null && probabilities.Count > 0)
        {
            // Without an explicit level, the distribution's own expected position is the answer.
            score = probabilities.Sum(pair => int.TryParse(pair.Key, out var level) ? level * pair.Value : 0);
        }

        var legend = new Dictionary<string, string>();
        if (criteria is IEnumerable<string> levels)
        {
            var index = 0;
            foreach (var level in levels)
            {
                legend[index.ToString()] = level;
                index++;
            }
        }

        return new JevAnswer
        {
            Type = "score",
            Score = score,
            Legend = legend.Count > 0 ? legend : null,
            Probabilities = probabilities,
            Confidence = probabilities.Count > 0 ? probabilities.Values.Max() : null
        };
    }

    /// <summary>Builds the system/user pair for one question and the option ids it may answer with.</summary>
    private static (string System, string User, List<string>? Keys) BuildPrompt(string stateText, JevQuestion question)
    {
        var text = question.Instructions as string
            ?? (question.Instructions is null
                ? string.Empty
                : JsonSerializer.Serialize(question.Instructions, JsonOptions));
        List<string>? keys = null;

        switch (question.Type)
        {
            case "choice" when question.Criteria is IDictionary<string, object> options:
                keys = options.Keys.ToList();
                text += "\n\nChoose exactly one option id:\n"
                    + string.Join('\n', options.Select(option => $"- {option.Key}: {option.Value}"));
                break;
            case "score" when question.Criteria is IEnumerable<string> levels:
                var list = levels.ToList();
                keys = Enumerable.Range(0, list.Count).Select(index => index.ToString()).ToList();
                text += "\n\nRate on this ordered scale:\n"
                    + string.Join('\n', list.Select((level, index) => $"- {index}: {level}"));
                break;
            case "noul":
                text += "\n\nAnswer yes or no.";
                break;
        }

        var shape = question.Type switch
        {
            "choice" => "{\"choice\":\"<one option id>\",\"probabilities\":{"
                + string.Join(',', (keys ?? new List<string>()).Select(key => $"\"{key}\":<0..1>")) + "}}",
            "score" => "{\"score\":<decimal level>,\"probabilities\":{"
                + string.Join(',', (keys ?? new List<string>()).Select(key => $"\"{key}\":<0..1>")) + "}}",
            _ => "{\"noul\":<0..1>}"
        };
        var rule = question.Type switch
        {
            "choice" => "probabilities sum to 1; \"choice\" is one of the option ids verbatim.",
            "score" => "probabilities sum to 1, indexed by the level numbers above.",
            _ => "\"noul\" is the probability the answer is yes."
        };

        var system = "Answer one typed decision question about a game state.\n"
            + "Reply with ONLY a compact JSON object on a single line. No explanation, no reasoning, "
            + "no code fence, no extra keys.\n"
            + $"Shape: {shape}\n{rule}";
        return (system, $"Question:\n{text}\n\nGame state (JSON):\n{stateText}", keys);
    }

    private static string BoundedState(JsonNode? state)
    {
        var text = state?.ToJsonString(JsonOptions) ?? "{}";
        return text.Length <= MaxStateChars ? text : text[..MaxStateChars];
    }

    private static double Clamp01(double? value) =>
        value is { } number && !double.IsNaN(number) ? Math.Clamp(number, 0.0, 1.0) : 0.0;

    /// <summary>Normalises the reported distribution, filling absent option ids with zero.</summary>
    private static Dictionary<string, double> Normalize(
        Dictionary<string, double>? reported, List<string>? keys)
    {
        var cleaned = new Dictionary<string, double>(StringComparer.Ordinal);
        foreach (var pair in reported ?? new Dictionary<string, double>())
        {
            if (!double.IsNaN(pair.Value) && !double.IsInfinity(pair.Value))
            {
                cleaned[pair.Key] = Math.Clamp(pair.Value, 0.0, 1.0);
            }
        }

        if (keys is { Count: > 0 })
        {
            cleaned = keys.ToDictionary(key => key, key => cleaned.GetValueOrDefault(key), StringComparer.Ordinal);
        }

        var total = cleaned.Values.Sum();
        if (total <= 0)
        {
            return cleaned.Count == 0
                ? cleaned
                : cleaned.Keys.ToDictionary(key => key, _ => 1.0 / cleaned.Count, StringComparer.Ordinal);
        }

        return cleaned.ToDictionary(pair => pair.Key, pair => pair.Value / total, StringComparer.Ordinal);
    }

    /// <summary>Reads the assistant message out of a chat completion and parses the JSON object in it.</summary>
    private Completion ReadCompletion(string payload, string questionId)
    {
        JsonDocument document;
        try
        {
            document = JsonDocument.Parse(payload);
        }
        catch (JsonException ex)
        {
            throw new JevException($"Jev chat response was not valid JSON: {SafeText(ex.Message)}", JevExceptionKind.Server);
        }

        using (document)
        {
            var root = document.RootElement;
            var content = string.Empty;
            if (root.ValueKind == JsonValueKind.Object
                && root.TryGetProperty("choices", out var choices) && choices.ValueKind == JsonValueKind.Array
                && choices.GetArrayLength() > 0
                && choices[0].TryGetProperty("message", out var message)
                && message.TryGetProperty("content", out var text) && text.ValueKind == JsonValueKind.String)
            {
                content = text.GetString() ?? string.Empty;
            }

            var input = 0;
            var output = 0;
            if (root.ValueKind == JsonValueKind.Object && root.TryGetProperty("usage", out var usage)
                && usage.ValueKind == JsonValueKind.Object)
            {
                input = usage.TryGetProperty("prompt_tokens", out var p) && p.TryGetInt32(out var pi) ? pi : 0;
                output = usage.TryGetProperty("completion_tokens", out var c) && c.TryGetInt32(out var ci) ? ci : 0;
            }

            var answer = ExtractObject(content)
                ?? throw new JevException(
                    $"Jev chat answer to \"{questionId}\" was not a JSON object: {Snapshot(content)}",
                    JevExceptionKind.Server);

            return new Completion(
                answer.TryGetProperty("choice", out var choice) && choice.ValueKind == JsonValueKind.String
                    ? choice.GetString()
                    : null,
                answer.TryGetProperty("score", out var score) && score.TryGetDouble(out var scoreValue)
                    ? scoreValue
                    : null,
                answer.TryGetProperty("noul", out var noul) && noul.TryGetDouble(out var noulValue)
                    ? noulValue
                    : null,
                ReadProbabilities(answer),
                input,
                output);
        }
    }

    private static Dictionary<string, double> ReadProbabilities(JsonElement answer)
    {
        var probabilities = new Dictionary<string, double>(StringComparer.Ordinal);
        if (answer.TryGetProperty("probabilities", out var map) && map.ValueKind == JsonValueKind.Object)
        {
            foreach (var property in map.EnumerateObject())
            {
                if (property.Value.TryGetDouble(out var value))
                {
                    probabilities[property.Name] = value;
                }
            }
        }

        return probabilities;
    }

    /// <summary>
    /// Finds the JSON object in a model answer, tolerating a fenced block or a sentence around it.
    /// Returns null when there is no object at all, which the caller reports rather than guesses at.
    /// </summary>
    private static JsonElement? ExtractObject(string content)
    {
        var trimmed = (content ?? string.Empty).Trim();
        var start = trimmed.IndexOf('{');
        var end = trimmed.LastIndexOf('}');
        if (start < 0 || end <= start)
        {
            return null;
        }

        try
        {
            using var document = JsonDocument.Parse(trimmed[start..(end + 1)]);
            return document.RootElement.ValueKind == JsonValueKind.Object
                ? document.RootElement.Clone()
                : null;
        }
        catch (JsonException)
        {
            return null;
        }
    }

    /// <summary>
    /// Sends one request, retrying a 429 with the server's hint and a dropped connection once, the same
    /// bounded policy the system-one transport uses.
    /// </summary>
    private async Task<T> SendAsync<T>(
        Func<HttpRequestMessage> requestFactory,
        Func<string, T> parse,
        CancellationToken cancellationToken)
    {
        var attempt = 0;
        while (true)
        {
            attempt++;
            var (response, failure) = await SendOnceAsync(requestFactory, cancellationToken).ConfigureAwait(false);
            if (response is { } received)
            {
                using (received)
                {
                    if (received.StatusCode == HttpStatusCode.TooManyRequests)
                    {
                        var seconds = ReadRetryAfterSeconds(received) ?? JevClient.DefaultRetryAfterSeconds;
                        if (attempt <= _maxRetries)
                        {
                            await Task.Delay(_retryDelay(seconds), cancellationToken).ConfigureAwait(false);
                            continue;
                        }

                        throw new JevException(
                            $"Jev rate limit persisted through {attempt - 1} retries.",
                            JevExceptionKind.RateLimited,
                            (int)HttpStatusCode.TooManyRequests,
                            retryAfterSeconds: Math.Clamp(seconds, 0, JevClient.MaxRetryAfterSeconds));
                    }

                    var body = await received.Content.ReadAsStringAsync(cancellationToken).ConfigureAwait(false);
                    if (received.IsSuccessStatusCode)
                    {
                        return parse(body);
                    }

                    // Some deployments reject response_format; retrying without it is worth one attempt
                    // because the prompt already asks for JSON on its own. enable_thinking is a
                    // non-standard extension (vLLM/Qwen honour it, plain OpenAI rejects it), so it
                    // gets the same one-shot drop.
                    if (received.StatusCode == HttpStatusCode.BadRequest && attempt <= _maxRetries)
                    {
                        if (!_withoutEnableThinking
                            && body.Contains("enable_thinking", StringComparison.OrdinalIgnoreCase))
                        {
                            _withoutEnableThinking = true;
                            continue;
                        }

                        if (!_withoutResponseFormat
                            && body.Contains("response_format", StringComparison.OrdinalIgnoreCase))
                        {
                            _withoutResponseFormat = true;
                            continue;
                        }
                    }

                    var status = (int)received.StatusCode;
                    var kind = status is >= 400 and < 500 and not (408 or 429)
                        ? JevExceptionKind.Config
                        : JevExceptionKind.Network;
                    throw new JevException($"Jev HTTP {status}: {Snapshot(SafeText(body))}", kind, status);
                }
            }

            if (attempt <= _maxRetries)
            {
                await Task.Delay(_retryDelay(Math.Min(attempt, 8)), cancellationToken).ConfigureAwait(false);
                continue;
            }

            throw failure!;
        }
    }

    /// <summary>
    /// Set when a deployment rejected <c>response_format</c>; the retry then leaves it out. One client
    /// serves one endpoint, so remembering it avoids paying the rejection on every later question.
    /// </summary>
    private bool _withoutResponseFormat;

    /// <summary>
    /// Set when a deployment rejected <c>enable_thinking</c>. Same one-endpoint-one-client reasoning as
    /// <see cref="_withoutResponseFormat"/>: an endpoint that does not know the field would otherwise
    /// 400 on every question, and a reasoning endpoint that does know it must not be allowed to spend
    /// the output budget on hidden thinking.
    /// </summary>
    private bool _withoutEnableThinking;

    private async Task<(HttpResponseMessage? Response, JevException? Failure)> SendOnceAsync(
        Func<HttpRequestMessage> requestFactory,
        CancellationToken cancellationToken)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        timeout.CancelAfter(_requestTimeout);
        HttpRequestMessage? request = null;
        try
        {
            request = requestFactory();
            var response = await _http.SendAsync(request, HttpCompletionOption.ResponseContentRead, timeout.Token)
                .ConfigureAwait(false);
            return (response, null);
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            // The caller owns this token, so its cancellation must reach the ordinary plumbing.
            throw;
        }
        catch (OperationCanceledException)
        {
            return (null, new JevException("Jev request timed out.", JevExceptionKind.Network));
        }
        catch (HttpRequestException ex)
        {
            return (null, new JevException($"Jev request failed: {SafeText(ex.Message)}", JevExceptionKind.Network));
        }
        finally
        {
            request?.Dispose();
        }
    }

    private HttpRequestMessage CreateRequest(HttpMethod method, string url, string? body)
    {
        var request = new HttpRequestMessage(method, url);
        if (body != null)
        {
            request.Content = new StringContent(body, Encoding.UTF8, "application/json");
        }

        if (_apiKey.Length > 0)
        {
            request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", _apiKey);
        }
        return request;
    }

    private static int? ReadRetryAfterSeconds(HttpResponseMessage response)
    {
        if (!response.Headers.TryGetValues("retry-after", out var values))
        {
            return null;
        }

        return int.TryParse((values.FirstOrDefault() ?? string.Empty).Trim(), out var seconds) && seconds >= 0
            ? seconds
            : null;
    }

    private static string DescribeModels(string payload)
    {
        try
        {
            using var document = JsonDocument.Parse(payload);
            if (document.RootElement.ValueKind == JsonValueKind.Object
                && document.RootElement.TryGetProperty("data", out var data)
                && data.ValueKind == JsonValueKind.Array)
            {
                return $"OK, {data.GetArrayLength()} models";
            }
        }
        catch (JsonException)
        {
        }

        return "OK";
    }

    /// <summary>
    /// Strips the key out of text bound for a log or an error message.
    /// </summary>
    /// <remarks>
    /// A local decision model has no key, and <see cref="string.Replace(string, string?)"/> throws
    /// <c>ArgumentException</c> for an empty old value -- which surfaced as
    /// "The value cannot be an empty string. (Parameter 'oldValue')" on the first failed decision
    /// against loopback Laya, stopping auto-play three times in a row. Nothing to redact means
    /// nothing to do.
    /// </remarks>
    private string SafeText(string text) =>
        string.IsNullOrEmpty(_apiKey) ? text : text.Replace(_apiKey, "[redacted]", StringComparison.Ordinal);

    private string Snapshot(string body)
    {
        var trimmed = body.Trim();
        return trimmed.Length > 300 ? trimmed[..300] + "..." : trimmed;
    }

    /// <summary>One parsed chat answer plus the token counts the endpoint reported for it.</summary>
    private sealed record Completion(
        string? Choice,
        double? Score,
        double? Noul,
        Dictionary<string, double> Probabilities,
        int PromptTokens,
        int CompletionTokens);
}

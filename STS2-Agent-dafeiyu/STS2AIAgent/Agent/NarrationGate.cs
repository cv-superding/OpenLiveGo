using System.Net.Http;
using System.Text;
using System.Text.Json;

namespace STS2AIAgent.Agent;

/// <summary>Narration pacing modes. The constants are the persisted setting strings.</summary>
internal static class NarrationModes
{
    /// <summary>Speak the whole line, then act. The legacy default.</summary>
    public const string Before = "before";

    /// <summary>Act first, then queue the line behind the accepted move.</summary>
    public const string FluidAfter = "fluidafter";

    /// <summary>Wait only for real audio onset (bounded), then act while the line keeps playing.</summary>
    public const string Overlap = "overlap";
}

/// <summary>
/// Local patch: lets a streaming narrator speak a move before autoplay executes it.
/// </summary>
/// <remarks>
/// Off unless <c>%APPDATA%\STS2AIAgent\narrator.txt</c> holds a loopback URL. When on, every
/// validated act is POSTed there first, and the narrator answers once it has said its line (or
/// at once when the move is not worth a line). The narrator only ever delays a move; it never
/// changes or vetoes it. A missing, slow or broken narrator costs at most <see cref="MaxWait"/>
/// once, then the gate stays open for <see cref="RetryAfter"/> so a closed narrator does not
/// slow every card.
/// </remarks>
internal static class NarrationGate
{
    internal static NarrationDispatcher Dispatcher { get; } = new();

    public static readonly TimeSpan MaxWait = TimeSpan.FromSeconds(20);
    public static readonly TimeSpan RetryAfter = TimeSpan.FromSeconds(30);
    private static readonly TimeSpan ConfigTtl = TimeSpan.FromSeconds(10);

    private static readonly HttpClient Http = new(new SocketsHttpHandler { UseProxy = false })
    {
        Timeout = Timeout.InfiniteTimeSpan
    };

    private static readonly object Gate = new();
    private static Uri? _endpoint;
    private static DateTime _readAt = DateTime.MinValue;
    private static DateTime _openUntil = DateTime.MinValue;

    public static async Task BeforeActAsync(
        string action,
        int? cardIndex,
        int? targetIndex,
        int? optionIndex,
        string? reason,
        CancellationToken cancellationToken)
    {
        var endpoint = Endpoint();
        if (endpoint == null)
        {
            return;
        }

        lock (Gate)
        {
            if (DateTime.UtcNow < _openUntil)
            {
                return;
            }
        }

        var body = JsonSerializer.Serialize(new
        {
            action,
            card_index = cardIndex,
            target_index = targetIndex,
            option_index = optionIndex,
            reason = reason is { Length: > 600 } ? reason[..600] : reason
        });
        using var wait = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        wait.CancelAfter(MaxWait);
        try
        {
            using var content = new StringContent(body, Encoding.UTF8, "application/json");
            using var response = await Http.PostAsync(endpoint, content, wait.Token);
            if (response.IsSuccessStatusCode)
            {
                return;
            }
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
        }
        catch (HttpRequestException)
        {
        }

        lock (Gate)
        {
            _openUntil = DateTime.UtcNow + RetryAfter;
        }
    }

    internal static async Task<NarrationStartResult> StartOverlapAsync(NarrationMessage move, CancellationToken token)
    {
        var endpoint = Endpoint();
        if (endpoint == null) return NarrationStartResult.For(move, "skipped");
        lock (Gate)
            if (DateTime.UtcNow < _openUntil) return NarrationStartResult.For(move, "skipped");
        try
        {
            using var request = new HttpRequestMessage(HttpMethod.Post, endpoint)
            {
                Content = new StringContent(SerializeOverlap(move), Encoding.UTF8, "application/json")
            };
            using var response = await Http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, token).ConfigureAwait(false);
            if (response.IsSuccessStatusCode)
            {
                using var json = JsonDocument.Parse(await response.Content.ReadAsStringAsync(token).ConfigureAwait(false));
                return ParseStartResult(move, json.RootElement);
            }
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { throw; }
        catch (HttpRequestException) { }
        catch (JsonException) { }
        lock (Gate) _openUntil = DateTime.UtcNow + RetryAfter;
        return NarrationStartResult.For(move, "skipped");
    }

    // Only the captured public projection crosses HTTP. Never serialize settings or a model envelope.
    internal static string SerializeOverlap(NarrationMessage move) => JsonSerializer.Serialize(new
    {
        protocol_version = 1, mode = "overlap", action_id = move.ActionId, run_id = move.RunId,
        state_fingerprint = move.StateFingerprint, action = move.Action,
        card_index = move.CardIndex, target_index = move.TargetIndex, option_index = move.OptionIndex,
        card_id = move.CardId, card_name = move.CardName, target_id = move.TargetId, target_name = move.TargetName,
        screen = move.Screen, turn = move.Turn, reason = move.Reason,
        start_budget_ms = move.StartBudgetMs, expires_at_utc_ms = move.ExpiresAtUtcMs
    });

    internal static NarrationStartResult ParseStartResult(NarrationMessage move, JsonElement root)
    {
        if (root.ValueKind != JsonValueKind.Object
            || !root.TryGetProperty("action_id", out var id) || id.ValueKind != JsonValueKind.String
            || !string.Equals(id.GetString(), move.ActionId, StringComparison.Ordinal)
            || !root.TryGetProperty("status", out var status) || status.ValueKind != JsonValueKind.String)
            return NarrationStartResult.For(move, "skipped");
        var value = status.GetString();
        if (value is not ("started" or "skipped" or "expired" or "cancelled"))
            return NarrationStartResult.For(move, "skipped");
        // A queue/scheduler acceptance is not audio. Missing/late/impossible actual timestamps
        // fail open without recording a fabricated audio-start event.
        if (value != "started") return NarrationStartResult.For(move, value);
        if (!root.TryGetProperty("audio_start_utc_ms", out var audio) || !audio.TryGetInt64(out var at)
            || at <= 0 || at > DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()
            || at > move.ExpiresAtUtcMs || at < move.ExpiresAtUtcMs - move.StartBudgetMs)
            return NarrationStartResult.For(move, "skipped");
        return new NarrationStartResult("started", move.ActionId, at, at - (move.ExpiresAtUtcMs - move.StartBudgetMs));
    }

    internal static async Task CancelOverlapAsync(NarrationMessage move, CancellationToken token)
    {
        var endpoint = Endpoint();
        if (endpoint == null) return;
        using var content = new StringContent(JsonSerializer.Serialize(new
        {
            protocol_version = 1, mode = "cancel", action_id = move.ActionId, run_id = move.RunId
        }), Encoding.UTF8, "application/json");
        using var response = await Http.PostAsync(endpoint, content, token).ConfigureAwait(false);
    }

    /// <summary>
    /// How long one guidance read may block a decision.
    /// </summary>
    /// <remarks>
    /// Viewer suggestions are optional advice, never a required input, so a narrator that is slow or
    /// absent must not pace gameplay. Measured on the live 2026-12-03 run: every action spent a full
    /// 1,500 ms in the <c>guidance</c> stage, and the two Jev decisions on that run took 455 ms and
    /// 210 ms to decide -- the wait for an answer that was not coming cost more than the decision it
    /// fed. The breaker below already stops retrying for <see cref="RetryAfter"/>; this bound keeps the
    /// first attempt after a breaker reset equally cheap.
    /// </remarks>
    private static readonly TimeSpan GuidanceWait = TimeSpan.FromMilliseconds(400);

    /// <summary>
    /// Local patch: the narrator's board of recent viewer suggestions (<c>GET /api/guidance</c> next to
    /// the narrate URL). Read-only advice for the model; null when the narrator is off or silent.
    /// </summary>
    public static async Task<ViewerGuidance?> ReadGuidanceAsync(CancellationToken cancellationToken)
    {
        var endpoint = Endpoint();
        if (endpoint == null)
        {
            return null;
        }

        lock (Gate)
        {
            if (DateTime.UtcNow < _openUntil)
            {
                return null;
            }
        }

        using var wait = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        wait.CancelAfter(GuidanceWait);
        try
        {
            using var response = await Http.GetAsync(new Uri(endpoint, "/api/guidance"), wait.Token);
            if (response.IsSuccessStatusCode)
            {
                using var json = JsonDocument.Parse(await response.Content.ReadAsStringAsync(wait.Token));
                return ViewerGuidance.Parse(json.RootElement);
            }
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
        }
        catch (HttpRequestException)
        {
        }
        catch (JsonException)
        {
        }

        lock (Gate)
        {
            _openUntil = DateTime.UtcNow + RetryAfter;
        }

        return null;
    }

    private static Uri? Endpoint()
    {
        lock (Gate)
        {
            if (DateTime.UtcNow - _readAt < ConfigTtl)
            {
                return _endpoint;
            }

            _readAt = DateTime.UtcNow;
            _endpoint = null;
            try
            {
                var root = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
                var path = Path.Combine(root, "STS2AIAgent", "narrator.txt");
                if (!string.IsNullOrWhiteSpace(root) && File.Exists(path)
                    && Uri.TryCreate(File.ReadAllText(path).Trim(), UriKind.Absolute, out var uri)
                    && uri.Scheme == Uri.UriSchemeHttp && uri.IsLoopback)
                {
                    _endpoint = uri;
                }
            }
            catch (IOException)
            {
            }
            catch (UnauthorizedAccessException)
            {
            }

            return _endpoint;
        }
    }
}

// The dispatcher accepts only the public act reason, never a completion or a request envelope.
// Keeping this projection separate prevents a background callback from capturing model reasoning,
// credentials, guidance state or an action delegate that could replay a move.
internal sealed record NarrationMessage(string Action, int? CardIndex, int? TargetIndex, int? OptionIndex, string? Reason)
{
    // Init-only projection fields keep the dispatcher opaque: it can cancel or replace a line, but
    // it has no executable action delegate and therefore cannot replay a committed game action.
    public string Mode { get; init; } = "before";
    public string ActionId { get; init; } = Guid.NewGuid().ToString("N");
    public string? RunId { get; init; }
    public string? StateFingerprint { get; init; }
    public string? CardId { get; init; }
    public string? CardName { get; init; }
    public string? TargetId { get; init; }
    public string? TargetName { get; init; }
    public string? Screen { get; init; }
    public int? Turn { get; init; }
    public int StartBudgetMs { get; init; }
    public long ExpiresAtUtcMs { get; init; }
}

internal sealed record NarrationStartResult(string Status, string ActionId, long? AudioStartUtcMs, double? StartDelayMs)
{
    internal static NarrationStartResult For(NarrationMessage move, string status) =>
        new(status, move.ActionId, null, null);
}

/// <summary>
/// A single-consumer, capacity-one narrator. Enqueue never waits for HTTP and replaces an item that
/// has not started. The caller token is retained only as cancellation state; it is never sent onward.
/// </summary>
internal sealed class NarrationDispatcher : IAsyncDisposable
{
    private readonly Func<NarrationMessage, CancellationToken, Task> _send;
    private readonly Func<NarrationMessage, CancellationToken, Task<NarrationStartResult>> _startOverlap;
    private readonly Func<NarrationMessage, CancellationToken, Task> _cancelOverlap;
    private readonly TimeSpan _timeToLive;
    private readonly object _gate = new();
    private Pending? _pending;
    private CancellationTokenSource? _active;
    private Task _worker = Task.CompletedTask;
    private TaskCompletionSource? _idle;
    private bool _running;
    private bool _disposed;
    private bool _hasScope;
    private string? _runId;
    private string? _mode;
    private Pending? _activePending;
    private NarrationMessage? _cancelPending;
    private bool _cancelRunning;
    private Task _cancelWorker = Task.CompletedTask;
    private long _generation;
    private long _failureCount;
    // Overlap/fluid only: one line per captured snapshot. A second act off the same unchanged frame
    // is an ordinary follow-up card, not a new beat worth a line, so it never reaches the transport.
    // Bounded: the fingerprint is content-derived, so the oldest keys are the least useful.
    private const int MaxAnnouncedFingerprints = 64;
    private readonly HashSet<string> _announced = new(StringComparer.Ordinal);
    private readonly Queue<string> _announcedOrder = new();
    private string? _announcedRunId;

    private sealed record Pending(NarrationMessage Message, CancellationToken CallerToken, long QueuedAt, long Generation,
        TaskCompletionSource<NarrationStartResult>? Started = null);

    public NarrationDispatcher(Func<NarrationMessage, CancellationToken, Task>? send = null, TimeSpan? timeToLive = null,
        Func<NarrationMessage, CancellationToken, Task<NarrationStartResult>>? startOverlap = null,
        Func<NarrationMessage, CancellationToken, Task>? cancelOverlap = null)
    {
        _send = send ?? ((move, token) => NarrationGate.BeforeActAsync(move.Action, move.CardIndex,
            move.TargetIndex, move.OptionIndex, move.Reason, token));
        // Existing injected senders model an ACK barrier, but carry no audio event metadata.
        // Never invent an audio-start timestamp from their scheduling or Task completion.
        _startOverlap = startOverlap ?? (send == null ? NarrationGate.StartOverlapAsync : async (move, token) =>
        {
            await send(move, token).ConfigureAwait(false);
            return NarrationStartResult.For(move, "skipped");
        });
        _cancelOverlap = cancelOverlap ?? (send == null && startOverlap == null
            ? NarrationGate.CancelOverlapAsync : (_, _) => Task.CompletedTask);
        _timeToLive = timeToLive is { } ttl && ttl > TimeSpan.Zero ? ttl : TimeSpan.FromSeconds(15);
    }

    /// <summary>Draining task and counter observe completion without retaining payloads.</summary>
    public Task Completion { get { lock (_gate) return _idle?.Task ?? Task.CompletedTask; } }
    public long FailureCount => Interlocked.Read(ref _failureCount);

    /// <summary>
    /// Whether a narration is currently being sent or speaking. A caller pacing the turn uses this to
    /// avoid adding its own delay on top of speech that is already pacing it.
    /// </summary>
    public bool IsSpeaking { get { lock (_gate) return _active != null || _activePending != null; } }

    public Task BeforeActAsync(NarrationMessage move, CancellationToken token) => _send(move, token);

    /// <summary>Only the decision thread changes scope; HTTP completion never changes viewer guidance.</summary>
    public void ObserveScope(string? runId, bool fluid) => ObserveScope(runId, fluid ? "fluidafter" : "before");

    public void ObserveScope(string? runId, string mode)
    {
        bool changed;
        lock (_gate)
        {
            changed = mode == "before" || (_hasScope && (!string.Equals(_runId, runId, StringComparison.Ordinal)
                || !string.Equals(_mode, mode, StringComparison.Ordinal)));
            // A different run may legitimately announce the same opening beat again. A mere mode
            // flip inside one run must not: the same captured frame is still the same beat.
            if (!string.Equals(_announcedRunId, runId, StringComparison.Ordinal))
            {
                _announced.Clear();
                _announcedOrder.Clear();
                _announcedRunId = runId;
            }
            _hasScope = true;
            _runId = runId;
            _mode = mode;
        }
        if (changed) Invalidate();
    }

    public void Invalidate()
    {
        CancellationTokenSource? active;
        Pending? pending;
        Pending? activePending;
        lock (_gate)
        {
            _generation++;
            pending = _pending;
            _pending = null;
            active = _active;
            activePending = _activePending;
        }
        pending?.Started?.TrySetResult(NarrationStartResult.For(pending.Message, "cancelled"));
        activePending?.Started?.TrySetResult(NarrationStartResult.For(activePending.Message, "cancelled"));
        // Cancellation may run transport callbacks. Never hold the queue lock while invoking them.
        try { active?.Cancel(); }
        catch (ObjectDisposedException) { }
        catch (Exception) { Interlocked.Increment(ref _failureCount); }
    }

    /// <summary>
    /// One line per captured snapshot, for the overlap mode only. The fingerprint is the state this
    /// move was validated against, so a second act off the same unchanged frame is an ordinary
    /// follow-up card, not a new beat: it is dropped here, before any transport work. Returns true
    /// when this exact snapshot has already been announced.
    /// </summary>
    /// <remarks>
    /// Called with the queue lock held. Legacy <c>before</c> and injected fluid senders carry no
    /// fingerprint (or a null one) and keep their existing semantics untouched.
    /// </remarks>
    private bool AlreadyAnnounced(NarrationMessage move)
    {
        if (!string.Equals(move.Mode, NarrationModes.Overlap, StringComparison.Ordinal)
            || string.IsNullOrEmpty(move.StateFingerprint))
            return false;
        if (!_announced.Add(move.StateFingerprint)) return true;
        _announcedOrder.Enqueue(move.StateFingerprint);
        while (_announcedOrder.Count > MaxAnnouncedFingerprints)
            _announced.Remove(_announcedOrder.Dequeue());
        return false;
    }

    /// <summary>A bounded ACK barrier using the same single-active/latest-pending consumer as fluid narration.</summary>
    public async Task<NarrationStartResult> StartOverlapAsync(NarrationMessage move, CancellationToken token = default)
    {
        token.ThrowIfCancellationRequested();
        move = Sanitize(move);
        var remaining = move.ExpiresAtUtcMs - DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();
        if (remaining <= 0) return NarrationStartResult.For(move, "expired");
        var reply = new TaskCompletionSource<NarrationStartResult>(TaskCreationOptions.RunContinuationsAsynchronously);
        lock (_gate)
        {
            if (_disposed) return NarrationStartResult.For(move, "cancelled");
            if (AlreadyAnnounced(move)) return NarrationStartResult.For(move, "skipped");
            _pending?.Started?.TrySetResult(NarrationStartResult.For(_pending.Message, "skipped"));
            _pending = new Pending(move, token, System.Diagnostics.Stopwatch.GetTimestamp(), _generation, reply);
            StartWorker();
        }
        try
        {
            return await reply.Task.WaitAsync(TimeSpan.FromMilliseconds(Math.Min(remaining, move.StartBudgetMs)), token).ConfigureAwait(false);
        }
        catch (TimeoutException)
        {
            CancelItem(move, "expired");
            return NarrationStartResult.For(move, "expired");
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested)
        {
            CancelItem(move, "cancelled");
            throw;
        }
    }

    /// <summary>
    /// Drops this line if it has not started speaking yet. Used when the start budget ran out and the
    /// game action is about to proceed: a late start must not speak over a move that already happened.
    /// </summary>
    public void CancelOverlap(NarrationMessage move) => CancelItem(move, "cancelled");

    private void CancelItem(NarrationMessage move, string status)
    {        CancellationTokenSource? active = null;
        lock (_gate)
        {
            if (_pending?.Message.ActionId == move.ActionId)
            {
                _pending.Started?.TrySetResult(NarrationStartResult.For(move, status));
                _pending = null;
            }
            if (_activePending?.Message.ActionId == move.ActionId)
            {
                _activePending.Started?.TrySetResult(NarrationStartResult.For(move, status));
                active = _active;
            }
        }
        try { active?.Cancel(); }
        catch (ObjectDisposedException) { }
        catch (Exception) { Interlocked.Increment(ref _failureCount); }
    }

    private static NarrationMessage Sanitize(NarrationMessage move)
    {
        static string? Clip(string? value, int length)
        {
            if (value == null) return null;
            var clean = DiagnosticExport.Redact(value);
            return clean.Length > length ? clean[..length] : clean;
        }
        return move with { Reason = Clip(move.Reason, 600), CardName = Clip(move.CardName, 240), TargetName = Clip(move.TargetName, 240) };
    }

    // Called with the queue lock held. The worker starts off the decision thread, including all
    // synchronous portions of injected HTTP implementations, so the caller's deadline stays strict.
    private void StartWorker()
    {
        if (_running) return;
        _running = true;
        _idle = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        _worker = Task.Run(ConsumeAsync);
    }

    public void Enqueue(NarrationMessage move, CancellationToken token = default)
    {
        if (token.IsCancellationRequested) return;
        // Redact before retaining even the single pending payload. No exception text or response body
        // is logged, and the dispatcher has no bridge/action delegate with which to retry a move.
        move = Sanitize(move);
        lock (_gate)
        {
            if (_disposed) return;
            _pending?.Started?.TrySetResult(NarrationStartResult.For(_pending.Message, "skipped"));
            _pending = new Pending(move, token, System.Diagnostics.Stopwatch.GetTimestamp(), _generation);
            StartWorker();
        }
    }

    private async Task ConsumeAsync()
    {
        while (true)
        {
            Pending pending;
            CancellationTokenSource item;
            lock (_gate)
            {
                if (_pending == null)
                {
                    _running = false;
                    _idle!.TrySetResult();
                    return;
                }
                pending = _pending;
                _pending = null;
                if (_disposed || pending.Generation != _generation || pending.CallerToken.IsCancellationRequested
                    || System.Diagnostics.Stopwatch.GetElapsedTime(pending.QueuedAt) >= _timeToLive
                    || pending.Started != null && pending.Message.ExpiresAtUtcMs <= DateTimeOffset.UtcNow.ToUnixTimeMilliseconds())
                {
                    pending.Started?.TrySetResult(NarrationStartResult.For(pending.Message,
                        pending.CallerToken.IsCancellationRequested || pending.Generation != _generation ? "cancelled" : "expired"));
                    continue;
                }
                item = CancellationTokenSource.CreateLinkedTokenSource(pending.CallerToken);
                _active = item;
                _activePending = pending;
            }
            using (item)
            {
                // A transport ignoring cancellation keeps this single worker occupied, but never
                // holds the action caller past its independent budget or starts a second send.
                var overlap = pending.Started != null;
                var remaining = overlap ? pending.Message.ExpiresAtUtcMs - DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() : 0;
                item.CancelAfter(overlap ? TimeSpan.FromMilliseconds(Math.Max(1, remaining)) : NarrationGate.MaxWait);
                using var registration = item.Token.Register(() =>
                {
                    if (!overlap) return;
                    pending.Started!.TrySetResult(NarrationStartResult.For(pending.Message,
                        pending.CallerToken.IsCancellationRequested ? "cancelled" : "expired"));
                    QueueCancellation(pending.Message);
                });
                try
                {
                    item.Token.ThrowIfCancellationRequested();
                    if (overlap)
                    {
                        var result = await _startOverlap(pending.Message, item.Token).ConfigureAwait(false);
                        bool current;
                        lock (_gate) current = pending.Generation == _generation && !item.IsCancellationRequested;
                        if (current && result.ActionId == pending.Message.ActionId)
                            pending.Started!.TrySetResult(result);
                        else
                            pending.Started!.TrySetResult(NarrationStartResult.For(pending.Message, "cancelled"));
                        if (result.Status == "skipped") QueueCancellation(pending.Message);
                    }
                    else await _send(pending.Message, item.Token).ConfigureAwait(false);
                }
                catch (OperationCanceledException) when (item.IsCancellationRequested) { }
                catch (Exception)
                {
                    Interlocked.Increment(ref _failureCount);
                    pending.Started?.TrySetResult(NarrationStartResult.For(pending.Message, "skipped"));
                    if (overlap) QueueCancellation(pending.Message);
                }
                finally
                {
                    lock (_gate) { _active = null; _activePending = null; }
                }
            }
        }
    }

    private void QueueCancellation(NarrationMessage move)
    {
        lock (_gate)
        {
            _cancelPending = move;
            if (_cancelRunning) return;
            _cancelRunning = true;
            _cancelWorker = Task.Run(async () =>
            {
                while (true)
                {
                    NarrationMessage next;
                    lock (_gate)
                    {
                        if (_cancelPending == null) { _cancelRunning = false; return; }
                        next = _cancelPending;
                        _cancelPending = null;
                    }
                    using var timeout = new CancellationTokenSource(TimeSpan.FromMilliseconds(300));
                    try { await _cancelOverlap(next, timeout.Token).ConfigureAwait(false); }
                    catch (OperationCanceledException) when (timeout.IsCancellationRequested) { }
                    catch (Exception) { Interlocked.Increment(ref _failureCount); }
                }
            });
        }
    }

    public async ValueTask DisposeAsync()
    {
        Task worker;
        lock (_gate) { _disposed = true; worker = _worker; }
        Invalidate();
        await worker.ConfigureAwait(false);
        Task cancelWorker;
        lock (_gate) cancelWorker = _cancelWorker;
        await cancelWorker.ConfigureAwait(false);
    }
}

/// <summary>Local patch: recent viewer suggestions, newest last. Advice only, never an action.</summary>
internal sealed record ViewerGuidance(long Version, IReadOnlyList<(string Name, string Text, int Age)> Items)
{
    private const int MaxItems = 5;

    public static ViewerGuidance? Parse(JsonElement root)
    {
        if (root.ValueKind != JsonValueKind.Object || !root.TryGetProperty("version", out var v) || !v.TryGetInt64(out var version))
        {
            return null;
        }

        var items = new List<(string, string, int)>();
        if (root.TryGetProperty("items", out var list) && list.ValueKind == JsonValueKind.Array)
        {
            foreach (var item in list.EnumerateArray().Take(MaxItems))
            {
                if (item.ValueKind == JsonValueKind.Object
                    && item.TryGetProperty("name", out var n) && n.ValueKind == JsonValueKind.String
                    && item.TryGetProperty("text", out var t) && t.ValueKind == JsonValueKind.String)
                {
                    var age = item.TryGetProperty("age", out var a) && a.ValueKind == JsonValueKind.Number && a.TryGetInt32(out var seconds) ? seconds : 0;
                    items.Add((Clip(n.GetString(), 24), Clip(t.GetString(), 80), age));
                }
            }
        }

        return new ViewerGuidance(version, items);
    }

    /// <summary>The suggestions as prompt lines, oldest first; only the last <paramref name="newest"/> when given.</summary>
    public string Lines(int newest = MaxItems) => string.Join("\n", Items
        .Skip(Math.Max(0, Items.Count - newest))
        .Select(item => $"- {item.Name} ({item.Age}s ago): {item.Text}"));

    private static string Clip(string? text, int max)
    {
        var flat = string.Join(' ', (text ?? string.Empty).Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries));
        return flat.Length > max ? flat[..max] : flat;
    }
}

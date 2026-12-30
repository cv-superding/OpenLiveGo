package desktop

import (
	"bytes"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/netip"
	"net/url"
	"os"
	"regexp"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/cv-superding/OpenLiveGo/internal/plugins"
)

const (
	gameRecordDir = "dafeiyu-vtuber/runtime"
	gameRecord    = gameRecordDir + "/go-games.json"
	maxGameBytes  = 128 << 10
)

// Go's reader takes a complete JSON endpoint. It neither appends the Funbit
// path nor speaks Minecraft's native protocol on the old default game port.
func extensionGamePlugin(row map[string]any) map[string]any {
	if row["builtin"] != true {
		dynamic, _ := row["game"].(map[string]any)
		kind, _ := dynamic["kind"].(string)
		name, _ := dynamic["name"].(string)
		if name == "" {
			name = fmt.Sprint(row["name"])
		}
		description, _ := dynamic["description"].(string)
		if description == "" {
			description = "WASM 游戏插件只读本机 JSON 或 demo，不启动游戏或服务。"
		}
		capabilities, _ := dynamic["capabilities"].([]any)
		if capabilities == nil {
			capabilities = []any{}
		}
		return map[string]any{
			"kind": kind, "name": name, "pluginId": row["id"], "version": row["version"],
			"enabled": row["enabled"], "compatible": row["error"] == nil, "capabilities": capabilities,
			"description": description, "defaultBaseUrl": "demo", "dynamic": true,
		}
	}
	kind := strings.TrimPrefix(row["id"].(string), "game-")
	address := "http://127.0.0.1:25555/api/ets2/telemetry"
	description := "只读本机 HTTP JSON 遥测完整地址，或填写 demo 使用离线样例。"
	if kind == "minecraft" {
		address = "demo"
		description = "使用 demo 或提供玩家人数的本机 HTTP JSON 完整地址，不直连 Minecraft 游戏端口。"
	}
	return map[string]any{
		"kind": kind, "name": row["name"], "pluginId": row["id"], "version": row["version"],
		"enabled": row["enabled"], "compatible": row["error"] == nil, "capabilities": []string{},
		"description": description, "defaultBaseUrl": address,
	}
}

type launcherGame struct {
	ID      string `json:"id"`
	Name    string `json:"name"`
	Kind    string `json:"kind"`
	BaseURL string `json:"baseUrl"`
	Enabled bool   `json:"enabled"`
	Note    string `json:"note"`
}

type launcherGames struct {
	Active string         `json:"active"`
	Games  []launcherGame `json:"games"`
}

func (g launcherGames) current() (launcherGame, bool) {
	for _, item := range g.Games {
		if item.ID == g.Active {
			return item, true
		}
	}
	return launcherGame{}, false
}

// No DNS, connection test or HTTP request. ParseAddrPort requires a numeric IP
// and an explicit, in-range port. Reject even empty query/fragment markers.
func validGameAddress(address string) bool {
	if address == "demo" {
		return true
	}
	if len(address) > 2048 || strings.ContainsAny(address, "?#\\ ") {
		return false
	}
	u, err := url.Parse(address)
	if err != nil || u.Scheme != "http" || u.User != nil {
		return false
	}
	ap, err := netip.ParseAddrPort(u.Host)
	return err == nil && ap.Port() != 0 && ap.Addr().Zone() == "" && ap.Addr().IsLoopback()
}

var launcherGameID = regexp.MustCompile(`^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$`)

var dynamicGameKind = regexp.MustCompile(`^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$`)

func validGameKind(kind string) bool {
	return kind == "ats" || kind == "ets2" || kind == "minecraft" || len(kind) <= 80 && dynamicGameKind.MatchString(kind)
}

func runtimeRole(row map[string]any) string {
	switch runtime := row["goRuntime"].(type) {
	case plugins.RuntimeSpec:
		return runtime.Role
	case map[string]any:
		role, _ := runtime["role"].(string)
		return role
	}
	return ""
}

func installedGameKinds(manager *plugins.Manager) map[string]bool {
	out := map[string]bool{"ats": true, "ets2": true, "minecraft": true}
	if manager == nil {
		return out
	}
	for _, row := range manager.List() {
		if row["installed"] != true || row["error"] != nil {
			continue
		}
		if row["type"] == "game" {
			if kind := strings.TrimPrefix(row["id"].(string), "game-"); validGameKind(kind) {
				out[kind] = true
			}
		}
		if runtimeRole(row) == "game" {
			if game, ok := row["game"].(map[string]any); ok {
				if kind, ok := game["kind"].(string); ok && validGameKind(kind) {
					out[kind] = true
				}
			}
		}
	}
	return out
}

// Read one object from the already syntax-checked document. A normal Unmarshal
// silently overwrites duplicate keys, which could change the active game or
// turn a disabled source back on. Ignore cached UI metadata, not type errors.
func decodeGameFields(data []byte, fields map[string]any) bool {
	dec := json.NewDecoder(bytes.NewReader(data))
	if token, _ := dec.Token(); token != json.Delim('{') {
		return false
	}
	seen := map[string]bool{}
	for dec.More() {
		token, _ := dec.Token()
		key := token.(string) // json.Valid checked the object grammar.
		var raw json.RawMessage
		if seen[key] || dec.Decode(&raw) != nil {
			return false
		}
		seen[key] = true
		if dst, ok := fields[key]; ok && (string(raw) == "null" || json.Unmarshal(raw, dst) != nil) {
			return false
		}
	}
	return true
}

// The UI submits the whole cached response, including non-authoritative
// gameKinds. Only active and the six editable fields may enter the Go record.
func decodeLauncherGames(data []byte, allowed map[string]bool) (launcherGames, error) {
	var active *string
	var games []json.RawMessage
	var out launcherGames
	if len(data) > maxGameBytes || !utf8.Valid(data) || !json.Valid(data) ||
		!decodeGameFields(data, map[string]any{"active": &active, "games": &games}) || active == nil || games == nil {
		return out, errors.New("游戏配置格式无效或过大")
	}
	out.Active = *active
	out.Games = make([]launcherGame, 0, len(games))
	seen := make(map[string]bool)
	for i, row := range games {
		item := launcherGame{Enabled: true}
		if !decodeGameFields(row, map[string]any{
			"id": &item.ID, "kind": &item.Kind, "name": &item.Name,
			"baseUrl": &item.BaseURL, "enabled": &item.Enabled, "note": &item.Note,
		}) {
			return out, errors.New("游戏条目格式无效或字段重复")
		}
		if !launcherGameID.MatchString(item.ID) || seen[item.ID] {
			return out, errors.New("游戏 ID 无效或重复")
		}
		seen[item.ID] = true
		if !validGameKind(item.Kind) || allowed != nil && !allowed[item.Kind] {
			return out, errors.New("游戏适配器类型无效或未安装")
		}
		item.BaseURL = strings.TrimSpace(item.BaseURL)
		if !validGameAddress(item.BaseURL) {
			return out, errors.New("数据地址仅支持 demo 或带端口的回环 IP HTTP JSON 完整地址，不允许凭据、查询参数或片段")
		}
		item.Name = strings.TrimSpace(item.Name)
		if item.Name == "" {
			item.Name = "游戏 " + strconv.Itoa(i+1)
		}
		note := []rune(strings.TrimSpace(item.Note))
		item.Note = string(note[:min(120, len(note))])
		out.Games = append(out.Games, item)
	}
	if !seen[out.Active] && (len(out.Games) != 0 || out.Active != "") {
		return out, errors.New("当前游戏不存在，请重新选择")
	}
	return out, nil
}

func readLauncherGames(r *os.Root) (launcherGames, []byte, error) {
	var raw []byte
	err := extensionDir(r, gameRecordDir, false)
	if err == nil {
		raw, err = extensionFile(r, gameRecord, maxGameBytes)
	}
	if errors.Is(err, os.ErrNotExist) {
		return launcherGames{Games: []launcherGame{}}, nil, nil
	}
	if err != nil {
		return launcherGames{}, nil, err
	}
	config, err := decodeLauncherGames(raw, nil)
	return config, raw, err
}

func writeLauncherGames(r *os.Root, config launcherGames, previous []byte) error {
	data, err := json.Marshal(config)
	if err != nil || len(data) > maxGameBytes {
		return errors.New("游戏配置过大")
	}
	if err := extensionDir(r, gameRecordDir, true); err != nil {
		return err
	}
	tmp := gameRecord + "." + rand.Text() + ".tmp"
	f, err := r.OpenFile(tmp, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return err
	}
	defer r.Remove(tmp)
	if _, err = f.Write(data); err == nil {
		err = f.Sync()
	}
	if closeErr := f.Close(); err == nil {
		err = closeErr
	}
	if err != nil {
		return err
	}
	if _, current, err := readLauncherGames(r); err != nil || !bytes.Equal(current, previous) {
		return errors.New("游戏配置已更改，请重新读取")
	}
	return r.Rename(tmp, gameRecord)
}

func extensionGames(root string, manager *plugins.Manager, running bool, method string, args []json.RawMessage) map[string]any {
	r, err := os.OpenRoot(root)
	if err != nil {
		return extensionError("无法打开游戏配置目录")
	}
	defer r.Close()
	config, previous, err := readLauncherGames(r)
	if err != nil {
		return extensionError("runtime/go-games.json 损坏或不可读，未覆盖原文件")
	}
	result := map[string]any{"ok": true}
	if method == "save_games" {
		config, err = decodeLauncherGames(args[0], installedGameKinds(manager))
		if err != nil {
			return extensionError(err.Error())
		}
		if err := writeLauncherGames(r, config, previous); err != nil {
			return extensionError("游戏配置保存失败，请检查 runtime/go-games.json 后重新读取")
		}
		result["message"], result["restartRequired"] = "游戏配置已保存，重启主播程序后生效", running
	}
	kinds := map[string]string{}
	pluginsByKind := map[string]map[string]any{}
	for _, row := range manager.List() {
		if row["installed"] != true || row["error"] != nil {
			continue
		}
		isGame := row["type"] == "game" || runtimeRole(row) == "game"
		if !isGame {
			continue
		}
		plugin := extensionGamePlugin(row)
		kind, _ := plugin["kind"].(string)
		name, _ := plugin["name"].(string)
		if kind == "" {
			continue
		}
		kinds[kind], pluginsByKind[kind] = name, plugin
	}
	result["active"], result["games"] = config.Active, config.Games
	result["kinds"], result["gameKinds"] = kinds, pluginsByKind
	if method == "get_game_environment" {
		// Saved plugin enablement is not a runtime observation. Only Launcher.Call
		// can attach the running host's read-only diagnostic snapshot.
		result["hostRunning"], result["runtimeKnown"], result["diagnostics"] = running, false, nil
		result["diagnosticsAvailable"], result["diagnosticsSource"] = false, "unavailable"
		result["game"], result["plugin"] = map[string]any{}, map[string]any{}
		if current, ok := config.current(); ok {
			result["game"] = current
			if plugin := pluginsByKind[current.Kind]; plugin != nil {
				result["plugin"] = plugin
			}
		}
	}
	return result
}

// gameConfirmation accepts only the manual operation's optional cost flag. No
// caller-controlled text, context, endpoint, or model options reach the host.
func gameConfirmation(raw json.RawMessage) (map[string]any, bool) {
	if len(raw) > 256 || !utf8.Valid(raw) || bytes.IndexByte(raw, 0) >= 0 {
		return nil, false
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	if token, err := decoder.Token(); err != nil || token != json.Delim('{') {
		return nil, false
	}
	payload := map[string]any{}
	if decoder.More() {
		key, err := decoder.Token()
		if err != nil || key != "confirm_online" {
			return nil, false
		}
		var flag *bool
		if decoder.Decode(&flag) != nil || flag == nil {
			return nil, false
		}
		payload["confirm_online"] = *flag
	}
	if token, err := decoder.Token(); err != nil || token != json.Delim('}') {
		return nil, false
	}
	if _, err := decoder.Token(); err != io.EOF {
		return nil, false
	}
	return payload, true
}

func gameNarrationFailure(reason, message string) map[string]any {
	return map[string]any{"ok": false, "accepted": false, "reason": reason, "message": message}
}

func gameReasonAllowed(reason string, narration bool) bool {
	switch reason {
	case "", "session_inactive", "provider_unavailable", "runtime_loading", "runtime_failed", "runtime_unavailable",
		"permission_denied", "context_unavailable", "context_stale", "demo_mismatch", "player_unavailable",
		"game_rate_disabled", "offline_mode", "model_unavailable", "voice_unavailable", "offer_throttled",
		"duplicate_offer", "offer_budget_exceeded", "game_rate_limited", "budget_exhausted", "queue_full":
		return true
	case "queued", "generating", "synthesizing", "waiting_player", "playing", "played", "generation_failed",
		"tts_failed", "playback_failed", "playback_timeout", "job_expired", "job_canceled", "queue_replaced", "playback_skipped":
		return narration
	}
	return false
}

func publicGameNarration(result map[string]any) map[string]any {
	reason, validReason := result["reason"].(string)
	ok, validOK := result["ok"].(bool)
	accepted, validAccepted := result["accepted"].(bool)
	if !validReason || !validOK || !validAccepted ||
		!(gameReasonAllowed(reason, false) || reason == "queued" || reason == "invalid_request" ||
			reason == "invalid_origin" || reason == "online_confirmation_required") ||
		reason == "" || (ok != accepted) || (ok && reason != "queued") || (!ok && reason == "queued") {
		return gameNarrationFailure("unavailable", "游戏播报响应不可用")
	}
	// The reason code is the public error contract. Do not forward arbitrary
	// provider errors or extra JSON fields that might contain private context.
	return map[string]any{"ok": ok, "accepted": accepted, "reason": reason}
}

// publicGameDiagnostics projects only the agreed, non-private host snapshot.
// Missing, mistyped, or unknown readiness information stays unavailable; saved
// game/plugin settings cannot fill it in.
func publicGameDiagnostics(value any) map[string]any {
	raw, ok := value.(map[string]any)
	if !ok || raw["supported"] != true {
		return nil
	}
	out := map[string]any{}
	for _, key := range []string{"supported", "session_active", "online", "voice_online", "demo", "context_available", "can_narrate"} {
		flag, ok := raw[key].(bool)
		if !ok {
			return nil
		}
		out[key] = flag
	}
	for _, key := range []string{"provider_id", "provider_name", "runtime_status", "source_status", "character", "location", "block_reason"} {
		text, ok := raw[key].(string)
		if !ok || !utf8.ValidString(text) || utf8.RuneCountInString(text) > 256 || strings.ContainsRune(text, 0) {
			return nil
		}
		out[key] = text
	}
	switch out["source_status"] {
	case "inactive", "waiting", "fresh", "stale", "disconnected":
	default:
		return nil
	}
	if !gameReasonAllowed(out["block_reason"].(string), false) {
		return nil
	}
	for _, key := range []string{"observed_at_ms", "expires_at_ms"} {
		number, ok := raw[key].(float64)
		if !ok || number < 0 || number > 1<<53-1 || number != float64(int64(number)) {
			return nil
		}
		out[key] = number
	}
	narration, ok := raw["narration"].(map[string]any)
	if !ok {
		return nil
	}
	stage, ok := narration["stage"].(string)
	if !ok {
		return nil
	}
	switch stage {
	case "idle", "queued", "generating", "synthesizing", "waiting_player", "playing", "played", "blocked", "failed", "canceled":
	default:
		return nil
	}
	reason, ok := narration["reason"].(string)
	if !ok || !(gameReasonAllowed(reason, true) || reason == "online_confirmation_required") {
		return nil
	}
	at, ok := narration["at_ms"].(float64)
	if !ok || at < 0 || at > 1<<53-1 || at != float64(int64(at)) {
		return nil
	}
	publicNarration := map[string]any{"stage": stage, "reason": reason, "at_ms": at}
	if text, ok := narration["text"].(string); ok && utf8.ValidString(text) && !strings.ContainsRune(text, 0) {
		runes := []rune(text)
		if len(runes) > 160 {
			runes = runes[:160]
		}
		publicNarration["text"] = string(runes)
	}
	out["narration"] = publicNarration
	return out
}

// selectedGame runs at host startup. Never fall through to another saved game
// or an implicit demo if the chosen source or plugin becomes unavailable.
func selectedGame(root string, manager *plugins.Manager) (kind, address string) {
	if manager == nil {
		return "", ""
	}
	r, err := os.OpenRoot(root)
	if err != nil {
		return "", ""
	}
	defer r.Close()
	config, _, err := readLauncherGames(r)
	if err != nil {
		return "", ""
	}
	item, ok := config.current()
	if !ok || !item.Enabled {
		return "", ""
	}
	if manager.Enabled("game-" + item.Kind) {
		return item.Kind, item.BaseURL
	}
	if provider, ok := manager.GameProvider(item.Kind); ok && manager.Enabled(provider) {
		return item.Kind, item.BaseURL
	}
	return "", ""
}

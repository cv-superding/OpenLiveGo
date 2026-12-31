package desktop

import (
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"net"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf8"
)

func prefError(message string) map[string]any {
	return map[string]any{"ok": false, "message": message}
}

// The launcher serializes calls. Only the three explicit save methods may write.
func preferencesCall(root string, method string, args []json.RawMessage) map[string]any {
	switch method {
	case "get_env_form", "get_env_config", "get_persona":
		if len(args) != 0 {
			return prefError("读取设置无需参数")
		}
	case "save_env_form", "save_env_config", "save_persona":
		if len(args) != 1 || !utf8.Valid(args[0]) {
			return prefError("保存参数不正确")
		}
	default:
		return nil
	}
	project, err := os.OpenRoot(root)
	if err != nil {
		return prefError("无法打开项目目录")
	}
	defer project.Close()
	const subdir = "dafeiyu-vtuber"
	if info, err := project.Lstat(subdir); err != nil || !info.IsDir() {
		return prefError("找不到主播项目目录")
	}
	dir, err := project.OpenRoot(subdir)
	if err != nil {
		return prefError("无法打开主播项目目录")
	}
	defer dir.Close()
	if strings.HasSuffix(method, "_persona") {
		return personaPreferences(dir, args)
	}
	raw, err := prefRead(dir, ".env")
	if err != nil {
		return prefError("无法读取本地设置")
	}
	env, lines, ok := prefParse(raw)
	if !ok {
		return prefError("设置格式不支持，请检查是否有多行值")
	}
	models, ok := prefLoadModels(env)
	if !ok {
		return prefError("模型列表格式错误或 ID 重复，未修改配置")
	}
	switch method {
	case "get_env_form":
		return env.guide(models)
	case "get_env_config":
		return env.config(models, raw != nil)
	}
	var payload map[string]any
	if json.Unmarshal(args[0], &payload) != nil || len(payload) == 0 {
		return prefError("请提供要保存的设置")
	}
	updates, message := env.patch(models, method == "save_env_form", payload)
	if message != "" {
		return prefError(message)
	}
	data := prefRender(raw, lines, updates)
	maps.Copy(env, updates)
	// Check that the host will see exactly the requested values before replacing anything.
	after, _, valid := prefParse(data)
	models, ok = prefLoadModels(env)
	if !valid || !ok || !maps.Equal(after, env) || len(data) > 1<<20 || !prefReplace(dir, ".env", raw, data) {
		return prefError("保存失败，请重新读取后重试")
	}
	result := env.flags(models.primary(env))
	result["message"] = "配置已保存，重启主播程序后生效"
	for key := range updates {
		if key == "TTS_PROVIDER" || strings.HasPrefix(key, "EDGE_TTS_") || strings.HasPrefix(key, "ELEVENLABS_") {
			result["message"] = "配置已保存，概览和设置页试听无需重启，本地预览仍使用离线语音"
			if env.provider() == "elevenlabs" {
				result["message"] = "配置已保存，桌面版不提供 ElevenLabs 试听，本地预览仍使用离线语音"
			}
			break
		}
	}
	return result
}

// A missing file is distinct from an empty file. Do not follow links even to
// other files inside the project (a Markdown link could point at private data).
func prefRead(dir *os.Root, name string) ([]byte, error) {
	info, err := dir.Lstat(name)
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil || !info.Mode().IsRegular() || info.Size() > 1<<20 {
		return nil, errors.New("无法读取本地文件")
	}
	b, err := dir.ReadFile(name)
	if err != nil || !utf8.Valid(b) || bytes.IndexByte(b, 0) >= 0 {
		return nil, errors.New("无法读取本地文本")
	}
	return b, nil
}

func prefReplace(dir *os.Root, name string, previous, data []byte) bool {
	if bytes.Equal(previous, data) {
		return true
	}
	// Same-directory replacement; .tmp_* is ignored even after an interrupted save.
	tmp := filepath.Join(filepath.Dir(name), ".tmp_"+rand.Text())
	f, err := dir.OpenFile(tmp, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return false
	}
	defer dir.Remove(tmp)
	if _, err = f.Write(data); err == nil {
		err = f.Sync()
	}
	if closeErr := f.Close(); err != nil || closeErr != nil {
		return false
	}
	current, err := prefRead(dir, name)
	if err != nil || (current == nil) != (previous == nil) || !bytes.Equal(current, previous) {
		return false
	}
	return dir.Rename(tmp, name) == nil
}

const (
	prefPoolKey  = "DEEPSEEK_ENDPOINTS"
	prefBaseKey  = "DEEPSEEK_BASE_URL"
	prefModelKey = "DEEPSEEK_HOST_MODEL"
	prefAPIKey   = "DEEPSEEK_HOST_API_KEY"
	prefMoved    = "接口地址已变更，请为新地址重新填写 API Key"
)

var prefGuideKeys = map[string]string{
	"llmBaseUrl": prefBaseKey, "llmModel": prefModelKey, "deepseekKey": prefAPIKey,
	"douyinRoom": "DOUYIN_ROOM_ID", "biliRoom": "BILI_ROOM_ID",
}

type prefField struct{ key, name, kind string }

// The AI group is rendered from endpoints, not from scalar inputs. Do not
// project the fallback credentials or unrelated .env fields into the webview.
var prefGroups = []struct {
	id, label, hint string
	fields          []prefField
}{
	{"ai", "主播 AI", "OpenAI 兼容接口；更换地址时需重新填写密钥", nil},
	{"tts", "语音", "windows 为本机 SAPI（桌面默认），tone 为离线测试音。Edge 需联网，ElevenLabs 仅保存配置，不提供桌面试听。", []prefField{
		{"TTS_PROVIDER", "语音引擎", "select"},
		{"EDGE_TTS_VOICE", "Edge 中文音色", "select"},
		{"EDGE_TTS_RATE", "Edge 语速", "text"},
		{"ELEVENLABS_API_KEY", "ElevenLabs Key", "secret"},
		{"ELEVENLABS_VOICE_ID", "ElevenLabs 音色 ID", "text"},
		{"ELEVENLABS_MODEL", "ElevenLabs 模型", "text"},
	}},
	{"live", "直播间", "仅保存房间号，不连接直播间", []prefField{
		{"DOUYIN_ROOM_ID", "抖音房间号", "text"}, {"BILI_ROOM_ID", "B站房间号", "text"},
	}},
	{"media", "生成模型", "Agnes 图片和视频选项", []prefField{
		{"AGNES_API_KEY", "Agnes API Key", "secret"},
		{"AGNES_BASE_URL", "接口地址", "text"},
		{"AGNES_IMAGE_MODEL", "图片模型", "text"},
		{"AGNES_VIDEO_MODEL", "视频模型", "text"},
		{"AGNES_WATERMARK_CROP", "裁剪百分比（右,下；仅原版）", "text"},
	}},
}

func prefKnown(key string) bool {
	switch key {
	case prefBaseKey, prefModelKey, prefAPIKey, prefPoolKey:
		return true
	}
	for _, group := range prefGroups {
		for _, f := range group.fields {
			if key == f.key {
				return true
			}
		}
	}
	return false
}

type prefEnv map[string]string
type prefSpan struct{ line, start, end int }

// Match config.readEnv's last-assignment and quoting rules. Index only editable
// values; keep everything else (including BOM, comments and line endings) opaque.
func prefParse(raw []byte) (prefEnv, map[string]prefSpan, bool) {
	env, spans := prefEnv{}, map[string]prefSpan{}
	for i, line := range strings.SplitAfter(string(raw), "\n") {
		s := strings.TrimSpace(strings.TrimPrefix(line, "\ufeff"))
		if s == "" || strings.HasPrefix(s, "#") {
			continue
		}
		key, v, found := strings.Cut(strings.TrimPrefix(s, "export "), "=")
		if !found {
			continue
		}
		key, v = strings.TrimSpace(key), strings.TrimSpace(v)
		quoted := len(v) > 0 && (v[0] == '\'' || v[0] == '"')
		if quoted && strings.LastIndexByte(v, v[0]) == 0 {
			return nil, nil, false // a continuation could be mistaken for an assignment
		}
		if !prefKnown(key) {
			continue
		}
		start := strings.Index(line, "=") + 1
		start += len(line[start:]) - len(strings.TrimLeft(line[start:], " \t"))
		if quoted {
			v = v[:strings.LastIndexByte(v, v[0])+1]
		} else if !strings.HasPrefix(v, "[") {
			v, _, _ = strings.Cut(v, " #")
			v = strings.TrimSpace(v)
		}
		spans[key] = prefSpan{i, start, start + len(v)}
		if quoted {
			text, err := strconv.Unquote(v)
			if err != nil {
				text = v[1 : len(v)-1]
			}
			v = strings.TrimSpace(text)
		}
		env[key] = v
	}
	return env, spans, true
}

func prefRender(raw []byte, spans map[string]prefSpan, updates prefEnv) []byte {
	lines := strings.SplitAfter(string(raw), "\n")
	eol := "\n"
	if bytes.Contains(raw, []byte("\r\n")) {
		eol = "\r\n"
	}
	for _, key := range slices.Sorted(maps.Keys(updates)) {
		v := updates[key]
		if key != prefPoolKey && (strings.Contains(v, " #") || strings.HasPrefix(v, "#") || strings.HasPrefix(v, "\"") || strings.HasPrefix(v, "'")) {
			v = strconv.Quote(v)
		}
		if at, ok := spans[key]; ok {
			line := lines[at.line]
			// readEnv treats comments after an empty value or an unquoted
			// JSON array as part of the value. Keep those values quoted.
			if (v == "" || key == prefPoolKey) && strings.TrimSpace(line[at.end:]) != "" {
				v = strconv.Quote(v)
			}
			lines[at.line] = line[:at.start] + v + line[at.end:]
		} else {
			last := lines[len(lines)-1]
			if last != "" && last != "\ufeff" && !strings.HasSuffix(last, "\n") {
				lines = append(lines, eol)
			}
			lines = append(lines, key+"="+v+eol)
		}
	}
	return []byte(strings.Join(lines, ""))
}

var (
	prefRoom      = regexp.MustCompile(`^[0-9]{1,32}$`)
	prefID        = regexp.MustCompile(`^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}$`)
	prefVoice     = regexp.MustCompile(`^[a-zA-Z0-9]+$`)
	prefCrop      = regexp.MustCompile(`^[0-9]{1,2}(\.[0-9]+)?\s*[,，]\s*[0-9]{1,2}(\.[0-9]+)?$`)
	prefPath      = regexp.MustCompile(`^[/a-zA-Z0-9._~-]*$`)
	prefProviders = []string{"edge", "elevenlabs", "windows", "tone"}
)

// No DNS lookups. Match the host's HTTPS / loopback HTTP policy. In particular,
// never display a partially stripped URL and then attach the old key to it.
func prefURL(s string) bool {
	u, err := url.Parse(s)
	if err != nil || u.Hostname() == "" || u.User != nil || strings.ContainsAny(s, "@?#%\\$") || !prefPath.MatchString(u.Path) || strings.HasSuffix(u.Host, ":") {
		return false
	}
	if p := u.Port(); p != "" {
		if n, err := strconv.Atoi(p); err != nil || n < 1 || n > 65535 {
			return false
		}
	}
	local := u.Hostname() == "localhost" || net.ParseIP(u.Hostname()).IsLoopback()
	return u.Scheme == "https" || (u.Scheme == "http" && local)
}

func prefString(v any) (string, bool) {
	s, ok := v.(string)
	if !ok || len(s) > 4096 || strings.IndexFunc(s, unicode.IsControl) >= 0 || strings.Contains(s, "${") || strings.ContainsAny(s, "\u2028\u2029") {
		return "", false
	}
	return strings.TrimSpace(s), true
}

func prefValid(key, s string) bool {
	if _, ok := prefString(s); !ok {
		return false
	}
	if s == "" {
		return key != "TTS_PROVIDER"
	}
	switch key {
	case prefBaseKey, "AGNES_BASE_URL":
		return prefURL(s)
	case prefAPIKey, "AGNES_API_KEY", "ELEVENLABS_API_KEY":
		return !strings.HasPrefix(s, "…") && !strings.HasPrefix(s, "...") && strings.IndexFunc(s, unicode.IsSpace) < 0
	case "DOUYIN_ROOM_ID", "BILI_ROOM_ID":
		return prefRoom.MatchString(s)
	case "TTS_PROVIDER":
		return slices.Contains(prefProviders, s)
	case "EDGE_TTS_VOICE":
		return s == "zh-CN-XiaoxiaoNeural" || s == "zh-CN-XiaoyiNeural"
	case "EDGE_TTS_RATE":
		n, err := strconv.Atoi(strings.TrimSuffix(s, "%"))
		return err == nil && strings.HasSuffix(s, "%") && n >= -30 && n <= 30
	case "ELEVENLABS_VOICE_ID":
		return prefVoice.MatchString(s)
	case "AGNES_WATERMARK_CROP":
		return prefCrop.MatchString(s)
	default: // model identifiers and endpoint labels are not URLs
		return !strings.Contains(s, "://") && !strings.ContainsAny(s, "@?#\\")
	}
}

// Keep the private records intact (including unknown fields and large numbers).
// Only the explicit projection in config may cross the bridge.
type prefEndpoint map[string]any
type prefModels []prefEndpoint

func (ep prefEndpoint) text(k string) string {
	s, _ := ep[k].(string)
	return strings.TrimSpace(s)
}

func prefLoadModels(env prefEnv) (prefModels, bool) {
	raw := env[prefPoolKey]
	if raw == "" {
		return nil, true
	}
	var rows prefModels
	dec := json.NewDecoder(strings.NewReader(raw))
	dec.UseNumber()
	if !json.Valid([]byte(raw)) || dec.Decode(&rows) != nil || rows == nil || len(rows) > 8 {
		return nil, false
	}
	seen := map[string]bool{}
	for i, row := range rows {
		if row == nil {
			return nil, false
		}
		for field, value := range row {
			// The host unmarshals into a struct, so aliases like APIKey could
			// otherwise override our canonical field after a save.
			for _, k := range []string{"id", "name", "model", "apiKey", "baseUrl"} {
				if strings.EqualFold(field, k) {
					if _, ok := value.(string); !ok || field != k {
						return nil, false
					}
				}
			}
		}
		id := row.text("id")
		if id == "" {
			// Old rows have no id. Use only public fields and original position,
			// never a digest of the key. Persist the id on the first real edit.
			sum := sha256.Sum256(fmt.Appendf(nil, "%d:%q:%q:%q", i, row.text("name"), row.text("baseUrl"), row.text("model")))
			id = fmt.Sprintf("legacy-%x", sum[:16])
			row["id"] = id
		}
		if !prefID.MatchString(id) || seen[id] {
			return nil, false
		}
		seen[id] = true
	}
	return rows, true
}

func (rows prefModels) primary(env prefEnv) prefEndpoint {
	if len(rows) != 0 {
		return rows[0]
	}
	return prefEndpoint{"id": "legacy-single", "name": env[prefModelKey], "baseUrl": env[prefBaseKey], "model": env[prefModelKey], "apiKey": env[prefAPIKey]}
}

func (rows prefModels) visible(env prefEnv) prefModels {
	if len(rows) == 0 && env[prefAPIKey] != "" {
		return prefModels{rows.primary(env)}
	}
	return rows
}

func (env prefEnv) provider() string {
	if v := strings.ToLower(strings.TrimSpace(env["TTS_PROVIDER"])); v != "" {
		return v
	}
	return "windows" // Desktop preview only; never write this implicit default to .env.
}

func (env prefEnv) flags(primary prefEndpoint) map[string]any {
	key := primary.text("apiKey")
	hasModel := key != "" && prefValid(prefAPIKey, key) && prefURL(primary.text("baseUrl")) && primary.text("model") != ""
	douyin, bili := prefRoom.MatchString(env["DOUYIN_ROOM_ID"]), prefRoom.MatchString(env["BILI_ROOM_ID"])
	missing := []string{}
	if !hasModel {
		missing = append(missing, "模型 API Key、接口地址或模型名")
	}
	if env.provider() == "elevenlabs" {
		if env["ELEVENLABS_API_KEY"] == "" {
			missing = append(missing, "ElevenLabs Key")
		}
		if !prefVoice.MatchString(env["ELEVENLABS_VOICE_ID"]) {
			missing = append(missing, "ElevenLabs 音色")
		}
	}
	if !douyin && !bili {
		missing = append(missing, "直播间号")
	}
	return map[string]any{"ok": true, "hasDeepseek": hasModel, "hasDouyinRoom": douyin, "hasBiliRoom": bili, "hasRoom": douyin || bili, "missing": missing}
}

// An endpoint label, URL or other ordinary field can contain a key pasted
// by mistake. Project only fields that can safely round-trip to the editor.
func (env prefEnv) publicFields(rows prefModels) func(string, string) string {
	keys := []string{env[prefAPIKey], env["AGNES_API_KEY"], env["ELEVENLABS_API_KEY"]}
	for _, row := range rows {
		keys = append(keys, row.text("apiKey"))
	}
	return func(key, value string) string {
		if !prefValid(key, value) {
			return ""
		}
		for _, secret := range keys {
			if secret != "" && strings.Contains(value, secret) {
				return ""
			}
		}
		return value
	}
}

func (env prefEnv) guide(rows prefModels) map[string]any {
	primary := rows.primary(env)
	prefPublic := env.publicFields(rows)
	out := env.flags(primary)
	out["deepseekKey"] = ""
	out["deepseekKeySet"] = primary.text("apiKey") != ""
	out["llmBaseUrl"] = prefPublic(prefBaseKey, primary.text("baseUrl"))
	out["llmModel"] = prefPublic(prefModelKey, primary.text("model"))
	out["douyinRoom"] = prefPublic("DOUYIN_ROOM_ID", env["DOUYIN_ROOM_ID"])
	out["biliRoom"] = prefPublic("BILI_ROOM_ID", env["BILI_ROOM_ID"])
	return out
}

func (env prefEnv) config(rows prefModels, exists bool) map[string]any {
	prefPublic := env.publicFields(rows)
	groups := []map[string]any{}
	for _, group := range prefGroups {
		fields := []map[string]any{}
		for _, f := range group.fields {
			secret := f.kind == "secret"
			v, choices := "", []string{}
			if f.key == "TTS_PROVIDER" {
				v, choices = prefPublic(f.key, env.provider()), prefProviders
			} else if f.key == "EDGE_TTS_VOICE" {
				v, choices = prefPublic(f.key, env[f.key]), []string{"zh-CN-XiaoxiaoNeural", "zh-CN-XiaoyiNeural"}
				if v == "" {
					v = choices[0]
				}
			} else if !secret {
				v = prefPublic(f.key, env[f.key])
			}
			fields = append(fields, map[string]any{"key": f.key, "name": f.name, "kind": f.kind, "value": v, "secret": secret, "set": env[f.key] != "", "choices": choices})
		}
		groups = append(groups, map[string]any{"id": group.id, "label": group.label, "hint": group.hint, "fields": fields})
	}
	endpoints := []map[string]any{}
	for _, ep := range rows.visible(env) {
		endpoints = append(endpoints, map[string]any{
			"id": prefPublic("id", ep.text("id")), "name": prefPublic("name", ep.text("name")),
			"baseUrl": prefPublic(prefBaseKey, ep.text("baseUrl")), "model": prefPublic(prefModelKey, ep.text("model")),
			"apiKeySet": ep.text("apiKey") != "",
		})
	}
	return map[string]any{"ok": true, "exists": exists, "groups": groups, "endpoints": endpoints}
}

// The guide edits the primary model. The settings page submits the whole
// ordered list, even when only a voice or room field changed.
func (env prefEnv) patch(rows prefModels, guide bool, payload map[string]any) (prefEnv, string) {
	updates := prefEnv{}
	list, replace := payload["endpoints"]
	for key, raw := range payload {
		if guide {
			key = prefGuideKeys[key]
		} else if key == "endpoints" {
			continue
		}
		if !prefKnown(key) || key == prefPoolKey {
			return nil, "不支持的设置项"
		}
		v, ok := prefString(raw)
		if !ok || !prefValid(key, v) {
			return nil, "设置格式不正确：请检查接口地址、模型、语音和房间号"
		}
		if v == "" && strings.HasSuffix(key, "_API_KEY") {
			continue
		}
		updates[key] = v
	}
	if message := env.checkAddress(updates, "AGNES_BASE_URL", "AGNES_API_KEY"); message != "" {
		return nil, message
	}
	primary := map[string]any{}
	for k, field := range map[string]string{prefBaseKey: "baseUrl", prefModelKey: "model", prefAPIKey: "apiKey"} {
		if v, ok := updates[k]; ok {
			primary[field] = v
			if len(rows) != 0 {
				delete(updates, k)
			}
		}
	}
	if replace && len(primary) != 0 {
		return nil, "请勿同时提交模型列表和单组模型"
	}
	if len(rows) == 0 {
		if message := env.checkAddress(updates, prefBaseKey, prefAPIKey); message != "" {
			return nil, message
		}
	}
	if replace || (len(rows) > 0 && len(primary) > 0) {
		old := rows.visible(env)
		var next prefModels
		if replace {
			// The form skips incomplete or redacted rows. A round-trip of
			// that list is not consent to delete data the user never saw.
			public := env.publicFields(rows)
			for _, ep := range old {
				if public("id", ep.text("id")) == "" || public(prefBaseKey, ep.text("baseUrl")) == "" || public(prefModelKey, ep.text("model")) == "" || public("name", ep.text("name")) != ep.text("name") {
					return nil, "现有端点中有未能显示的字段，请先检查本地配置。其他设置可单独保存。"
				}
			}
			var message string
			next, message = old.merge(list)
			if message != "" {
				return nil, message
			}
		} else {
			ep, message := rows[0].edit(primary)
			if message != "" {
				return nil, message
			}
			next = slices.Clone(rows)
			next[0] = ep
		}
		if !slices.EqualFunc(old, next, prefSameEndpoint) {
			b, err := json.Marshal(next)
			if err != nil || len(b) > 60000 || bytes.Contains(b, []byte("${")) {
				return nil, "模型列表过长或格式不支持"
			}
			updates[prefPoolKey] = string(b)
		}
	}
	for k, v := range updates {
		if env[k] == v {
			delete(updates, k)
		}
	}
	return updates, ""
}

func (env prefEnv) checkAddress(updates prefEnv, base, key string) string {
	v, changed := updates[base]
	if changed && strings.TrimRight(v, "/") != strings.TrimRight(env[base], "/") && env[key] != "" && updates[key] == "" {
		return prefMoved
	}
	if !changed && updates[key] != "" && env[base] != "" && !prefURL(env[base]) {
		return "请先填写有效的接口地址"
	}
	return ""
}

func prefSameEndpoint(a, b prefEndpoint) bool {
	for _, k := range []string{"id", "name", "baseUrl", "model", "apiKey"} {
		if a.text(k) != b.text(k) {
			return false
		}
	}
	return true
}

func (rows prefModels) merge(list any) (prefModels, string) {
	items, ok := list.([]any)
	if !ok || len(items) < 1 || len(items) > 8 {
		return nil, "模型列表需要 1 至 8 个端点"
	}
	byID := map[string]prefEndpoint{}
	for _, ep := range rows {
		byID[ep.text("id")] = ep
	}
	seen := map[string]bool{}
	next := make(prefModels, 0, len(items))
	for _, raw := range items {
		item, ok := raw.(map[string]any)
		if !ok || item["baseUrl"] == nil || item["model"] == nil {
			return nil, "请填写接口地址和模型名"
		}
		id := ""
		if field, exists := item["id"]; exists {
			id, ok = prefString(field)
			if !ok {
				return nil, "模型端点 ID 格式不正确"
			}
		}
		if id == "" {
			id = rand.Text()
		}
		if !prefID.MatchString(id) || seen[id] {
			return nil, "模型端点 ID 格式不正确或重复"
		}
		seen[id] = true
		old := byID[id]
		if old == nil {
			old = prefEndpoint{"id": id}
		}
		ep, message := old.edit(item)
		if message != "" {
			return nil, message
		}
		next = append(next, ep)
	}
	return next, ""
}

func (ep prefEndpoint) edit(item map[string]any) (prefEndpoint, string) {
	next := maps.Clone(ep)
	newKey := false
	for field, key := range map[string]string{"name": "name", "model": prefModelKey, "baseUrl": prefBaseKey, "apiKey": prefAPIKey} {
		raw, present := item[field]
		if !present {
			continue
		}
		v, ok := prefString(raw)
		if !ok || !prefValid(key, v) {
			return nil, "请检查模型端点格式，外部地址须使用 HTTPS 且不能带凭据或查询参数"
		}
		if key == prefAPIKey {
			if v == "" {
				continue
			}
			newKey = true
		}
		next[field] = v
	}
	if !newKey && strings.TrimRight(next.text("baseUrl"), "/") != strings.TrimRight(ep.text("baseUrl"), "/") && ep.text("apiKey") != "" {
		return nil, prefMoved
	}
	if !prefURL(next.text("baseUrl")) || next.text("model") == "" || next.text("apiKey") == "" || !prefValid(prefAPIKey, next.text("apiKey")) {
		return nil, "每个端点都需要有效地址、模型名和对应的 API Key"
	}
	return next, ""
}

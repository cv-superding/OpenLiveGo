package desktop

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/cv-superding/OpenLiveGo/internal/config"
)

func prefProject(t *testing.T) (root, dir string) {
	t.Helper()
	root = t.TempDir()
	dir = filepath.Join(root, "dafeiyu-vtuber")
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	return root, dir
}

func prefPut(t *testing.T, dir, name, text string) {
	t.Helper()
	if err := os.WriteFile(filepath.Join(dir, name), []byte(text), 0600); err != nil {
		t.Fatal(err)
	}
}

func prefBytes(t *testing.T, dir, name string) string {
	t.Helper()
	b, err := os.ReadFile(filepath.Join(dir, name))
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

// Exercise the JSON shapes seen by app.js, not the bridge's internal Go types.
func prefCall(t *testing.T, root, method string, ok bool, args ...any) map[string]any {
	t.Helper()
	var raw []json.RawMessage
	for _, arg := range args {
		b, err := json.Marshal(arg)
		if err != nil {
			t.Fatal(err)
		}
		raw = append(raw, b)
	}
	b, err := json.Marshal(preferencesCall(root, method, raw))
	var out map[string]any
	if err != nil || json.Unmarshal(b, &out) != nil || out["ok"] != ok {
		t.Fatalf("%s: expected ok=%t, got %s", method, ok, b)
	}
	for _, hidden := range []string{"PRIVATE", "BILI_SESSDATA", "DOUYIN_COOKIE", "OTHER_OPT", root} {
		if strings.Contains(string(b), hidden) {
			t.Fatalf("%s: disclosed private data", method)
		}
	}
	if !ok && (out["message"] == nil || out["message"] == "") {
		t.Fatalf("%s: missing safe error", method)
	}
	return out
}

func TestPreferencesReadsDoNotCreateFilesOrDispatchOtherMethods(t *testing.T) {
	root, dir := prefProject(t)
	for _, method := range []string{"get_env_text", "save_env_text", "test_llm", "check_douyin", "unknown"} {
		if preferencesCall(root, method, nil) != nil {
			t.Fatalf("unexpected handler for %s", method)
		}
	}
	if v := prefCall(t, root, "get_env_form", true); v["hasDeepseek"] != false || v["hasRoom"] != false {
		t.Fatal("new project should be unconfigured")
	}
	if v := prefCall(t, root, "get_env_config", true); v["exists"] != false || len(v["endpoints"].([]any)) != 0 {
		t.Fatal("unexpected endpoints on first run")
	}
	prefCall(t, root, "save_env_config", false, map[string]string{"DOUYIN_COOKIE": "PRIVATE"})
	prefCall(t, root, "save_env_form", false, "PRIVATE")
	prefCall(t, root, "save_env_form", false, map[string]string{"llmModel": "hi"}, 2)
	if files, err := os.ReadDir(dir); err != nil || len(files) != 0 {
		t.Fatalf("unexpected files: %v, %v", files, err)
	}
}

func TestPreferencesDesktopVoiceDefault(t *testing.T) {
	root, dir := prefProject(t)
	view := prefCall(t, root, "get_env_config", true)
	var provider map[string]any
	for _, group := range view["groups"].([]any) {
		for _, item := range group.(map[string]any)["fields"].([]any) {
			if field := item.(map[string]any); field["key"] == "TTS_PROVIDER" {
				provider = field
			}
		}
	}
	if provider["value"] != "windows" || provider["set"] != false {
		t.Errorf("desktop default must match offline preview, got %v", provider)
	}
	prefCall(t, root, "save_env_config", true, map[string]string{"BILI_ROOM_ID": "123"})
	if strings.Contains(prefBytes(t, dir, ".env"), "TTS_PROVIDER") {
		t.Fatal("an unrelated save must not persist an implicit voice default")
	}
	saved := prefCall(t, root, "save_env_config", true, map[string]string{"TTS_PROVIDER": "tone"})
	if !strings.Contains(saved["message"].(string), "试听无需重启") {
		t.Errorf("misleading voice save notice: %v", saved["message"])
	}
}

const prefUnrelated = "\ufeff# untouched\r\nOTHER_OPT=PRIVATE\r\nDOUYIN_COOKIE='PRIVATE=a # x'\r\nBILI_SESSDATA=PRIVATE\r\n"
const prefLegacy = "DEEPSEEK_HOST_API_KEY=fake-PRIVATE\r\nDEEPSEEK_BASE_URL=https://one.invalid/v1\r\nDEEPSEEK_HOST_MODEL=old\r\n"

func TestPreferencesLauncherViewsAndSelectiveSaves(t *testing.T) {
	root, dir := prefProject(t)
	prefPut(t, dir, "config.yaml", "{}")
	before := prefUnrelated + prefLegacy + "export TTS_PROVIDER=edge\r\nELEVENLABS_API_KEY=voice-PRIVATE\r\nAGNES_API_KEY=media-PRIVATE\r\nBILI_ROOM_ID='00018' # room\r\n"
	prefPut(t, dir, ".env", before)
	v := prefCall(t, root, "get_env_form", true)
	if v["hasDeepseek"] != true || v["hasBiliRoom"] != true || v["hasRoom"] != true || v["biliRoom"] != "00018" || v["llmModel"] != "old" || v["llmBaseUrl"] != "https://one.invalid/v1" || len(v["missing"].([]any)) != 0 {
		t.Fatalf("unexpected guide view: %v", v)
	}
	view := prefCall(t, root, "get_env_config", true)
	fields := map[string]map[string]any{}
	for _, group := range view["groups"].([]any) {
		for _, f := range group.(map[string]any)["fields"].([]any) {
			field := f.(map[string]any)
			fields[field["key"].(string)] = field
		}
	}
	if len(view["groups"].([]any)) != 4 || fields["TTS_PROVIDER"]["value"] != "edge" || len(fields["TTS_PROVIDER"]["choices"].([]any)) != 4 {
		t.Fatal("expected Go provider choices and preserved Edge selection")
	}
	for _, k := range []string{"ELEVENLABS_API_KEY", "AGNES_API_KEY"} {
		if f := fields[k]; f["secret"] != true || f["set"] != true || f["value"] != "" {
			t.Fatal("secret should expose only presence")
		}
	}
	eps := view["endpoints"].([]any)
	ep := eps[0].(map[string]any)
	if ep["apiKey"] != nil || ep["apiKeySet"] != true || ep["id"] == "" || ep["id"] == nil || prefBytes(t, dir, ".env") != before {
		t.Fatal("legacy view should be read-only, with a stable id and no key")
	}
	prefCall(t, root, "save_env_config", true, map[string]any{
		"endpoints": eps, "ELEVENLABS_API_KEY": "  ", "AGNES_API_KEY": "", "ELEVENLABS_VOICE_ID": "abc123",
		"AGNES_IMAGE_MODEL": "im", "AGNES_VIDEO_MODEL": "vid", "ELEVENLABS_MODEL": "speech",
	})
	if got := prefBytes(t, dir, ".env"); !strings.HasPrefix(got, before) || strings.Contains(got, "DEEPSEEK_ENDPOINTS") {
		t.Fatal("an unchanged endpoint list must not migrate or rewrite legacy settings")
	}
	prefCall(t, root, "save_env_form", true, map[string]string{"deepseekKey": "", "llmModel": "new", "douyinRoom": "1700", "biliRoom": ""})
	for _, voice := range []string{"windows", "tone", "elevenlabs"} {
		prefCall(t, root, "save_env_config", true, map[string]string{"TTS_PROVIDER": voice})
		c, err := config.Load(root, "", 0)
		if err != nil || c.Env["TTS_PROVIDER"] != voice || c.Env["DEEPSEEK_HOST_MODEL"] != "new" || c.Env["DEEPSEEK_HOST_API_KEY"] != "fake-PRIVATE" || c.Env["ELEVENLABS_MODEL"] != "speech" || c.Env["AGNES_VIDEO_MODEL"] != "vid" || c.Env["AGNES_IMAGE_MODEL"] != "im" {
			t.Fatalf("Go host could not load saved values: %v", err)
		}
	}
	v = prefCall(t, root, "get_env_form", true)
	if v["hasDouyinRoom"] != true || v["douyinRoom"] != "1700" || v["hasBiliRoom"] != false || !strings.HasPrefix(prefBytes(t, dir, ".env"), prefUnrelated) {
		t.Fatal("room or unrelated lines changed unexpectedly")
	}
	if files, err := os.ReadDir(dir); err != nil || len(files) != 2 {
		t.Fatal("save left a backup or temporary file")
	}
}

const prefPool = `[{"name":"first","baseUrl":"https://one.invalid/v1/","apiKey":"first-PRIVATE","model":"m","future":{"n":9007199254740993}},{"id":"second","name":"other","baseUrl":"https://two.invalid","apiKey":"second-PRIVATE","model":"m","extra":"PRIVATE"}]`

func TestPreferencesEndpointIDsFollowRowsAndGuideUpdatesPrimary(t *testing.T) {
	root, dir := prefProject(t)
	prefPut(t, dir, "config.yaml", "{}")
	prefPut(t, dir, ".env", prefUnrelated+prefLegacy+"DEEPSEEK_ENDPOINTS="+prefPool)
	rows := func() []any { return prefCall(t, root, "get_env_config", true)["endpoints"].([]any) }
	first, second := rows()[0].(map[string]any), rows()[1].(map[string]any)
	if id := first["id"]; id == nil || id == "" || id != rows()[0].(map[string]any)["id"] || second["id"] != "second" {
		t.Fatal("unstable endpoint identity")
	}
	first["apiKey"], first["model"] = "", "renamed"
	first["future"] = "do-not-overwrite"
	newEP := map[string]string{"id": "", "name": "local", "baseUrl": "http://127.0.0.1:9100/v1", "model": "chat", "apiKey": "new-PRIVATE"}
	prefCall(t, root, "save_env_config", true, map[string]any{"endpoints": []any{second, first, newEP}})
	if v := prefCall(t, root, "get_env_form", true); v["llmBaseUrl"] != "https://two.invalid" || v["llmModel"] != "m" {
		t.Fatal("guide not using the primary endpoint")
	}
	prefCall(t, root, "save_env_form", true, map[string]string{"llmBaseUrl": "https://two.invalid", "llmModel": "primary", "deepseekKey": ""})
	c, err := config.Load(root, "", 0)
	if err != nil {
		t.Fatal(err)
	}
	raw := c.Env["DEEPSEEK_ENDPOINTS"]
	var list []struct{ ID, Model, APIKey, Extra string }
	if json.Unmarshal([]byte(raw), &list) != nil || len(list) != 3 || list[0].APIKey != "second-PRIVATE" || list[0].Extra != "PRIVATE" || list[0].Model != "primary" || list[1].ID != first["id"] || list[1].APIKey != "first-PRIVATE" || list[1].Model != "renamed" || list[2].ID == "" || list[2].APIKey != "new-PRIVATE" || !strings.Contains(raw, "9007199254740993") {
		t.Fatal("reordering or guide save lost endpoint identity, metadata or keys")
	}
	if !strings.HasPrefix(prefBytes(t, dir, ".env"), prefUnrelated+prefLegacy) {
		t.Fatal("guide must not copy primary settings into the independent fallback")
	}
}

func TestPreferencesRejectInvalidPatchBeforeChangingAnything(t *testing.T) {
	root, dir := prefProject(t)
	before := prefUnrelated + prefLegacy + "AGNES_API_KEY=PRIVATE\n"
	prefPut(t, dir, ".env", before)
	for _, patch := range []map[string]any{
		{"llmBaseUrl": "https://two.invalid", "deepseekKey": ""},
		{"llmBaseUrl": "https://one.invalid/v2"},
		{"llmBaseUrl": "", "deepseekKey": ""},
		{"douyinRoom": "https://user:PRIVATE@invalid/?t=PRIVATE"},
		{"deepseekKey": "PRIVATE\nOTHER_OPT=oops"}, {"biliRoom": nil},
	} {
		prefCall(t, root, "save_env_form", false, patch)
	}
	for _, patch := range []map[string]any{
		{"AGNES_BASE_URL": "https://two.invalid", "AGNES_API_KEY": ""},
		{"AGNES_BASE_URL": "http://outside.invalid", "AGNES_API_KEY": "PRIVATE"},
		{"AGNES_BASE_URL": "https://user:PRIVATE@x.invalid", "AGNES_API_KEY": "PRIVATE"},
		{"AGNES_BASE_URL": "https://x.invalid?token=PRIVATE", "AGNES_API_KEY": "PRIVATE"},
		{"TTS_PROVIDER": "edge", "EDGE_TTS_VOICE": "bad/voice"}, {"TTS_PROVIDER": "edge", "EDGE_TTS_RATE": "+200%"}, {"BILI_ROOM_ID": 15}, {"AGNES_IMAGE_MODEL": "${OTHER_OPT}"},
		{"EDGE_TTS_PYTHON": "PRIVATE"}, {"EDGE_TTS_PROXY": "http://127.0.0.1:1234"},
		{"ELEVENLABS_API_KEY": "\r\nPRIVATE"}, {"DOUYIN_COOKIE": "PRIVATE"}, {"OTHER_OPT": "PRIVATE"},
		{"DEEPSEEK_ENDPOINTS": prefPool}, {"endpoints": []any{}},
	} {
		patch["DOUYIN_ROOM_ID"] = "45"
		prefCall(t, root, "save_env_config", false, patch)
	}
	if prefBytes(t, dir, ".env") != before {
		t.Fatal("invalid patch caused a partial save")
	}
	prefCall(t, root, "save_env_form", true, map[string]string{"llmBaseUrl": "http://localhost:9123/v1", "deepseekKey": "fresh-PRIVATE"})
	prefCall(t, root, "save_env_config", true, map[string]string{"AGNES_BASE_URL": "https://two.invalid", "AGNES_API_KEY": "another-PRIVATE"})
	if s := prefBytes(t, dir, ".env"); !strings.Contains(s, "fresh-PRIVATE") || !strings.Contains(s, "another-PRIVATE") {
		t.Fatal("explicit key rotation failed")
	}
}

func TestPreferencesEndpointKeyCannotMoveOrBeGuessed(t *testing.T) {
	root, dir := prefProject(t)
	before := "DEEPSEEK_ENDPOINTS=" + prefPool + "\n"
	prefPut(t, dir, ".env", before)
	prefCall(t, root, "save_env_form", false, map[string]string{"llmBaseUrl": "https://moved.invalid", "deepseekKey": ""})
	for _, id := range []string{"", "other", "second"} {
		row := map[string]string{"id": id, "baseUrl": "https://one.invalid/v1", "model": "m", "apiKey": ""}
		prefCall(t, root, "save_env_config", false, map[string]any{"endpoints": []any{row}})
	}
	row := map[string]string{"id": "second", "baseUrl": "https://two.invalid", "model": "test"}
	for _, list := range []any{[]any{row, row}, []any{row, nil}, "PRIVATE", nil} {
		prefCall(t, root, "save_env_config", false, map[string]any{"endpoints": list})
	}
	if prefBytes(t, dir, ".env") != before {
		t.Fatal("invalid id or implicit key transfer modified the pool")
	}
	row["baseUrl"], row["apiKey"] = "https://other.invalid", "replace-PRIVATE"
	prefCall(t, root, "save_env_config", true, map[string]any{"endpoints": []any{row}})
	if got := prefBytes(t, dir, ".env"); strings.Contains(got, "second-PRIVATE") || !strings.Contains(got, "replace-PRIVATE") || !strings.Contains(got, `"extra":"PRIVATE"`) {
		t.Fatal("explicit endpoint edit did not preserve metadata and rotate the key")
	}
}

func TestPreferencesNeverDisplayCredentialURLsOrOverwriteDamagedPool(t *testing.T) {
	root, dir := prefProject(t)
	prefPut(t, dir, ".env", "DEEPSEEK_BASE_URL=https://user:PRIVATE@x.invalid/v1\nDEEPSEEK_HOST_API_KEY=PRIVATE\nAGNES_BASE_URL=https://x.invalid/?api_key=PRIVATE\nDOUYIN_ROOM_ID=https://x.invalid/?token=PRIVATE\n")
	prefCall(t, root, "get_env_form", true)
	prefCall(t, root, "get_env_config", true)
	prefPut(t, dir, ".env", "DEEPSEEK_ENDPOINTS="+strings.Replace(prefPool, "https://one.invalid/v1/", "https://user:PRIVATE@x.invalid/v1?token=PRIVATE", 1))
	prefCall(t, root, "get_env_form", true)
	prefCall(t, root, "get_env_config", true)
	for _, bad := range []string{"[PRIVATE", strings.Replace(prefPool, `"name":"first"`, `"id":"second"`, 1)} {
		text := "DEEPSEEK_ENDPOINTS=" + bad
		prefPut(t, dir, ".env", text)
		prefCall(t, root, "save_env_form", false, map[string]string{"llmModel": "new"})
		if prefBytes(t, dir, ".env") != text {
			t.Fatal("corrupt pool replaced")
		}
	}
}

func TestPreferencesHiddenRowIsNotImplicitlyDeleted(t *testing.T) {
	root, dir := prefProject(t)
	// The original settings page skips rows whose base URL is empty.
	before := "DEEPSEEK_ENDPOINTS=" + strings.Replace(prefPool, "https://one.invalid/v1/", "https://user:PRIVATE@one.invalid/v1", 1) + "\n"
	prefPut(t, dir, ".env", before)
	rows := prefCall(t, root, "get_env_config", true)["endpoints"].([]any)
	if len(rows) != 2 || rows[0].(map[string]any)["baseUrl"] != "" {
		t.Fatal("expected an address hidden from the UI")
	}
	prefCall(t, root, "save_env_config", false, map[string]any{"endpoints": rows[1:]})
	prefCall(t, root, "save_env_config", true, map[string]string{"TTS_PROVIDER": "tone"})
	if prefBytes(t, dir, ".env") != before+"TTS_PROVIDER=tone\n" {
		t.Fatal("hidden endpoint was lost during an unrelated save")
	}
}

func TestPreferencesNoKeyCopiesInPublicFields(t *testing.T) {
	root, dir := prefProject(t)
	prefPut(t, dir, ".env", `DEEPSEEK_ENDPOINTS=[{"id":"row","name":"first-PRIVATE","baseUrl":"https://one.invalid/v1/first-PRIVATE","model":"m","apiKey":"first-PRIVATE"}]
AGNES_API_KEY=other-PRIVATE
AGNES_IMAGE_MODEL=other-PRIVATE
`)
	prefCall(t, root, "get_env_config", true)
	prefCall(t, root, "get_env_form", true)
}

func TestPreferencesCanUpdateQuotedPoolAndKeepInlineComment(t *testing.T) {
	root, dir := prefProject(t)
	prefPut(t, dir, "config.yaml", "{}")
	prefPut(t, dir, ".env", "\ufeffexport DEEPSEEK_ENDPOINTS = '"+prefPool+"' # original\r\n")
	prefCall(t, root, "save_env_form", true, map[string]string{"llmModel": "new-model"})
	c, err := config.Load(root, "", 0)
	if err != nil || !json.Valid([]byte(c.Env["DEEPSEEK_ENDPOINTS"])) || !strings.Contains(c.Env["DEEPSEEK_ENDPOINTS"], "new-model") || !strings.HasSuffix(prefBytes(t, dir, ".env"), " # original\r\n") {
		t.Fatal("pool and comment must both survive the edit")
	}
}

func TestPreferencesSymlinkedEnvRefused(t *testing.T) {
	root, dir := prefProject(t)
	prefPut(t, dir, "another", "TTS_PROVIDER=tone\n")
	if err := os.Symlink("another", filepath.Join(dir, ".env")); err != nil {
		t.Skip("symlinks unavailable")
	}
	prefCall(t, root, "get_env_config", false)
	prefCall(t, root, "save_env_config", false, map[string]string{"TTS_PROVIDER": "windows"})
	if prefBytes(t, dir, "another") != "TTS_PROVIDER=tone\n" {
		t.Fatal("save changed the symlink target")
	}
}

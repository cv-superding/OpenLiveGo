package config

import (
	"os"
	"path/filepath"
	"testing"
)

func TestProjectConfig(t *testing.T) {
	root := fixture(t, "server: {port: 9002}\nbrain: {max_text_chars: 62}\naudio: {max_duration_seconds: 18}\n")
	cfg, err := Load(root, "", 0)
	if err != nil {
		t.Fatal(err)
	}
	if cfg.Server.Port != 9002 || cfg.Brain.MaxText != 62 || cfg.Audio.MaxSeconds != 18 || !filepath.IsAbs(cfg.Dir) {
		t.Fatal("运行参数未加载")
	}
}
func fixture(t *testing.T, raw string) string {
	t.Helper()
	root := t.TempDir()
	dir := filepath.Join(root, "dafeiyu-vtuber")
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "config.yaml"), []byte(raw), 0600); err != nil {
		t.Fatal(err)
	}
	return root
}
func TestLauncherAndCLIOverrideYAML(t *testing.T) {
	root := fixture(t, "server: {port: 8866}\nbrain: {max_text_chars: 45}\n")
	if err := os.WriteFile(filepath.Join(root, "launcher_settings.json"), []byte(`{"server":{"port":12345},"obs":{"preset":"portrait","delay":2},"network":{"mode":"direct"}}`), 0600); err != nil {
		t.Fatal(err)
	}
	custom := filepath.Join(root, "extra.yml")
	os.WriteFile(custom, []byte("brain: {max_tokens: 40}"), 0600)
	for port, want := range map[int]int{0: 12345, 9999: 9999} {
		c, err := Load(root, custom, port)
		if err != nil {
			t.Fatal(err)
		}
		if c.Server.Port != want || c.Brain.MaxText != 45 || c.Brain.MaxTokens != 40 || c.Overlay["canvas"].(map[string]any)["height"] != 1920 || c.Network.Mode != "direct" {
			t.Fatal("配置覆盖不正确")
		}
	}
}
func TestRejectUnsafeOrInvalidConfig(t *testing.T) {
	for _, raw := range []string{"server: {host: 0.0.0.0}", "server: {port: 80}", "brain: {queue_size: -3}", "music: {dir: ../}", "persona: {card: .env}", "audio: {max_duration_seconds: -1}"} {
		if _, err := Load(fixture(t, raw), "", 0); err == nil {
			t.Errorf("unexpectedly accepted %s", raw)
		}
	}
}
func TestDotEnvQuotedJSONAndPrivateKeys(t *testing.T) {
	root := fixture(t, "{}")
	os.WriteFile(filepath.Join(root, "dafeiyu-vtuber", ".env"), []byte("\ufeffDEEPSEEK_HOST_MODEL='chat' # comment\r\nDEEPSEEK_ENDPOINTS=[{\"model\":\"x=y#1\"}]\nBILI_SESSDATA=ignore\n"), 0600)
	c, err := Load(root, "", 0)
	if err != nil {
		t.Fatal(err)
	}
	if c.Env["DEEPSEEK_HOST_MODEL"] != "chat" || c.Env["DEEPSEEK_ENDPOINTS"] != `[{"model":"x=y#1"}]` || c.Env["BILI_SESSDATA"] != "" {
		t.Fatal("配置解析或白名单不正确")
	}
}

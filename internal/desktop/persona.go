package desktop

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"unicode/utf8"

	"gopkg.in/yaml.v3"
)

// As in the host, the path is relative to dafeiyu-vtuber and comes only from
// persona.card, never from the webview. Never fall back after a config error.
func personaCardPath(dir *os.Root) (string, bool) {
	var cfg struct{ Persona struct{ Card string } }
	b, err := prefRead(dir, "config.yaml")
	if err != nil || yaml.Unmarshal(b, &cfg) != nil {
		return "", false
	}
	name := cfg.Persona.Card
	if name == "" {
		name = "memory/角色卡.md"
	}
	name = filepath.ToSlash(name)
	if !filepath.IsLocal(name) || !strings.EqualFold(filepath.Ext(name), ".md") || strings.ContainsAny(name, ":\\\r\n\x00") {
		return "", false
	}
	parent := ""
	parts := strings.Split(name, "/")
	for i, part := range parts {
		if part == "" || strings.HasPrefix(part, ".") || strings.HasSuffix(part, ".") || strings.TrimSpace(part) != part {
			return "", false
		}
		if i < len(parts)-1 {
			parent = filepath.Join(parent, part)
			info, err := dir.Lstat(parent)
			if !errors.Is(err, os.ErrNotExist) && (err != nil || !info.IsDir()) {
				return "", false
			}
		}
	}
	return name, true
}

func personaPreferences(dir *os.Root, args []json.RawMessage) map[string]any {
	name, ok := personaCardPath(dir)
	if !ok {
		return prefError("请检查项目内的角色卡路径和配置格式")
	}
	original, err := prefRead(dir, name)
	if err != nil {
		return prefError("无法读取角色卡")
	}
	if len(args) == 0 {
		text := strings.TrimPrefix(string(original), "\ufeff")
		text = strings.ReplaceAll(strings.ReplaceAll(text, "\r\n", "\n"), "\r", "\n")
		return map[string]any{"ok": true, "exists": original != nil, "path": "dafeiyu-vtuber/" + name, "text": text}
	}
	var text string
	if json.Unmarshal(args[0], &text) != nil || strings.TrimSpace(text) == "" || strings.ContainsRune(text, 0) || utf8.RuneCountInString(text) > 40000 {
		return prefError("角色卡须为非空文本，最多 4 万字符")
	}
	if dir.MkdirAll(filepath.Dir(name), 0700) != nil || !prefReplace(dir, name, original, []byte(text)) {
		return prefError("角色卡保存失败，请重新读取后重试")
	}
	return map[string]any{"ok": true, "message": "角色卡已保存"}
}

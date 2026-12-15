package desktop

import (
	"encoding/json"
	"errors"
	"io/fs"
	"maps"
	"os"
	"slices"
	"strings"
	"unicode"
	"unicode/utf8"
)

func openAvatarDir(root string) (*os.Root, error) {
	project, err := os.OpenRoot(root)
	if err != nil {
		return nil, err
	}
	defer project.Close()
	const base = "dafeiyu-vtuber/overlay/avatar"
	if err := extensionDir(project, base, false); err != nil {
		return nil, err
	}
	return project.OpenRoot(base)
}

func avatarKeys(fields map[string]json.RawMessage) []string {
	keys := slices.AppendSeq([]string{}, maps.Keys(fields))
	slices.Sort(keys)
	return keys
}

// IDs are both directory names and unescaped URL segments in the overlay.
func validAvatarID(id string) bool {
	return utf8.ValidString(id) && !strings.HasPrefix(id, ".") && !strings.HasSuffix(id, ".") &&
		!strings.Contains(id, "..") && !strings.ContainsAny(id, `/\:%?#`) &&
		strings.TrimSpace(id) == id && strings.IndexFunc(id, unicode.IsControl) < 0
}

// Like host/web.py, list only packs/<id>/pack.json, not standalone rig.json files.
func avatarItems(dir *os.Root, current string) ([]map[string]any, error) {
	items := []map[string]any{}
	if err := extensionDir(dir, "packs", false); errors.Is(err, os.ErrNotExist) {
		return items, nil
	} else if err != nil {
		return nil, err
	}
	entries, err := fs.ReadDir(dir.FS(), "packs")
	if err != nil {
		return nil, err
	}
	for _, entry := range entries {
		id := entry.Name()
		if !entry.IsDir() || !validAvatarID(id) {
			continue
		}
		path := "packs/" + id + "/pack.json"
		data, err := prefRead(dir, path)
		var meta *struct {
			Name              string `json:"name"`
			CommercialUse     bool   `json:"commercialUse"`
			Layers, Video     map[string]json.RawMessage
			Actions, Emotions map[string]json.RawMessage
		}
		if err != nil || json.Unmarshal(data, &meta) != nil || meta == nil {
			continue
		}
		if meta.Name == "" {
			meta.Name = id
		}
		renderer := "rig"
		if len(meta.Layers) > 0 {
			renderer = "layers"
		} else if len(meta.Video) > 0 {
			renderer = "video"
		}
		items = append(items, map[string]any{
			"id": id, "pack": path, "name": meta.Name, "commercial": meta.CommercialUse,
			"renderer": renderer, "current": current == path,
			"actions": avatarKeys(meta.Actions), "emotions": avatarKeys(meta.Emotions),
		})
	}
	return items, nil
}

func avatarPacks(root string) map[string]any {
	dir, err := openAvatarDir(root)
	if err != nil {
		return failure("无法打开形象目录")
	}
	defer dir.Close()
	data, err := prefRead(dir, "avatar.json")
	if err != nil {
		return failure("无法读取形象配置")
	}
	var cfg struct{ Pack string }
	_ = json.Unmarshal(data, &cfg) // An absent or damaged configuration has no current pack.
	items, err := avatarItems(dir, cfg.Pack)
	if err != nil {
		return failure("无法读取形象包列表")
	}
	return map[string]any{"ok": true, "items": items, "current": cfg.Pack}
}

func switchAvatar(root, pack string) map[string]any {
	dir, err := openAvatarDir(root)
	if err != nil {
		return failure("无法打开形象目录")
	}
	defer dir.Close()
	// Re-enumerate on each switch. Never open a path supplied by the webview.
	items, err := avatarItems(dir, "")
	if err != nil {
		return failure("无法读取形象包列表")
	}
	i := slices.IndexFunc(items, func(item map[string]any) bool { return item["pack"] == pack })
	if i < 0 {
		return failure("请选择列表中的有效形象包")
	}
	item := items[i]
	previous, err := prefRead(dir, "avatar.json")
	cfg := make(map[string]json.RawMessage)
	if err != nil || previous != nil && (json.Unmarshal(previous, &cfg) != nil || cfg == nil) {
		return failure("形象配置无法读取或格式错误，未修改 avatar.json")
	}
	cfg["pack"], _ = json.Marshal(pack)
	cfg["renderer"], _ = json.Marshal(item["renderer"])
	data, err := json.MarshalIndent(cfg, "", "  ")
	if err != nil || len(data) > 1<<20 || !prefReplace(dir, "avatar.json", previous, data) {
		return failure("保存形象配置失败，请重新读取后重试")
	}
	out := success("已切换到「" + item["name"].(string) + "」，请手动刷新形象页")
	out["renderer"] = item["renderer"]
	return out
}

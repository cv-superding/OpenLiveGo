package config

import (
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"regexp"
	"strings"
	"unicode"
	"unicode/utf8"
)

const (
	launcherFile = "launcher_settings.json"
	runtimeDir   = "dafeiyu-vtuber/runtime"
	backupFile   = runtimeDir + "/launcher_settings.json.bak"
	layoutFile   = runtimeDir + "/launcher_custom_layout.json"
	settingsLock = runtimeDir + "/launcher_settings.lock"
)

var (
	errSettingsFormat   = errors.New("launcher_settings.json 格式错误，未修改配置")
	errSettingsRead     = errors.New("无法读取启动器设置")
	errSettingsWrite    = errors.New("无法写入启动器设置或备份")
	errSettingsConflict = errors.New("设置已变更或正在保存，请刷新后重试")
	proxyHostPattern    = regexp.MustCompile(`^[A-Za-z0-9.\-]{1,120}$`)
	obsPathPattern      = regexp.MustCompile(`^(?:[a-zA-Z]:[\\/])?[^:"<>|?*]*$`)
)

// The only mapping between the public editor and the private launcher file.
var editorFields = []struct {
	key, section, name string
	fallback           any
}{
	{"port", "server", "port", 8765},
	{"mode", "network", "mode", "system"},
	{"proxyHost", "network", "host", "127.0.0.1"},
	{"proxyPort", "network", "port", 7897},
	{"preset", "obs", "preset", "landscape"},
	{"delay", "obs", "delay", 0.0},
	{"obsPath", "paths", "obs", ""},
}

var layoutKeys = []string{"canvas", "game", "danmaku", "components"}

func SettingsConflict(err error) bool { return errors.Is(err, errSettingsConflict) }

// ReadSettings returns only editable fields and opaque concurrency/backup metadata.
// It does not load YAML, environment files or executables, or create any files.
func ReadSettings(root string) (map[string]any, error) {
	r, err := os.OpenRoot(root)
	if err != nil {
		return nil, errSettingsRead
	}
	defer r.Close()
	_, _, view, err := loadSettings(r)
	return view, err
}

func readOptional(r *os.Root, name string) ([]byte, error) {
	info, err := r.Lstat(name)
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil || !info.Mode().IsRegular() {
		return nil, errSettingsRead
	}
	raw, err := r.ReadFile(name)
	if err != nil {
		return nil, errSettingsRead
	}
	return raw, nil
}

func loadSettings(r *os.Root) ([]byte, map[string]any, map[string]any, error) {
	raw, err := readOptional(r, launcherFile)
	if err != nil {
		return nil, nil, nil, err
	}
	doc := map[string]any{}
	if raw != nil {
		doc, err = decodeSettings(raw)
		if err != nil {
			return nil, nil, nil, err
		}
	}
	view, err := settingsView(doc)
	if err != nil {
		return nil, nil, nil, err
	}
	info, err := r.Lstat(backupFile)
	view["hasBackup"] = err == nil && info.Mode().IsRegular()
	view["revision"] = fmt.Sprintf("%x", sha256.Sum256(raw))
	return raw, doc, view, nil
}

// Do not let encoding/json silently collapse duplicate keys or round unknown
// integers. Never propagate parser errors containing fragments of private input.
func decodeSettings(raw []byte) (map[string]any, error) {
	if !utf8.Valid(raw) || !json.Valid(raw) {
		return nil, errSettingsFormat
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	v, err := settingsValue(dec)
	doc, ok := v.(map[string]any)
	if !ok || err != nil {
		return nil, errSettingsFormat
	}
	return doc, nil
}

func settingsValue(dec *json.Decoder) (any, error) {
	token, err := dec.Token()
	if err != nil {
		return nil, errSettingsFormat
	}
	switch token {
	case json.Delim('{'):
		obj := make(map[string]any)
		for dec.More() {
			key, err := dec.Token()
			name, ok := key.(string)
			if !ok || err != nil {
				return nil, errSettingsFormat
			}
			if _, exists := obj[name]; exists {
				return nil, errSettingsFormat
			}
			obj[name], err = settingsValue(dec)
			if err != nil {
				return nil, err
			}
		}
		_, err = dec.Token()
		return obj, err
	case json.Delim('['):
		items := []any{}
		for dec.More() {
			item, err := settingsValue(dec)
			if err != nil {
				return nil, err
			}
			items = append(items, item)
		}
		_, err = dec.Token()
		return items, err
	default:
		return token, nil
	}
}

func settingsView(doc map[string]any) (map[string]any, error) {
	view := make(map[string]any)
	for _, f := range editorFields {
		section, ok := doc[f.section].(map[string]any)
		if _, present := doc[f.section]; present && !ok {
			return nil, errSettingsFormat
		}
		v, present := section[f.name]
		if !present {
			v = f.fallback
		}
		if f.key == "preset" {
			// Names used by the original Python launcher UI.
			switch v {
			case "standard":
				v = "landscape"
			case "right", "fullscreen", "minimal":
				v = "custom"
			}
			for _, key := range layoutKeys {
				if coords, exists := section[key]; exists {
					if _, ok := coords.(map[string]any); !ok {
						return nil, errSettingsFormat
					}
					if !present {
						v = "custom"
					}
				}
			}
		}
		value, err := editorValue(f.key, v)
		if err != nil {
			return nil, err
		}
		view[f.key] = value
	}
	if view["mode"] == "proxy" && view["port"] == view["proxyPort"] {
		return nil, errors.New("代理端口不能和服务端口相同")
	}
	return view, nil
}

func editorValue(key string, value any) (any, error) {
	s, isString := value.(string)
	switch key {
	case "mode":
		if s == "system" || s == "direct" || s == "proxy" {
			return s, nil
		}
	case "proxyHost":
		if proxyHostPattern.MatchString(s) {
			return s, nil
		}
	case "preset":
		if s == "landscape" || s == "portrait" || s == "custom" {
			return s, nil
		}
	case "obsPath":
		if isString && utf8.ValidString(s) && obsPathPattern.MatchString(s) && strings.IndexFunc(s, unicode.IsControl) < 0 {
			return s, nil
		}
	case "port", "proxyPort", "delay":
		var n float64
		switch v := value.(type) {
		case int:
			n = float64(v)
		case float64:
			n = v
		case json.Number:
			if key != "delay" {
				if _, err := v.Int64(); err != nil {
					return nil, errSettingsFormat
				}
			}
			var err error
			n, err = v.Float64()
			if err != nil {
				return nil, errSettingsFormat
			}
		default:
			return nil, errSettingsFormat
		}
		if key == "delay" {
			if n >= 0 && n <= 30 {
				return n, nil
			}
		} else if n >= 1 && n <= 65535 && n == float64(int(n)) && (key != "port" || n >= 1024) {
			return int(n), nil
		}
	}
	return nil, fmt.Errorf("设置项 %s 无效", key)
}

// SaveSettings applies a partial patch, or restores the last pre-save document
// when restore is true. Both require the revision returned by ReadSettings.
// A complete editor view is also accepted; metadata is never written to JSON.
func SaveSettings(root string, values map[string]any, revision string, restore bool) (map[string]any, error) {
	return saveSettings(root, revision, restore, func(r *os.Root, doc, view map[string]any) (bool, error) {
		return patchSettings(r, doc, view, values)
	})
}

// Both editors share the lock, revision check, backup and atomic replacement,
// but each supplies its own whitelist for editing the private document.
func saveSettings(root, revision string, restore bool, patch func(*os.Root, map[string]any, map[string]any) (bool, error)) (map[string]any, error) {
	if revision == "" {
		return nil, errSettingsConflict
	}
	r, err := os.OpenRoot(root)
	if err != nil {
		return nil, errSettingsRead
	}
	defer r.Close()
	if err := r.MkdirAll(runtimeDir, 0700); err != nil {
		return nil, errSettingsWrite
	}
	// Serialize participating writers across processes, not just goroutines.
	if err := r.Mkdir(settingsLock, 0700); err != nil {
		if errors.Is(err, os.ErrExist) {
			return nil, errSettingsConflict
		}
		return nil, errSettingsWrite
	}
	defer r.Remove(settingsLock)
	raw, doc, view, err := loadSettings(r)
	if err != nil {
		return nil, err
	}
	if revision != view["revision"] {
		return nil, errSettingsConflict
	}

	var next []byte
	if restore {
		next, err = readOptional(r, backupFile)
		if err != nil || next == nil {
			return nil, errors.New("没有可读取的设置备份")
		}
		doc, err = decodeSettings(next)
		if err != nil {
			return nil, errors.New("设置备份格式错误")
		}
	} else {
		changed, err := patch(r, doc, view)
		if err != nil {
			return nil, err
		}
		if !changed {
			return view, nil
		}
		next, err = json.MarshalIndent(doc, "", "  ")
		if err != nil {
			return nil, errSettingsFormat
		}
		next = append(next, '\n')
	}
	result, err := settingsView(doc)
	if err != nil {
		return nil, err
	}
	if !restore && raw != nil {
		if err := replaceSettings(r, backupFile, raw, nil); err != nil {
			return nil, err
		}
		view["hasBackup"] = true
	}
	if err := replaceSettings(r, launcherFile, next, raw); err != nil {
		return nil, err
	}
	result["revision"] = fmt.Sprintf("%x", sha256.Sum256(next))
	result["hasBackup"] = view["hasBackup"]
	return result, nil
}

func patchSettings(r *os.Root, doc, view, values map[string]any) (bool, error) {
	for key := range values {
		if _, known := view[key]; !known {
			return false, errors.New("包含不支持的设置项")
		}
	}
	_, fullView := values["revision"]
	changed, networkChanged := false, false
	for _, f := range editorFields {
		value, present := values[f.key]
		if !present {
			continue
		}
		value, err := editorValue(f.key, value)
		if err != nil {
			return false, err
		}
		section, _ := doc[f.section].(map[string]any)
		if value == view[f.key] && (fullView || section[f.name] != nil) {
			continue // Preserve legacy names, and don't write inferred defaults on round-trip.
		}
		if section == nil {
			section = make(map[string]any)
			doc[f.section] = section
		}
		section[f.name] = value
		changed = true
		if f.section == "network" {
			networkChanged = true
		}
	}
	// Unlike Python, Load needs an explicit host and port in proxy mode.
	network, _ := doc["network"].(map[string]any)
	if networkChanged && network["mode"] == "proxy" {
		if network["host"] == nil {
			network["host"] = view["proxyHost"]
		}
		if network["port"] == nil {
			network["port"] = view["proxyPort"]
		}
	}
	updated, err := settingsView(doc)
	if err != nil {
		return false, err
	}
	if updated["preset"] != view["preset"] {
		return true, switchLayout(r, doc["obs"].(map[string]any), view["preset"] == "custom")
	}
	return changed, nil
}

// Explicit rectangles override presets in both hosts. Keep custom coordinates
// separate from the rolling backup so later saves cannot erase them.
func switchLayout(r *os.Root, obs map[string]any, wasCustom bool) error {
	if obs["preset"] == "custom" {
		raw, err := readOptional(r, layoutFile)
		if err != nil || raw == nil {
			return err // No saved layout: retain any current coordinates.
		}
		layout, err := decodeSettings(raw)
		if err != nil {
			return err
		}
		for _, key := range layoutKeys {
			delete(obs, key)
			if coords, present := layout[key]; present {
				obs[key] = coords
			}
		}
		return nil
	}
	layout := map[string]any{}
	for _, key := range layoutKeys {
		if coords, present := obs[key]; present {
			layout[key] = coords
			delete(obs, key)
		}
	}
	if wasCustom && len(layout) != 0 {
		raw, err := json.Marshal(layout)
		if err != nil {
			return errSettingsFormat
		}
		return replaceSettings(r, layoutFile, raw, nil)
	}
	return nil
}

// Stage in the target directory, flush, close, and replace without unlinking the
// destination. Recheck raw bytes just before committing for non-locking editors.
func replaceSettings(r *os.Root, name string, data, previous []byte) error {
	tmp := name + "." + rand.Text() + ".tmp"
	f, err := r.OpenFile(tmp, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return errSettingsWrite
	}
	defer r.Remove(tmp)
	if _, err = f.Write(data); err == nil {
		err = f.Sync()
	}
	if closeErr := f.Close(); err != nil || closeErr != nil {
		return errSettingsWrite
	}
	if name == launcherFile {
		current, err := readOptional(r, name)
		if err != nil || !bytes.Equal(previous, current) || (previous == nil) != (current == nil) {
			return errSettingsConflict
		}
	}
	if err := r.Rename(tmp, name); err != nil {
		return errSettingsWrite
	}
	return nil
}

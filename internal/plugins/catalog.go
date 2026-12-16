package plugins

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"unicode/utf8"
)

const (
	// LiveGoID identifies the desktop-only relay adapter.
	LiveGoID = "livego"

	builtinBase = "plugins/builtin"
	goBase      = "plugins/go"
)

var builtins = map[string]string{
	LiveGoID:         "relay",
	"break-reminder": "python", "chat-milestones": "python", "hourly-chime": "python",
	"keyword-checkin": "python", "stream-welcome": "python",
	"game-ats": "game", "game-ets2": "game", "game-minecraft": "game",
	"persona-deepsea": "persona", "persona-tsundere": "persona",
	"startup-live-preview": "startup", "startup-preview": "startup", "startup-radio": "startup",
	"theme-dark": "theme", "theme-default": "theme", "theme-forest": "theme", "theme-high-contrast": "theme",
}

// BuiltinDir returns a slash-separated, project-relative directory only for
// allowlisted IDs. Go-only adapters stay outside the Python catalog.
func BuiltinDir(id string) (string, bool) {
	if _, ok := builtins[id]; !ok {
		return "", false
	}
	if id == LiveGoID {
		return goBase + "/" + id, true
	}
	return builtinBase + "/" + id, true
}

type object = map[string]any

type plugin struct {
	name, kind, version string
	err                 error
	persona             string
	data                object
	pkg                 *Package
}

// All paths are fixed by this package, never constructed from manifest values.
func directory(root *os.Root, path string, create bool) error {
	dir := ""
	for _, part := range strings.Split(path, "/") {
		dir = filepath.Join(dir, part)
		info, err := root.Lstat(dir)
		if create && errors.Is(err, os.ErrNotExist) {
			err = root.Mkdir(dir, 0700)
			if err == nil {
				continue
			}
		}
		if err != nil {
			return err
		}
		if !info.IsDir() {
			return errors.New("不是普通目录")
		}
	}
	return nil
}

func readFile(root *os.Root, path string) ([]byte, error) {
	info, err := root.Lstat(path)
	if err != nil {
		return nil, err
	}
	if !info.Mode().IsRegular() {
		return nil, errors.New("不是普通文件")
	}
	f, err := root.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	data, err := io.ReadAll(io.LimitReader(f, 32769))
	if err != nil || len(data) > 32768 || !utf8.Valid(data) {
		return nil, errors.New("文件不可读、超过 32 KiB 或非 UTF-8")
	}
	return data, nil
}

// UseNumber distinguishes schema 1 from 1.0. Reject duplicate keys at any depth
// instead of letting encoding/json silently replace an earlier value.
func parse(data []byte) (object, error) { return parseDocument(data, 5) }

func parseDocument(data []byte, maxDepth int) (object, error) {
	invalid := errors.New("JSON 无效或字段重复")
	if !json.Valid(data) {
		return nil, invalid
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	var value func(int) (any, error)
	value = func(depth int) (any, error) {
		if depth > maxDepth {
			return nil, invalid
		}
		token, err := d.Token()
		switch token {
		case json.Delim('{'):
			v := object{}
			for d.More() {
				k, _ := d.Token()
				key := k.(string) // json.Valid checked the grammar.
				if _, exists := v[key]; exists {
					return nil, invalid
				}
				v[key], err = value(depth + 1)
				if err != nil {
					return nil, err
				}
			}
			_, err = d.Token()
			return v, err
		case json.Delim('['):
			var a []any
			for d.More() {
				x, err := value(depth + 1)
				if err != nil {
					return nil, err
				}
				a = append(a, x)
			}
			_, err = d.Token()
			return a, err
		}
		return token, err
	}
	v, err := value(0)
	if obj, ok := v.(object); ok && err == nil {
		return obj, nil
	}
	return nil, invalid
}

var version = regexp.MustCompile(`^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-((?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*))*))?(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$`)

func (p *plugin) validate(root *os.Root, dir, id string) error {
	data, err := readFile(root, filepath.Join(dir, "plugin.json"))
	if err != nil {
		return errors.New("无法读取内置清单")
	}
	m, err := parse(data)
	if err != nil {
		return err
	}
	name, _ := m["name"].(string)
	p.version, _ = m["version"].(string)
	if m["id"] != id || m["type"] != p.kind || m["apiVersion"] != json.Number("1") ||
		strings.TrimSpace(name) == "" || !version.MatchString(p.version) {
		return errors.New("清单标识、类型、名称或版本无效")
	}
	p.name = name
	if id == LiveGoID {
		// Metadata only: the adapter has no entry, payload or configurable paths.
		description, _ := m["description"].(string)
		if len(m) != 8 || name != "LiveGo 本机中转" || p.version != "1.0.0" ||
			m["author"] != "cv-superding" || m["license"] != "MIT" || strings.TrimSpace(description) == "" {
			return errors.New("LiveGo 适配器清单无效")
		}
		return nil
	}
	for k := range m {
		switch k {
		case "id", "name", "type", "version", "apiVersion", "author", "description", "license", "homepage", "repository", "tags", "readmeFile", "icon":
			continue
		case "entry":
			if p.kind == "python" || p.kind == "game" {
				continue
			}
		case "permissions":
			if p.kind == "python" {
				continue
			}
		case "game":
			if p.kind == "game" {
				continue
			}
		case "file":
			if p.kind != "python" && p.kind != "game" {
				continue
			}
		}
		return errors.New("清单含不支持的字段")
	}
	if p.kind == "python" || p.kind == "game" {
		// Only verify the packaged entry exists. Never open or execute it.
		entry, err := root.Lstat(filepath.Join(dir, "plugin.py"))
		if m["entry"] != "plugin.py" || err != nil || !entry.Mode().IsRegular() {
			return errors.New("内置入口无效")
		}
		if p.kind == "python" {
			permissions, _ := m["permissions"].([]any)
			if len(permissions) != 1 || permissions[0] != "speak" {
				return errors.New("互动插件仅允许 speak")
			}
			return nil
		}
		g, _ := m["game"].(object)
		caps, ok := g["capabilities"].([]any)
		url := "http://127.0.0.1:25555"
		if id == "game-minecraft" {
			url = "http://127.0.0.1:25565"
		}
		if g["kind"] != strings.TrimPrefix(id, "game-") || g["name"] != name || g["defaultBaseUrl"] != url || !ok || len(caps) != 0 {
			return errors.New("内置游戏声明无效")
		}
		return nil
	}
	file := p.kind + ".json"
	if p.kind == "persona" {
		file = "persona.md"
	}
	if m["file"] != file {
		return errors.New("插件文件名无效")
	}
	data, err = readFile(root, filepath.Join(dir, file))
	if err != nil {
		return errors.New("插件数据文件不可用")
	}
	if p.kind == "persona" {
		text := []rune(strings.TrimSpace(strings.TrimPrefix(string(data), "\ufeff")))
		if len(text) == 0 {
			return errors.New("人设内容为空")
		}
		p.persona = string(text[:min(len(text), 8000)])
		return nil
	}
	p.data, err = parse(data)
	if err != nil {
		return err
	}
	return validateData(p.kind, p.data)
}

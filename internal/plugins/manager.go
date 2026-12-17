// Package plugins manages built-in and dynamically installed packages. Callers serialize Manager calls.
package plugins

import (
	"crypto/ed25519"
	"errors"
	"maps"
	"os"
	"path/filepath"
	"slices"
)

type Manager struct {
	root       string
	catalog    map[string]*plugin
	installed  map[string]bool // presence means installed, value means enabled
	snapshot   string
	hooks      hooks
	packages   map[string]PackageRecord
	revision   uint64
	source     string
	candidates map[string]Candidate
	trusted    map[string]map[string]ed25519.PublicKey
}

// Load uses the project root, not the Python installed tree or catalog.
func Load(root string) (*Manager, error) {
	root, err := filepath.Abs(root)
	if err != nil {
		return nil, err
	}
	r, err := os.OpenRoot(root)
	if err != nil {
		return nil, err
	}
	defer r.Close()
	m := &Manager{root: root, catalog: make(map[string]*plugin), installed: make(map[string]bool), packages: make(map[string]PackageRecord)}
	if err := m.loadState(r); err != nil {
		return nil, err
	}
	for _, base := range []string{builtinBase, goBase} {
		if err := directory(r, base, false); err != nil && !errors.Is(err, os.ErrNotExist) {
			return nil, err
		}
	}
	for id, kind := range builtins {
		dir, _ := BuiltinDir(id)
		info, err := r.Lstat(dir)
		if _, installed := m.installed[id]; !installed && errors.Is(err, os.ErrNotExist) {
			continue
		}
		p := &plugin{name: id, kind: kind}
		if err != nil || !info.IsDir() {
			p.err = errors.New("插件目录无效")
		} else {
			p.err = p.validate(r, dir, id)
		}
		m.catalog[id] = p
	}
	m.discover(r)
	return m, nil
}

func (m *Manager) List() []map[string]any {
	items := make([]map[string]any, 0, len(m.catalog))
	for _, id := range slices.Sorted(maps.Keys(m.catalog)) {
		p := m.catalog[id]
		_, installed := m.installed[id]
		item := object{"id": id, "name": p.name, "type": p.kind, "version": p.version,
			"installed": installed, "enabled": m.Enabled(id)}
		for key, value := range m.Metadata(id) {
			item[key] = value
		}
		if p.err != nil {
			item["error"] = p.err.Error()
		}
		items = append(items, item)
	}
	return items
}

func exclusive(kind string) bool {
	return kind == "theme" || kind == "persona" || kind == "startup"
}

// Action changes only the Go record. Installation alone never enables a plugin.
func (m *Manager) Action(id, action string) error {
	p := m.catalog[id]
	if p == nil {
		return errors.New("未知内置插件")
	}
	if (action == "install" || action == "enable") && p.err != nil {
		return p.err
	}
	next := maps.Clone(m.installed)
	_, installed := next[id]
	switch action {
	case "install":
		if !installed {
			next[id] = false
		}
	case "enable":
		if !installed {
			return errors.New("请先安装插件")
		}
		if p.pkg != nil && p.pkg.Manifest.GoRuntime != nil && !m.authorized(id) {
			return errors.New("请先核对当前包摘要并授权")
		}
		if exclusive(p.kind) {
			for other := range next {
				if candidate := m.catalog[other]; candidate != nil && candidate.kind == p.kind {
					next[other] = false
				}
			}
		}
		next[id] = true
	case "disable":
		if installed {
			next[id] = false
		}
	case "remove":
		delete(next, id)
	default:
		return errors.New("不支持的插件操作")
	}
	if maps.Equal(m.installed, next) {
		return nil
	}
	if err := m.save(next); err != nil {
		return err
	}
	m.installed = next
	if action == "remove" {
		if _, builtin := builtins[id]; !builtin {
			delete(m.catalog, id)
		}
	}
	if id == "chat-milestones" && !next[id] {
		m.hooks.chat = milestones{}
	}
	return nil
}

func (m *Manager) Enabled(id string) bool {
	p := m.catalog[id]
	return p != nil && p.err == nil && m.installed[id] &&
		(p.pkg == nil || p.pkg.Manifest.GoRuntime == nil || m.authorized(id))
}

func (m *Manager) selected(kind string) *plugin {
	for id, p := range m.catalog {
		if p.kind == kind && m.Enabled(id) {
			return p
		}
	}
	return nil
}

func (m *Manager) Persona() string {
	if p := m.selected("persona"); p != nil {
		return p.persona
	}
	return ""
}

// Theme returns {schema: 1, tokens: map[string]any} or nil.
func (m *Manager) Theme() map[string]any {
	if p := m.selected("theme"); p != nil {
		return object{"schema": 1, "tokens": maps.Clone(p.data["tokens"].(object))}
	}
	return nil
}

// Preset returns {schema: 1, hostMode: string, openObs: bool, openPreview: bool} or nil.
func (m *Manager) Preset() map[string]any {
	if p := m.selected("startup"); p != nil {
		return maps.Clone(p.data)
	}
	return nil
}

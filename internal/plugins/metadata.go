package plugins

import (
	"crypto/ed25519"
	"encoding/json"
	"errors"
	"maps"
	"slices"
	"strings"
)

func (m *Manager) IsDynamic(id string) bool { _, ok := m.packages[id]; return ok }

func (m *Manager) gameKindConflict(id string, pkg *Package) error {
	if pkg.Manifest.GoRuntime == nil || pkg.Manifest.GoRuntime.Role != "game" {
		return nil
	}
	kind, _ := pkg.Manifest.Game["kind"].(string)
	for _, reserved := range []string{"ats", "ets2", "minecraft"} {
		if kind == reserved {
			return errors.New("游戏 kind 已由内置适配器保留")
		}
	}
	for other, p := range m.catalog {
		if other != id && p.pkg != nil && p.pkg.Manifest.Game["kind"] == kind {
			return errors.New("游戏 kind 与已安装插件冲突")
		}
	}
	return nil
}

func (m *Manager) GameProvider(kind string) (string, bool) {
	for _, row := range m.List() {
		if row["installed"] != true || row["enabled"] != true {
			continue
		}
		g, _ := row["game"].(map[string]any)
		if g["kind"] == kind {
			return row["id"].(string), true
		}
	}
	return "", false
}

// Metadata contains only display data and plugin-owned settings, never host
// config, environment or private state. Render README as text, never HTML.
func (m *Manager) Metadata(id string) map[string]any {
	p := m.catalog[id]
	if p == nil {
		return nil
	}
	rec, dynamic := m.packages[id]
	row := object{"builtin": !dynamic, "source": "builtin", "compatible": p.err == nil, "compatibilityReason": "", "updateAvailable": false, "rollbackAvailable": false, "apiVersion": 1, "permissions": []string{}, "requirements": []string{}}
	if p.err != nil {
		row["compatibilityReason"] = p.err.Error()
	}
	if dynamic {
		row["source"], row["sha256"], row["rollbackAvailable"] = rec.Current.Source, rec.Current.SHA256, rec.Previous != nil
		row["grants"], row["config"] = slices.Clone(rec.Grants), cloneObject(rec.Config)
		row["failedVersion"], row["healthySHA256"] = rec.FailedVersion, rec.HealthySHA256
		row["needsAuthorization"] = p.pkg != nil && p.pkg.Manifest.GoRuntime != nil && !m.authorized(id)
		if p.pkg != nil {
			v := p.pkg.Manifest
			row["author"], row["description"], row["license"], row["readme"] = v.Author, v.Description, v.License, string(p.pkg.Files[v.ReadmeFile])
			row["configSchema"] = cloneObject(v.ConfigSchema)
			if v.GoRuntime != nil {
				r := *v.GoRuntime
				row["goRuntime"], row["permissions"] = r, slices.Clone(r.Capabilities)
			}
			if v.Game != nil {
				row["game"] = cloneObject(v.Game)
			}
		}
	} else if p.kind == "game" {
		row["game"] = object{"kind": strings.TrimPrefix(id, "game-"), "name": p.name, "pluginId": id}
	}
	if c, ok := m.candidates[id]; ok {
		row["candidateVersion"] = c.Version
		row["updateAvailable"] = dynamic && c.Source == rec.Current.Source && compareVersion(c.Version, rec.Current.Version) > 0
	}
	return row
}

func cloneTrust(input map[string]map[string]ed25519.PublicKey) map[string]map[string]ed25519.PublicKey {
	out := map[string]map[string]ed25519.PublicKey{}
	for source, keys := range input {
		out[source] = map[string]ed25519.PublicKey{}
		for id, key := range keys {
			out[source][id] = slices.Clone(key)
		}
	}
	return out
}

// CopyMarketFrom shares only the Browse cache. Source and trusted keys are
// loaded from the persisted state and must not be replaced by an isolated
// manager's stale view after a concurrent commit.
func (m *Manager) CopyMarketFrom(other *Manager) {
	m.candidates = maps.Clone(other.candidates)
}

func candidateCompatible(c Candidate) bool {
	switch c.Type {
	case "persona", "theme", "startup":
		return c.GoRuntime == nil
	case "wasm", "python", "game":
		return c.GoRuntime != nil && c.GoRuntime.Engine == "wasi" && c.GoRuntime.ABI == 1 && c.GoRuntime.API == 1
	}
	return false
}

func (m *Manager) MarketRows() []map[string]any {
	rows := m.List()
	known := map[string]bool{}
	for _, row := range rows {
		known[row["id"].(string)] = true
	}
	for _, id := range slices.Sorted(maps.Keys(m.candidates)) {
		c := m.candidates[id]
		if known[id] {
			continue
		}
		compatible := candidateCompatible(c)
		r := object{"id": c.ID, "name": c.Name, "version": c.Version, "type": c.Type, "apiVersion": c.APIVersion, "source": c.Source, "sha256": c.SHA256, "installed": false, "enabled": false, "builtin": false, "compatible": compatible, "installedCompatible": false, "updateAvailable": false, "rollbackAvailable": false, "runtimeStatus": "not-installed", "permissions": []string{}, "requirements": []string{}, "signatureStatus": "unsigned"}
		if !compatible {
			r["compatibilityReason"] = "当前 Go 宿主需要兼容的 WASM 入口或数据包"
		}
		if c.GoRuntime != nil {
			r["goRuntime"], r["permissions"] = *c.GoRuntime, slices.Clone(c.GoRuntime.Capabilities)
		}
		if c.Signature != "" {
			r["signatureStatus"] = "unverified"
			if m.verifySignature(c) == nil {
				r["signatureStatus"] = "verified"
			}
		}
		rows = append(rows, r)
	}
	return rows
}

func (m *Manager) Source() string          { return m.source }
func (m *Manager) SetSource(source string) { m.source = source }

func (m *Manager) ConfigView(id string) json.RawMessage {
	b, _ := json.Marshal(m.Metadata(id))
	return b
}

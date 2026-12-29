package plugins

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"slices"
	"strings"
	"unicode/utf8"
)

// Descriptor is an immutable runtime snapshot. Only enabled, authorized modules
// are returned. Neither the guest nor the actor receives private host settings.
type Descriptor struct {
	ID, Version, SHA256 string
	Runtime             RuntimeSpec
	WASM                []byte
	Config              object
	Game                object
}

func cloneObject(v object) object {
	if v == nil {
		return object{}
	}
	data, _ := json.Marshal(v)
	var out object
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.UseNumber()
	_ = decoder.Decode(&out)
	return out
}

func (m *Manager) authorized(id string) bool {
	p, rec := m.catalog[id], m.packages[id]
	return p != nil && p.err == nil && p.pkg != nil && p.pkg.Manifest.GoRuntime != nil &&
		rec.ApprovedSHA256 == rec.Current.SHA256 && granted(rec.Grants, p.pkg.Manifest.GoRuntime.Capabilities)
}

func (m *Manager) Descriptors() []Descriptor {
	var out []Descriptor
	for _, id := range slices.Sorted(maps.Keys(m.packages)) {
		p := m.catalog[id]
		if !m.Enabled(id) || !m.authorized(id) {
			continue
		}
		rec := m.packages[id]
		v := p.pkg.Manifest
		r := *v.GoRuntime
		r.Events, r.Capabilities = slices.Clone(r.Events), slices.Clone(r.Capabilities)
		out = append(out, Descriptor{ID: id, Version: v.Version, SHA256: rec.Current.SHA256, Runtime: r,
			WASM: bytes.Clone(p.pkg.Files[r.Entry]), Config: cloneObject(rec.Config), Game: cloneObject(v.Game)})
	}
	return out
}

// Authorize requires the exact digest currently shown to the user. Granting
// capabilities does not enable or execute a package.
func (m *Manager) Authorize(id, hash string, grants []string) error {
	p := m.catalog[id]
	rec, ok := m.packages[id]
	if !ok || p == nil || p.err != nil || p.pkg == nil || p.pkg.Manifest.GoRuntime == nil || hash != rec.Current.SHA256 {
		return errors.New("插件版本已变化，请重新检查权限")
	}
	required := p.pkg.Manifest.GoRuntime.Capabilities
	if len(grants) != len(required) || !granted(grants, required) || !granted(required, grants) {
		return errors.New("请明确同意当前包声明的全部权限，或保持停用")
	}
	rec.Grants = slices.Clone(grants)
	rec.ApprovedSHA256 = hash
	next := maps.Clone(m.packages)
	next[id] = rec
	if err := m.commit(m.installed, next); err != nil {
		return err
	}
	m.packages = next
	return nil
}

func (m *Manager) SaveConfig(id string, values object) error {
	p := m.catalog[id]
	rec, ok := m.packages[id]
	if !ok || p == nil || p.pkg == nil {
		return errors.New("插件未安装")
	}
	config, err := validateConfig(p.pkg.Manifest.ConfigSchema, values)
	if err != nil {
		return err
	}
	rec.Config = config
	next := maps.Clone(m.packages)
	next[id] = rec
	if err := m.commit(m.installed, next); err != nil {
		return err
	}
	m.packages = next
	return nil
}

func (m *Manager) GetKV(id, key string) json.RawMessage {
	rec := m.packages[id]
	if !slices.Contains(rec.Grants, "kv") || rec.KV[key] == nil {
		return json.RawMessage("null")
	}
	b, _ := json.Marshal(rec.KV[key])
	return b
}

func (m *Manager) PutKV(id, key string, value json.RawMessage) error {
	rec, ok := m.packages[id]
	if !ok || !m.Enabled(id) || !slices.Contains(rec.Grants, "kv") || !validID(key) || len(value) > 4096 || !json.Valid(value) {
		return errors.New("插件数据键、权限或大小无效")
	}
	var v any
	decoder := json.NewDecoder(bytes.NewReader(value))
	decoder.UseNumber()
	if err := decoder.Decode(&v); err != nil {
		return err
	}
	rec.KV = cloneObject(rec.KV)
	if v == nil {
		delete(rec.KV, key)
	} else {
		rec.KV[key] = v
	}
	b, _ := json.Marshal(rec.KV)
	if len(rec.KV) > 64 || len(b) > 16384 {
		return errors.New("插件独立存储超过限额")
	}
	next := maps.Clone(m.packages)
	next[id] = rec
	if err := m.commit(m.installed, next); err != nil {
		return err
	}
	m.packages = next
	return nil
}

// Configuration is a deliberately small typed form, never arbitrary JSON Schema
// references, HTML, file selectors or executable expressions.
func validateConfig(schema, values object) (object, error) {
	if len(schema) > 16 || len(values) > 16 {
		return nil, errors.New("插件设置项超限")
	}
	out := object{}
	for key := range values {
		if _, ok := schema[key]; !ok {
			return nil, errors.New("未知插件设置项")
		}
	}
	for key, raw := range schema {
		rule, ok := raw.(map[string]any)
		if !validID(key) || !ok {
			return nil, errors.New("插件设置 schema 无效")
		}
		for k := range rule {
			if !slices.Contains([]string{"type", "default", "label", "description", "minimum", "maximum", "maxLength", "enum"}, k) {
				return nil, errors.New("插件设置含未知约束")
			}
		}
		v, exists := values[key]
		if !exists {
			v = rule["default"]
		}
		valid := false
		switch rule["type"] {
		case "string":
			s, ok := v.(string)
			valid = ok && utf8.ValidString(s) && len(s) <= 512 && !strings.ContainsRune(s, 0)
			if max, ok := number(rule["maxLength"]); ok {
				valid = valid && float64(utf8.RuneCountInString(s)) <= max && max >= 0 && max <= 512
			}
		case "boolean":
			_, valid = v.(bool)
		case "integer":
			n, ok := number(v)
			valid = ok && n == float64(int64(n)) && n >= -1e9 && n <= 1e9
			if min, ok := number(rule["minimum"]); ok {
				valid = valid && n >= min
			}
			if max, ok := number(rule["maximum"]); ok {
				valid = valid && n <= max
			}
		}
		if choices, ok := rule["enum"].([]any); ok {
			if len(choices) == 0 || len(choices) > 20 {
				return nil, errors.New("插件选项列表无效")
			}
			found := false
			for _, choice := range choices {
				a, _ := json.Marshal(choice)
				b, _ := json.Marshal(v)
				found = found || bytes.Equal(a, b)
			}
			valid = valid && found
		}
		if !valid {
			return nil, fmt.Errorf("插件设置 %s 不符合约束", key)
		}
		out[key] = v
	}
	encoded, _ := json.Marshal(out)
	if len(encoded) > 8192 {
		return nil, errors.New("插件配置超过限额")
	}
	return cloneObject(out), nil
}

func number(v any) (float64, bool) {
	switch n := v.(type) {
	case float64:
		return n, true
	case json.Number:
		f, e := n.Float64()
		return f, e == nil
	case int:
		return float64(n), true
	case int64:
		return float64(n), true
	}
	return 0, false
}

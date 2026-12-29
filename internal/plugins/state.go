package plugins

import (
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"maps"
	"os"
	"path/filepath"
	"strings"
)

const (
	runtimeDir = "dafeiyu-vtuber/runtime"
	statePath  = runtimeDir + "/go-plugins.json"
)

func readState(r *os.Root) (string, error) {
	if err := directory(r, runtimeDir, false); err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return "", nil
		}
		return "", err
	}
	data, err := binaryFile(r, statePath, 1<<20)
	if errors.Is(err, os.ErrNotExist) {
		return "", nil
	}
	if err != nil || len(data) == 0 {
		return "", errors.New("Go 插件记录为空或不可读")
	}
	return string(data), nil
}

func (m *Manager) loadState(r *os.Root) error {
	snapshot, err := readState(r)
	if err != nil || snapshot == "" {
		return err
	}
	invalid := errors.New("Go 插件记录损坏或版本不兼容，未覆盖原文件")
	v, err := parseDocument([]byte(snapshot), 12)
	installed, ok := v["installed"].(object)
	schema := v["schema"]
	if err != nil || !ok || schema != json.Number("1") && schema != json.Number("2") {
		return invalid
	}
	if schema == json.Number("1") && len(v) != 2 || schema == json.Number("2") && (len(v) < 4 || len(v) > 5) {
		return invalid
	}
	active := map[string]bool{}
	for id, value := range installed {
		on, ok := value.(bool)
		kind := builtins[id]
		if !validID(id) || !ok || on && exclusive(kind) && active[kind] {
			return invalid
		}
		m.installed[id] = on
		if on {
			active[kind] = true
		}
	}
	if schema == json.Number("2") {
		var state struct {
			Revision uint64                   `json:"revision"`
			Packages map[string]PackageRecord `json:"packages"`
			Market   *struct {
				Source string                                  `json:"source"`
				Keys   map[string]map[string]ed25519.PublicKey `json:"keys"`
			} `json:"market"`
		}
		decoder := json.NewDecoder(strings.NewReader(snapshot))
		decoder.UseNumber()
		if decoder.Decode(&state) != nil || state.Packages == nil {
			return invalid
		}
		for id, rec := range state.Packages {
			if !validID(id) || id != rec.Current.ID || !digest.MatchString(rec.Current.SHA256) || !version.MatchString(rec.Current.Version) || rec.Current.Source == "" {
				return invalid
			}
			if rec.Previous != nil && (rec.Previous.ID != id || rec.Previous.Source != rec.Current.Source || !digest.MatchString(rec.Previous.SHA256) || !version.MatchString(rec.Previous.Version)) {
				return invalid
			}
		}
		for key := range v {
			if key != "schema" && key != "installed" && key != "revision" && key != "packages" && key != "market" {
				return invalid
			}
		}
		if len(state.Packages) > 128 {
			return invalid
		}
		if state.Market != nil {
			market := state.Market
			if len(market.Source) > 2048 || len(market.Keys) > 32 {
				return invalid
			}
			if market.Source != "" && !filepath.IsAbs(market.Source) {
				if _, e := remoteURL(market.Source); e != nil {
					return invalid
				}
			}
			for source, keys := range market.Keys {
				if len(source) > 2048 || len(keys) > 16 {
					return invalid
				}
				for id, key := range keys {
					if !validID(id) || len(key) != ed25519.PublicKeySize {
						return invalid
					}
				}
			}
			m.source, m.trusted = market.Source, market.Keys
		}
		m.packages, m.revision = state.Packages, state.Revision
	}
	m.snapshot = snapshot
	return nil
}

func (m *Manager) save(next map[string]bool) error {
	packages := maps.Clone(m.packages)
	for id := range packages {
		if _, ok := next[id]; !ok {
			delete(packages, id)
		}
	}
	if err := m.commit(next, packages); err != nil {
		return err
	}
	m.packages = packages
	return nil
}

func (m *Manager) commit(next map[string]bool, packages map[string]PackageRecord) error {
	r, err := os.OpenRoot(m.root)
	if err != nil {
		return err
	}
	defer r.Close()
	if err := directory(r, runtimeDir, true); err != nil {
		return err
	}
	// Participating writers use an OS-released lock: a named mutex on Windows
	// and flock on Unix. Process death cannot leave a permanently held lock.
	unlock, err := lockState(r)
	if err != nil {
		return err
	}
	defer unlock()
	current, err := readState(r)
	if err != nil || current != m.snapshot {
		return errors.New("Go 插件记录不可读或已更改，请重新加载")
	}
	doc := object{"schema": 1, "installed": next}
	if len(packages) > 0 || m.revision > 0 || m.source != "" || len(m.trusted) > 0 {
		doc = object{"schema": 2, "revision": m.revision + 1, "installed": next, "packages": packages, "market": object{"source": m.source, "keys": m.trusted}}
	}
	data, err := json.Marshal(doc)
	if err != nil {
		return err
	}
	if len(data) > 1<<20 || len(next) > 256 || len(packages) > 128 {
		return errors.New("插件状态数量或大小超过限额")
	}
	if _, err := parseDocument(data, 12); err != nil {
		return errors.New("插件状态数据层级无效")
	}
	tmp := statePath + "." + rand.Text() + ".tmp"
	f, err := r.OpenFile(tmp, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return err
	}
	defer r.Remove(tmp)
	_, err = f.Write(data)
	if err == nil {
		err = f.Sync()
	}
	if e := f.Close(); err == nil {
		err = e
	}
	if err != nil {
		return err
	}
	if err := r.Rename(tmp, statePath); err != nil {
		return err
	}
	m.snapshot = string(data)
	if doc["schema"] == 2 {
		m.revision++
	}
	return nil
}

func (m *Manager) Revision() string {
	sum := sha256.Sum256([]byte(m.snapshot))
	return hex.EncodeToString(sum[:])
}

// Refresh detects external commits without losing legacy in-memory cooldowns.
func (m *Manager) Refresh() (bool, error) {
	r, err := os.OpenRoot(m.root)
	if err != nil {
		return false, err
	}
	defer r.Close()
	snapshot, err := readState(r)
	if err != nil || snapshot == m.snapshot {
		return false, err
	}
	next, err := Load(m.root)
	if err != nil {
		return false, err
	}
	next.hooks = m.hooks
	if next.source == m.source {
		next.candidates = m.candidates
	}
	*m = *next
	return true, nil
}

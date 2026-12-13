package plugins

import (
	"crypto/rand"
	"encoding/json"
	"errors"
	"os"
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
	data, err := readFile(r, statePath)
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
	v, err := parse([]byte(snapshot))
	installed, ok := v["installed"].(object)
	if err != nil || len(v) != 2 || v["schema"] != json.Number("1") || !ok {
		return invalid
	}
	active := map[string]bool{}
	for id, value := range installed {
		kind := builtins[id]
		on, ok := value.(bool)
		if kind == "" || !ok || on && exclusive(kind) && active[kind] {
			return invalid
		}
		m.installed[id] = on
		if on {
			active[kind] = true
		}
	}
	m.snapshot = snapshot
	return nil
}

func (m *Manager) save(next map[string]bool) error {
	r, err := os.OpenRoot(m.root)
	if err != nil {
		return err
	}
	defer r.Close()
	if err := directory(r, runtimeDir, true); err != nil {
		return err
	}
	data, err := json.Marshal(object{"schema": 1, "installed": next})
	if err != nil {
		return err
	}
	tmp := statePath + "." + rand.Text() + ".tmp"
	f, err := r.OpenFile(tmp, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return err
	}
	defer r.Remove(tmp)
	if _, err = f.Write(data); err == nil {
		err = f.Sync()
	}
	if closeErr := f.Close(); err == nil {
		err = closeErr
	}
	if err != nil {
		return err
	}
	// Do not replace a damaged or externally changed record, even after Load.
	current, err := readState(r)
	if err != nil || current != m.snapshot {
		return errors.New("Go 插件记录不可读或已更改，请重新加载")
	}
	if err := r.Rename(tmp, statePath); err != nil {
		return err
	}
	m.snapshot = string(data)
	return nil
}

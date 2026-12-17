package plugins

import (
	"errors"
	"maps"
)

// MarkHealthy records successful initialization for exactly this immutable package.
func (m *Manager) MarkHealthy(id, hash string) error {
	rec, ok := m.packages[id]
	if !ok || rec.Current.SHA256 != hash || !m.Enabled(id) {
		return errors.New("插件激活已变化")
	}
	if rec.HealthySHA256 == hash {
		return nil
	}
	rec.HealthySHA256 = hash
	next := maps.Clone(m.packages)
	next[id] = rec
	if err := m.commit(m.installed, next); err != nil {
		return err
	}
	m.packages = next
	return nil
}

// RecoverFailed never executes a guest or retries a failing version in a loop.
// A rollback is automatic only to the recorded healthy predecessor; otherwise
// this one package is disabled while its bytes and diagnostic remain available.
func (m *Manager) RecoverFailed(id, hash string) (bool, error) {
	rec, ok := m.packages[id]
	if !ok || rec.Current.SHA256 != hash {
		return false, errors.New("插件激活已变化")
	}
	failedVersion := rec.Current.Version
	restored := rec.Previous != nil && rec.Previous.SHA256 == rec.HealthySHA256 && rec.Previous.SHA256 != rec.FailedSHA256
	if restored {
		if err := m.Rollback(id); err != nil {
			return false, err
		}
		rec = m.packages[id]
	}
	rec.FailedSHA256, rec.FailedVersion = hash, failedVersion
	next := maps.Clone(m.installed)
	if !restored {
		next[id] = false
	}
	records := maps.Clone(m.packages)
	records[id] = rec
	if err := m.commit(next, records); err != nil {
		return false, err
	}
	m.installed, m.packages = next, records
	return restored, nil
}

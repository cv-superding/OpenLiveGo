package memory

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
)

const stateFile = "openlive-memory.json"

// The checksum detects accidental damage, including valid JSON with changed
// counts. Neither the checksum nor the local pseudonym key prevents tampering.
type diskState struct {
	Version int             `json:"version"`
	State   json.RawMessage `json:"state"`
	SHA256  string          `json:"sha256"`
}

func digest(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

// Open uses only the supplied Go data directory, with no legacy fallback.
func Open(dir string, minMinutes int) (*Store, error) {
	if err := os.MkdirAll(dir, 0700); err != nil {
		return nil, err
	}
	abs, err := filepath.Abs(dir)
	if err != nil {
		return nil, err
	}
	s := &Store{dir: abs, minMinutes: minMinutes}
	data, err := readRegular(filepath.Join(abs, stateFile))
	if errors.Is(err, os.ErrNotExist) {
		s.committed = newState()
		return s, nil
	}
	if err != nil {
		return nil, err
	}
	var file diskState
	if json.Unmarshal(data, &file) != nil || file.Version != 1 || file.SHA256 != digest(file.State) ||
		json.Unmarshal(file.State, &s.committed) != nil || !s.committed.valid() {
		return nil, errors.New("memory: corrupt or unsupported state; original left intact")
	}
	s.revision = digest(data)
	return s, nil
}

func (st state) valid() bool {
	if len(st.Key) != sha256.Size || st.Sessions < 1 || st.Viewers == nil {
		return false
	}
	for token, count := range st.Viewers {
		if len(token) != 2*sha256.Size || count < 1 || count > st.Sessions {
			return false
		}
		if _, err := hex.DecodeString(token); err != nil {
			return false
		}
	}
	previous := 0
	for _, d := range st.Diaries {
		if d.Session <= previous || d.Session > st.Sessions || d.Minutes < 0 ||
			d.Returning < 0 || d.Returning > d.Viewers || d.Viewers > len(st.Viewers) {
			return false
		}
		previous = d.Session
	}
	return true
}

func readRegular(path string) ([]byte, error) {
	info, err := os.Lstat(path)
	if err != nil {
		return nil, err
	}
	if !info.Mode().IsRegular() {
		return nil, fmt.Errorf("memory: not a regular file: %s", filepath.Base(path))
	}
	return os.ReadFile(path)
}

// Recheck before mutations so a stale Store cannot overwrite an external
// change or resurrect cleared data. This is not a concurrent writer lock.
func (s *Store) checkRevision() error {
	data, err := readRegular(filepath.Join(s.dir, stateFile))
	if errors.Is(err, os.ErrNotExist) && s.revision == "" {
		return nil
	}
	if err != nil {
		return err
	}
	if digest(data) != s.revision {
		return errors.New("memory: state changed on disk; reopen before writing")
	}
	return nil
}

func (s *Store) save(next state) error {
	if err := s.checkRevision(); err != nil {
		return err
	}
	payload, err := json.Marshal(next)
	if err != nil {
		return err
	}
	data, err := json.Marshal(diskState{Version: 1, State: payload, SHA256: digest(payload)})
	if err != nil {
		return err
	}

	// Publish the diary first. The stats file is the commit point. Never
	// overwrite a conflicting file, even one left by an interrupted commit.
	var diaryPath string
	if len(next.Diaries) > len(s.committed.Diaries) {
		d := next.Diaries[len(next.Diaries)-1]
		diaryPath = filepath.Join(s.dir, d.filename())
		if _, err := os.Lstat(diaryPath); err == nil {
			return fmt.Errorf("memory: %s: %w", d.filename(), os.ErrExist)
		} else if !errors.Is(err, os.ErrNotExist) {
			return err
		}
		if err := replace(s.dir, d.filename(), []byte(d.text())); err != nil {
			return err
		}
	}
	if err := replace(s.dir, stateFile, data); err != nil {
		if diaryPath != "" {
			return errors.Join(err, os.Remove(diaryPath))
		}
		return err
	}
	s.revision = digest(data)
	return nil
}

// Clear deletes only this store's committed files and forgets any open session.
func (s *Store) Clear() error {
	if err := s.checkRevision(); err != nil {
		return err
	}
	// Check ownership before removing anything. Missing diaries are fine,
	// including when retrying after a partially completed clear.
	for _, d := range s.committed.Diaries {
		data, err := readRegular(filepath.Join(s.dir, d.filename()))
		if errors.Is(err, os.ErrNotExist) {
			continue
		}
		if err != nil {
			return err
		}
		if string(data) != d.text() {
			return fmt.Errorf("memory: refusing to delete modified %s", d.filename())
		}
	}
	for _, d := range s.committed.Diaries {
		if err := os.Remove(filepath.Join(s.dir, d.filename())); err != nil && !errors.Is(err, os.ErrNotExist) {
			return err
		}
	}
	if s.revision != "" {
		if err := os.Remove(filepath.Join(s.dir, stateFile)); err != nil {
			return err
		}
	}
	s.committed, s.current, s.revision = newState(), nil, ""
	return nil
}

// Stage in the same directory so readers never see a partially written file.
func replace(dir, name string, data []byte) error {
	f, err := os.CreateTemp(dir, ".openlive-*")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	if _, err = f.Write(data); err == nil {
		err = f.Sync()
	}
	if closeErr := f.Close(); err == nil {
		err = closeErr
	}
	if err != nil {
		return err
	}
	return os.Rename(f.Name(), filepath.Join(dir, name))
}

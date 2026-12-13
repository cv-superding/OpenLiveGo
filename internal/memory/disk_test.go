package memory

import (
	"bytes"
	"maps"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func writeFile(t *testing.T, path, data string) {
	t.Helper()
	if err := os.WriteFile(path, []byte(data), 0600); err != nil {
		t.Fatal(err)
	}
}

func TestOpenRejectsDamagedStateWithoutChangingFiles(t *testing.T) {
	dir := t.TempDir()
	now := time.Now()
	s := openStore(t, dir, 0)
	s.Start(now)
	visit(t, s, "viewer", "", "evt", 1)
	end(t, s, now)
	valid := files(t, dir)[stateFile]
	// A bit flip can change a counter and still leave syntactically valid JSON.
	changed := bytes.Replace([]byte(valid), []byte(`"sessions":1`), []byte(`"sessions":2`), 1)
	if string(changed) == valid {
		t.Fatal("failed to damage the session count")
	}
	for name, broken := range map[string]string{
		"empty": "", "truncated": valid[:len(valid)/2], "null": "null",
		"missing fields": "{}", "unrecognized format": `{"version":999}`, "counter corruption": string(changed),
	} {
		t.Run(name, func(t *testing.T) {
			writeFile(t, filepath.Join(dir, stateFile), broken)
			before := files(t, dir)
			if _, err := Open(dir, 0); err == nil {
				t.Error("opened damaged or incompatible state")
			}
			if !maps.Equal(before, files(t, dir)) {
				t.Error("opening damaged state modified files")
			}
		})
	}
}

func TestChangedStateBlocksEndAndClearUntilRestored(t *testing.T) {
	dir := t.TempDir()
	s := openStore(t, dir, 0)
	now := time.Now()
	s.Start(now)
	visit(t, s, "a", "", "1", 1)
	end(t, s, now)
	original := files(t, dir)[stateFile]
	path := filepath.Join(dir, stateFile)
	writeFile(t, path, "broken")
	before := files(t, dir)
	s.Start(now)
	visit(t, s, "a", "", "2", 2)
	visit(t, s, "b", "", "3", 1)
	if err := s.End(now); err == nil {
		t.Fatal("overwrote damage that occurred after Open")
	}
	counts(t, s, 1, 1)
	if err := s.Clear(); err == nil {
		t.Fatal("cleared externally changed state")
	}
	if !maps.Equal(before, files(t, dir)) {
		t.Fatal("failed operation modified files")
	}
	writeFile(t, path, original)
	s.Retract([]string{"3"})
	end(t, s, now)
	end(t, s, now)
	s = openStore(t, dir, 0)
	counts(t, s, 2, 1)
	s.Start(now)
	visit(t, s, "a", "", "4", 3)
}

func TestStaleStoreCannotUndoAnotherCommitOrClear(t *testing.T) {
	dir := t.TempDir()
	now := time.Now()
	first, stale := openStore(t, dir, 10), openStore(t, dir, 10)
	first.Start(now)
	visit(t, first, "viewer", "", "event", 1)
	end(t, first, now)
	stale.Start(now)
	if err := stale.End(now); err == nil {
		t.Fatal("overwrote another store's first commit")
	}
	counts(t, openStore(t, dir, 10), 1, 1)
	stale = openStore(t, dir, 10)
	stale.Start(now)
	if err := first.Clear(); err != nil {
		t.Fatal(err)
	}
	if err := stale.End(now); err == nil {
		t.Fatal("resurrected a cleared store")
	}
	counts(t, openStore(t, dir, 10), 0, 0)
}

func TestCommitReplacesRatherThanTruncatesState(t *testing.T) {
	dir := t.TempDir()
	s := openStore(t, dir, 10)
	now := time.Now()
	s.Start(now)
	visit(t, s, "v", "", "one", 1)
	end(t, s, now)
	// A hard link keeps the old file observable even after its name is replaced.
	old := filepath.Join(dir, "previous")
	if err := os.Link(filepath.Join(dir, stateFile), old); err != nil {
		t.Skipf("hard links unavailable: %v", err)
	}
	before := files(t, dir)[stateFile]
	s.Start(now)
	visit(t, s, "v", "", "two", 2)
	end(t, s, now)
	after := files(t, dir)
	if len(after) != 2 || after["previous"] != before || after[stateFile] == before {
		t.Fatal("commit wrote in place, failed to publish or left a temporary file")
	}
	counts(t, openStore(t, dir, 10), 2, 1)
}

func TestDiaryCollisionLeavesStatsRetryable(t *testing.T) {
	dir := t.TempDir()
	s := openStore(t, dir, 1)
	now := time.Now()
	s.Start(now)
	visit(t, s, "one", "", "evt", 1)
	end(t, s, now)
	s.Start(now)
	visit(t, s, "two", "", "evt", 1)
	collision := filepath.Join(dir, "openlive-diary-000002.md")
	writeFile(t, collision, "unrelated content")
	before := files(t, dir)
	if err := s.End(now.Add(time.Minute)); err == nil {
		t.Fatal("replaced an existing diary")
	}
	counts(t, s, 1, 1)
	if !maps.Equal(before, files(t, dir)) {
		t.Fatal("diary failure left a partial commit or temp file")
	}
	if err := os.Remove(collision); err != nil {
		t.Fatal(err)
	}
	end(t, s, now.Add(time.Minute))
	counts(t, openStore(t, dir, 1), 2, 2)
}

func TestClearDoesNotDeleteReplacedDiary(t *testing.T) {
	dir := t.TempDir()
	s := openStore(t, dir, 0)
	for range 2 {
		now := time.Now()
		s.Start(now)
		end(t, s, now)
	}
	writeFile(t, filepath.Join(dir, "openlive-diary-000002.md"), "my own notes")
	before := files(t, dir)
	if err := s.Clear(); err == nil || !maps.Equal(before, files(t, dir)) {
		t.Fatal("Clear should refuse to remove modified or unrelated files before deleting any diaries")
	}
	counts(t, s, 2, 0)
}

func TestClearDoesNotRemoveDirectoryInPlaceOfState(t *testing.T) {
	dir := t.TempDir()
	s := openStore(t, dir, 10)
	path := filepath.Join(dir, stateFile)
	if err := os.Mkdir(path, 0700); err != nil {
		t.Fatal(err)
	}
	if err := s.Clear(); err == nil {
		t.Fatal("cleared a directory that was not a stats file")
	}
	if info, err := os.Stat(path); err != nil || !info.IsDir() {
		t.Fatal("directory was removed")
	}
}

func TestStoreDoesNotFollowLinkedState(t *testing.T) {
	dir, other := t.TempDir(), t.TempDir()
	s := openStore(t, other, 10)
	now := time.Now()
	s.Start(now)
	end(t, s, now)
	if err := os.Symlink(filepath.Join(other, stateFile), filepath.Join(dir, stateFile)); err != nil {
		t.Skipf("cannot create symlink: %v", err)
	}
	if _, err := Open(dir, 10); err == nil {
		t.Fatal("followed a link to a different store")
	}
}

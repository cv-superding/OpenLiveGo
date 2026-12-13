package memory

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
	"unicode/utf8"
)

func openStore(t *testing.T, dir string, minMinutes int) *Store {
	t.Helper()
	s, err := Open(dir, minMinutes)
	if err != nil {
		t.Fatal(err)
	}
	return s
}

func end(t *testing.T, s *Store, at time.Time) {
	t.Helper()
	if err := s.End(at); err != nil {
		t.Fatal(err)
	}
}

func counts(t *testing.T, s *Store, sessions, viewers int) {
	t.Helper()
	got := s.Snapshot()
	if got["sessions"] != sessions || got["viewers"] != viewers {
		t.Fatalf("snapshot = %#v, want %d completed sessions and %d distinct viewers", got, sessions, viewers)
	}
}

func visit(t *testing.T, s *Store, uid, name, eventID string, want int) {
	t.Helper()
	if got := s.Visit(uid, name, eventID); got != want {
		t.Fatalf("Visit(%q, %q, %q) = %d, want %d", uid, name, eventID, got, want)
	}
}

func TestVisitCountsSessionsNotEvents(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "new")
	now := time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)
	s := openStore(t, dir, 10)
	counts(t, s, 0, 0)
	s.Start(now)
	visit(t, s, "a", "同名", "1", 1)
	visit(t, s, "a", "同名", "2", 1)
	visit(t, s, "b", "同名", "3", 1)
	counts(t, s, 0, 0)
	end(t, s, now.Add(time.Minute))
	counts(t, s, 1, 2)

	s = openStore(t, dir, 10)
	counts(t, s, 1, 2)
	s.Start(now.Add(time.Hour))
	visit(t, s, "a", "换了昵称", "1", 2)
	visit(t, s, "a", "换了昵称", "1", 2)
	visit(t, s, "c", "同名", "4", 1)
	end(t, s, now.Add(time.Hour+time.Minute))
	counts(t, openStore(t, dir, 10), 2, 3)
}

func TestRetractOnlyRemovesLastSurvivingEventInThisSession(t *testing.T) {
	dir := t.TempDir()
	now := time.Now()
	s := openStore(t, dir, 10)
	s.Start(now)
	visit(t, s, "a", "", "old", 1)
	end(t, s, now)

	s.Start(now)
	visit(t, s, "a", "", "new", 2)
	visit(t, s, "b", "", "one", 1)
	visit(t, s, "b", "", "two", 1)
	visit(t, s, "c", "", "replay", 1)
	visit(t, s, "c", "", "replay", 1)
	visit(t, s, "d", "", "first", 1)
	s.Retract([]string{"new", "one", "one", "old", "unknown", "replay", "first"})
	visit(t, s, "d", "", "later", 1)
	end(t, s, now)

	s = openStore(t, dir, 10)
	counts(t, s, 2, 3)
	s.Start(now)
	visit(t, s, "a", "", "1", 2)
	visit(t, s, "b", "", "2", 2)
	visit(t, s, "c", "", "3", 1)
	visit(t, s, "d", "", "4", 2)
}

func TestRetractedEventReplayStaysRetractedUntilNextSession(t *testing.T) {
	dir := t.TempDir()
	now := time.Now()
	s := openStore(t, dir, 5)
	s.Start(now)
	visit(t, s, "a", "", "evt", 1)
	visit(t, s, "b", "", "evt", 0) // a conflicting ID must not report a's count
	s.Retract([]string{"evt", "evt"})
	visit(t, s, "a", "", "evt", 0)
	end(t, s, now)
	counts(t, s, 1, 0)
	s.Start(now)
	visit(t, s, "a", "", "evt", 1)
	end(t, s, now)
	counts(t, openStore(t, dir, 5), 2, 1)
}

func TestSessionBoundariesAndMissingIDs(t *testing.T) {
	dir := t.TempDir()
	s := openStore(t, dir, 10)
	now := time.Now()
	visit(t, s, "outside", "", "1", 0)
	end(t, s, now)
	counts(t, s, 0, 0)
	s.Start(now)
	visit(t, s, "  ", "不按昵称猜身份", "1", 0)
	visit(t, s, "a", "", "", 1)
	visit(t, s, "a", "", "named", 1)
	s.Start(now)
	s.Retract([]string{"", "named"})
	end(t, s, now)
	s.Retract([]string{"named"})
	end(t, s, now)
	counts(t, s, 1, 1)
	s.Start(now)
	visit(t, s, "a", "", "", 2)
	counts(t, openStore(t, dir, 10), 1, 1)
}

func files(t *testing.T, dir string) map[string]string {
	t.Helper()
	entries, err := os.ReadDir(dir)
	if err != nil {
		t.Fatal(err)
	}
	result := make(map[string]string)
	for _, entry := range entries {
		data, err := os.ReadFile(filepath.Join(dir, entry.Name()))
		if err != nil {
			t.Fatal(err)
		}
		result[entry.Name()] = string(data)
	}
	return result
}

func TestDiaryThresholdAndSummary(t *testing.T) {
	dir := t.TempDir()
	s := openStore(t, dir, 10)
	start := time.Date(2026, 9, 6, 20, 0, 0, 0, time.FixedZone("local", 8*3600))
	s.Start(start)
	visit(t, s, "a", "", "first", 1)
	end(t, s, start.Add(10*time.Minute-time.Nanosecond))
	counts(t, s, 1, 1)
	if summary := s.Snapshot()["last_diary"]; summary != nil && summary != "" {
		t.Fatalf("short session got diary %v", summary)
	}
	if got := files(t, dir); len(got) != 1 {
		t.Fatalf("short session should only save stats, got %d files", len(got))
	}

	s.Start(start)
	visit(t, s, "a", "", "a", 2)
	visit(t, s, "b", "", "b", 1)
	visit(t, s, "b", "", "b2", 1)
	visit(t, s, "c", "", "c", 1)
	s.Retract([]string{"c"})
	end(t, s, start.Add(10*time.Minute))
	summary, ok := s.Snapshot()["last_diary"].(string)
	if !ok || !strings.Contains(summary, "10 分钟") || !strings.Contains(summary, "2 位观众") || !strings.Contains(summary, "1 位老朋友") {
		t.Fatalf("missing duration, distinct audience or returning count in %q", summary)
	}
	var diaryName, diaryText string
	for name, data := range files(t, dir) {
		if filepath.Ext(name) == ".md" {
			diaryName, diaryText = name, data
		}
	}
	if !utf8.ValidString(diaryText) || !strings.Contains(diaryText, summary) || !strings.Contains(diaryText, "2026-09-06") {
		t.Fatalf("missing UTF-8 local diary entry: %q", diaryText)
	}

	s.Start(start)
	end(t, s, start.Add(time.Minute))
	s = openStore(t, dir, 10)
	if got := s.Snapshot()["last_diary"]; got != summary {
		t.Fatalf("short session lost last diary: %v", got)
	}
	s.Start(start)
	end(t, s, start.Add(11*time.Minute))
	counts(t, s, 4, 2)
	if data := files(t, dir); len(data) != 3 || data[diaryName] != diaryText || s.Snapshot()["last_diary"] == summary {
		t.Fatal("another session with the same timestamp must add a new diary without replacing the previous one")
	}
}

func TestNoIdentifiersOnDiskOrInSnapshot(t *testing.T) {
	const uid, name, event = "private-UID-349820", "个人昵称XYZ", "private-event-23529"
	dir := t.TempDir()
	s := openStore(t, dir, 0)
	now := time.Now()
	s.Start(now)
	visit(t, s, uid, name, event, 1)
	end(t, s, now)
	s = openStore(t, dir, 0)
	snap := s.Snapshot()
	if len(snap) != 3 || snap["last_diary"] == nil {
		t.Fatalf("want aggregate counts and zero-threshold diary only, got %#v", snap)
	}
	for _, private := range []string{uid, name, event, dir} {
		if strings.Contains(fmt.Sprint(snap, files(t, dir)), private) {
			t.Fatalf("found private value %q", private)
		}
	}
	snap["sessions"] = 900
	counts(t, s, 1, 1)
}

func TestClearOnlyOwnedFilesAndForgetActiveSession(t *testing.T) {
	dir := t.TempDir()
	foreign := filepath.Join(dir, "openlive-diary-notes.md")
	if err := os.WriteFile(foreign, []byte("keep me"), 0600); err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	s := openStore(t, dir, 0)
	for i := 1; i <= 2; i++ {
		s.Start(now)
		visit(t, s, "v", "", "x", i)
		end(t, s, now)
	}
	s = openStore(t, dir, 0)
	s.Start(now)
	visit(t, s, "v", "", "pending", 3)
	for range 2 {
		if err := s.Clear(); err != nil {
			t.Fatal(err)
		}
	}
	end(t, s, now)
	counts(t, s, 0, 0)
	counts(t, openStore(t, dir, 0), 0, 0)
	if got := files(t, dir); len(got) != 1 || got[filepath.Base(foreign)] != "keep me" || s.Snapshot()["last_diary"] != nil {
		t.Fatalf("clear must remove only owned data, found %v", got)
	}
	s.Start(now)
	visit(t, s, "v", "", "pending", 1)
	end(t, s, now)
	counts(t, openStore(t, dir, 0), 1, 1)
}

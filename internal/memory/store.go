// Package memory records local, pseudonymous viewer attendance for OpenLive.
// The caller serializes all access to a data directory.
package memory

import (
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"maps"
	"strings"
	"time"
)

// Store keeps only completed sessions on disk.
type Store struct {
	dir        string
	minMinutes int
	revision   string // digest of the last file read or written; empty if absent
	committed  state
	current    *session
}

type state struct {
	Key      []byte         `json:"key"`
	Sessions int            `json:"sessions"`
	Viewers  map[string]int `json:"viewers"`
	Diaries  []diary        `json:"diaries,omitempty"`
}

// Only aggregate fields feed the human-readable diary and public summary.
type diary struct {
	Session   int       `json:"session"`
	Start     time.Time `json:"start"`
	Minutes   int       `json:"minutes"`
	Viewers   int       `json:"viewers"`
	Returning int       `json:"returning"`
}

func (d diary) summary() string {
	return fmt.Sprintf("%s 开播，持续 %d 分钟，%d 位观众参与，其中 %d 位老朋友。",
		d.Start.Format("2006-01-02 15:04"), d.Minutes, d.Viewers, d.Returning)
}

func (d diary) filename() string {
	return fmt.Sprintf("openlive-diary-%06d.md", d.Session)
}

func (d diary) text() string {
	return fmt.Sprintf("# 直播日记 · 第 %d 场\n\n%s\n", d.Session, d.summary())
}

func newState() state {
	key := make([]byte, sha256.Size)
	rand.Read(key)
	return state{Key: key, Viewers: make(map[string]int)}
}

type session struct {
	start  time.Time
	events map[string]string // event ID -> viewer token, never persisted
	visits map[string]int    // surviving events per viewer
}

// Start is idempotent until the current session ends.
func (s *Store) Start(now time.Time) {
	if s.current == nil {
		s.current = &session{start: now, events: make(map[string]string), visits: make(map[string]int)}
	}
}

// Visit counts the current session once. A nickname is not a stable identity.
// Events without an ID count but cannot be individually retracted.
func (s *Store) Visit(uid, _ string, eventID string) int {
	c := s.current
	uid = strings.TrimSpace(uid)
	if c == nil || uid == "" {
		return 0
	}
	mac := hmac.New(sha256.New, s.committed.Key)
	mac.Write([]byte(uid))
	viewer := hex.EncodeToString(mac.Sum(nil))
	if eventID != "" {
		if existing, ok := c.events[eventID]; ok {
			if existing != viewer {
				return 0 // conflicting or already retracted event
			}
			return s.committed.Viewers[viewer] + 1
		}
		c.events[eventID] = viewer
	}
	c.visits[viewer]++
	return s.committed.Viewers[viewer] + 1
}

// Retract removes only the specified events from the active session.
func (s *Store) Retract(ids []string) {
	c := s.current
	if c == nil {
		return
	}
	for _, id := range ids {
		viewer := c.events[id]
		if viewer == "" {
			continue
		}
		c.events[id] = "" // retain a tombstone against replay until End
		c.visits[viewer]--
		if c.visits[viewer] == 0 {
			delete(c.visits, viewer)
		}
	}
}

// End commits one session. On failure the session remains available for retry.
func (s *Store) End(now time.Time) error {
	if s.current == nil {
		return nil
	}
	next := s.committed
	next.Sessions++
	next.Viewers = maps.Clone(next.Viewers)
	returning := 0
	for viewer := range s.current.visits {
		if next.Viewers[viewer] > 0 {
			returning++
		}
		next.Viewers[viewer]++
	}
	minutes := int(now.Sub(s.current.start) / time.Minute)
	if !now.Before(s.current.start) && minutes >= s.minMinutes {
		next.Diaries = append(next.Diaries, diary{
			Session: next.Sessions, Start: s.current.start, Minutes: minutes,
			Viewers: len(s.current.visits), Returning: returning,
		})
	}
	if err := s.save(next); err != nil {
		return err
	}
	s.committed, s.current = next, nil
	return nil
}

// Snapshot exposes only committed aggregate statistics.
func (s *Store) Snapshot() map[string]any {
	snapshot := map[string]any{"sessions": s.committed.Sessions, "viewers": len(s.committed.Viewers)}
	if n := len(s.committed.Diaries); n > 0 {
		snapshot["last_diary"] = s.committed.Diaries[n-1].summary()
	}
	return snapshot
}

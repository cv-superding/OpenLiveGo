package game

import (
	"bytes"
	"encoding/json"
	"testing"
	"time"
)

func TestParseContextRequiresFreshBoundedTypedData(t *testing.T) {
	now := time.Date(2026, 12, 21, 12, 0, 0, 0, time.UTC)
	base := validTestContext(now)
	valid, err := json.Marshal(base)
	if err != nil {
		t.Fatal(err)
	}
	parsed, err := ParseContext(valid, now)
	if err != nil || parsed == nil || parsed.Source != "live" || parsed.Checkpoint.HP == nil || *parsed.Checkpoint.HP != 82 || parsed.Decision == nil || len(parsed.Events) != 2 {
		t.Fatalf("valid context rejected or changed: %#v, %v", parsed, err)
	}

	cases := map[string]func(*Context){
		"too many recent events": func(c *Context) {
			c.Events = append(c.Events,
				RecentEvent{ID: "event-3", AtMS: c.Events[0].AtMS, AgeMS: c.Events[0].AgeMS, Kind: "run_result", Text: "another event"},
				RecentEvent{ID: "event-4", AtMS: c.Events[0].AtMS, AgeMS: c.Events[0].AgeMS, Kind: "run_result", Text: "another event"},
				RecentEvent{ID: "event-5", AtMS: c.Events[0].AtMS, AgeMS: c.Events[0].AgeMS, Kind: "run_result", Text: "too many"},
			)
		},

		"checkpoint age mismatch": func(c *Context) { *c.Checkpoint.AgeMS++ },
		"checkpoint older than seven days": func(c *Context) {
			at := c.ProjectedAtMS - maxCheckpointAge - 1
			c.Checkpoint.CheckpointAtMS = &at
			age := c.ProjectedAtMS - at

			c.Checkpoint.AgeMS = &age
		},
		"oversized decision text": func(c *Context) { c.Decision.Recommended = stringPtr(string(bytes.Repeat([]byte("a"), 481))) },

		"stale observation": func(c *Context) {
			c.ObservedAtMS = now.Add(-16 * time.Second).UnixMilli()
			c.ExpiresAtMS = c.ObservedAtMS + contextFreshness
		},
		"expiry interval mismatch":        func(c *Context) { c.ExpiresAtMS-- },
		"projected future":                func(c *Context) { c.ProjectedAtMS = now.Add(time.Second).UnixMilli() },
		"unknown character":               func(c *Context) { c.Character = "NEW_HERO" },
		"unknown phase":                   func(c *Context) { c.Phase = "Unknown" },
		"source mismatch":                 func(c *Context) { c.Status = "demo" },
		"visited nodes semantic mismatch": func(c *Context) { c.VisitedNodesSemantics = "floor" },
		"checkpoint semantic mismatch":    func(c *Context) { c.Checkpoint.Semantics = "current" },
		"unsafe path":                     func(c *Context) { c.Events[0].Text = `C:\Users\test\private.txt` },
		"unsafe URL":                      func(c *Context) { c.Events[0].Text = "https://example.invalid" },
		"unsafe credential":               func(c *Context) { c.Events[0].Text = "api_key=private-test-value" },

		"unsafe script":      func(c *Context) { c.Events[0].Text = "<script>run()</script>" },
		"unsafe decision ID": func(c *Context) { c.Decision.ID = "id with spaces" },
		"unsafe event ID":    func(c *Context) { c.Events[0].ID = "../event" },
		"probability bounds": func(c *Context) { c.Decision.WinProbability = floatPtr(1.01) },
		"future observation": func(c *Context) {
			c.ObservedAtMS = now.Add(time.Second).UnixMilli()
			c.ExpiresAtMS = c.ObservedAtMS + contextFreshness
		},
		"unsafe event control text": func(c *Context) { c.Events[0].Text = "take\npath" },
		"event too old": func(c *Context) {
			c.Events[0].AtMS = now.Add(-9 * time.Second).UnixMilli()
			c.Events[0].AgeMS = c.ProjectedAtMS - c.Events[0].AtMS
		},
	}
	for name, mutate := range cases {
		t.Run(name, func(t *testing.T) {
			value := validTestContext(now)
			mutate(&value)
			raw, err := json.Marshal(value)
			if err != nil {
				t.Fatal(err)
			}
			if _, err := ParseContext(raw, now); err == nil {
				t.Fatal("invalid context accepted")
			}
		})
	}

	t.Run("more than four kibibytes", func(t *testing.T) {
		raw := append(append([]byte(nil), valid...), bytes.Repeat([]byte(" "), maxContextBytes+1-len(valid))...)
		if _, err := ParseContext(raw, now); err == nil {
			t.Fatal("oversized context accepted")
		}
	})
	t.Run("unrecognized or missing fields", func(t *testing.T) {
		for _, mutated := range [][]byte{
			bytes.Replace(valid, []byte(`"source":"live"`), []byte(`"source":"live","unknown_fields":["route_hint"]`), 1),
			bytes.Replace(valid, []byte(`"floor":null`), []byte(`"floor":1`), 1),
			bytes.Replace(valid, []byte(`"age_ms":1000`), []byte(`"age_ms":null`), -1),

			bytes.Replace(valid, []byte(`"source":"live",`), nil, 1),
			bytes.Replace(valid, []byte(`"semantics":"checkpoint_only_not_current"`), []byte(`"semantics":"checkpoint_only_not_current","extra":true`), 1),
		} {
			if _, err := ParseContext(mutated, now); err == nil {
				t.Fatal("non-schema context accepted")
			}
		}
	})
	t.Run("null required timestamp", func(t *testing.T) {
		var fields map[string]json.RawMessage
		if err := json.Unmarshal(valid, &fields); err != nil {
			t.Fatal(err)
		}
		fields["projected_at_ms"] = json.RawMessage("null")
		raw, err := json.Marshal(fields)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := ParseContext(raw, now); err == nil {
			t.Fatal("null required projected timestamp accepted")
		}
	})
	t.Run("duplicate keys", func(t *testing.T) {
		mutated := bytes.Replace(valid, []byte(`"status":"running"`), []byte(`"status":"running","status":"demo"`), 1)
		if _, err := ParseContext(mutated, now); err == nil {
			t.Fatal("duplicate field accepted")
		}
	})
	if got := validTestContext(now); got.VisitedNodesSemantics != VisitedNodesSemanticsRecordedNodesNotFloor || CheckpointSemanticsOnlyNotCurrent != "checkpoint_only_not_current" {
		t.Fatal("adapter semantics constants changed")
	}
}

func validTestContext(now time.Time) Context {
	observed := now.Add(-2 * time.Second).UnixMilli()
	projected := now.Add(-time.Second).UnixMilli()
	checkpointAt := projected - 1000
	checkpointAge := projected - checkpointAt
	decisionAt := projected - 1000
	eventAt := projected - 1000
	act, visited, hp, maxHP, gold := 2, 14, int64(82), int64(100), int64(17)
	return Context{
		Status: "running", Source: "live", ObservedAtMS: observed, ExpiresAtMS: observed + contextFreshness, ProjectedAtMS: projected,
		Character: "SILENT", Act: &act, Phase: "Combat", VisitedNodes: &visited,
		VisitedNodesSemantics: VisitedNodesSemanticsRecordedNodesNotFloor,
		Checkpoint:            Checkpoint{CheckpointAtMS: &checkpointAt, AgeMS: &checkpointAge, HP: &hp, MaxHP: &maxHP, Gold: &gold, Semantics: CheckpointSemanticsOnlyNotCurrent},
		Decision:              &Decision{ID: "decision-1", AtMS: decisionAt, AgeMS: projected - decisionAt, Phase: "Combat", Recommended: stringPtr("play the left card"), RecordedChoice: stringPtr("wait"), WinProbability: floatPtr(.75)},
		Events: []RecentEvent{
			{ID: "event-1", AtMS: eventAt, AgeMS: projected - eventAt, Kind: "action_attempt", Text: "played a card"},
			{ID: "event-2", AtMS: eventAt, AgeMS: projected - eventAt, Kind: "phase_change", Text: "combat started"},
		},
	}
}

func stringPtr(v string) *string  { return &v }
func floatPtr(v float64) *float64 { return &v }

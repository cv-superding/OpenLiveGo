package live

import (
	"github.com/cv-superding/OpenLiveGo/internal/game"
	"testing"
	"time"
)

func TestCancelAndExpiryDoNotDemoteHealthyPlayer(t *testing.T) {
	for _, want := range []string{"cancelled", "expired"} {
		t.Run(want, func(t *testing.T) {
			f := setup(t)
			s := f.app
			s.updateGame(game.State{Character: "ATS"})
			a, _ := f.dial()
			f.ready(a, true)
			budget := int64(2000)
			if want == "expired" {
				budget = 250
			}
			out := make(chan object, 1)
			go func() {
				out <- s.waitNarration(t.Context(), narration{Mode: "overlap", Action: "前方路口", ID: "m", Run: "r", Budget: budget})
			}()
			f.read(a, "speech")
			if want == "cancelled" {
				if v := f.json("/api/narrate", `{"mode":"cancel","action_id":"m","run_id":"other"}`); v["status"] != "skipped" {
					t.Fatal(v)
				}
				f.json("/api/narrate", `{"mode":"cancel","action_id":"m","run_id":"r"}`)
			}
			select {
			case v := <-out:
				if v["status"] != want {
					t.Fatal(v)
				}
			case <-time.After(3 * time.Second):
				t.Fatal("blocked narration")
			}
			f.read(a, "speech_cancel")
			if f.json("/health", "")["avatar_ready"] != true {
				t.Fatal("player lost")
			}
		})
	}
}

package live

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// A withdrawal can't undo a sent request. It must prevent forwarding its stale
// history on failover, without retrying a possibly billable request.
func TestRetractedContextStopsFailover(t *testing.T) {
	root := sandbox(t)
	received := make(chan struct{})
	resume := make(chan struct{})
	model := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var payload struct{ Messages []struct{ Content string } }
		if json.NewDecoder(r.Body).Decode(&payload) != nil || len(payload.Messages) != 2 {
			t.Error("invalid request")
			w.WriteHeader(400)
			return
		}
		data := payload.Messages[1].Content
		if strings.Contains(data, "正在等待") {
			if r.URL.Path == "/primary/chat/completions" {
				if !strings.Contains(data, "旧话题") {
					t.Error("expected earlier turn")
				}
				close(received)
				<-resume
				w.WriteHeader(503)
				return
			}
			t.Error("forwarded withdrawn context to the backup model")
		}
		fmt.Fprint(w, `{"choices":[{"message":{"content":"{\"text\":\"收到。\"}"}}]}`)
	}))
	defer model.Close()
	defer func() {
		select {
		case <-resume:
		default:
			close(resume)
		}
	}()
	env := fmt.Sprintf(`DEEPSEEK_ENDPOINTS=[{"baseUrl":"%s/primary","apiKey":"mock-one","model":"a"},{"baseUrl":"%s/backup","apiKey":"mock-two","model":"b"}]`, model.URL, model.URL)
	if err := os.WriteFile(filepath.Join(root, "dafeiyu-vtuber", ".env"), []byte(env), 0600); err != nil {
		t.Fatal(err)
	}
	f := launchTest(t, root, Options{Online: true, TTS: "tone"})
	c, _ := f.dial()
	f.ready(c, true)
	send := func(id, text string) {
		t.Helper()
		if err := f.app.Ingest(Event{Kind: "danmaku", Name: "观众" + id, ID: id, Text: text}); err != nil {
			t.Fatal(err)
		}
	}
	send("a", "旧话题")
	pkt := f.read(c, "speech")
	f.send(c, object{"type": "speech_done", "id": pkt["id"], "status": "ended"})
	f.read(c, "speech_receipt")
	send("b", "正在等待")
	select {
	case <-received:
	case <-time.After(3 * time.Second):
		t.Fatal("no second request")
	}
	if err := f.app.Ingest(Event{Kind: "delete", IDs: []string{"a"}}); err != nil {
		t.Fatal(err)
	}
	close(resume)
	send("c", "新话题")
	if next := f.read(c, "speech"); next["source_ids"].([]any)[0] != "c" {
		t.Fatal("stale line played", next)
	}
}

// Observe only what an OpenAI-compatible server receives; no real keys or services.
func TestOnlyCompletedCurrentSessionTurnsReachModel(t *testing.T) {
	root := sandbox(t)
	requests := make(chan string, 10)
	model := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var payload struct{ Messages []struct{ Content string } }
		var data struct{ History json.RawMessage }
		if json.NewDecoder(r.Body).Decode(&payload) != nil || len(payload.Messages) != 2 || json.Unmarshal([]byte(payload.Messages[1].Content), &data) != nil {
			t.Error("invalid model request")
			w.WriteHeader(400)
			return
		}
		requests <- string(data.History)
		fmt.Fprint(w, `{"choices":[{"message":{"content":"{\"text\":\"收到。\",\"emotion\":\"happy\"}"}}]}`)
	}))
	defer model.Close()
	env := "DEEPSEEK_HOST_API_KEY=mock-key\nDEEPSEEK_BASE_URL=" + model.URL + "\nDEEPSEEK_HOST_MODEL=test\n"
	if err := os.WriteFile(filepath.Join(root, "dafeiyu-vtuber", ".env"), []byte(env), 0600); err != nil {
		t.Fatal(err)
	}
	f := launchTest(t, root, Options{Online: true, TTS: "tone"})
	c, _ := f.dial()
	f.ready(c, true)
	play := func(event Event, retract bool) string {
		t.Helper()
		event.Name = "观众" + event.ID // Each chat comes from a different viewer.
		if err := f.app.Ingest(event); err != nil {
			t.Fatal(err)
		}
		pkt := f.read(c, "speech")
		if retract {
			if err := f.app.Ingest(Event{Kind: "delete", IDs: []string{event.ID}}); err != nil {
				t.Fatal(err)
			}
			f.read(c, "speech_cancel")
		} else {
			f.send(c, object{"type": "audio_started", "id": pkt["id"]})
			f.send(c, object{"type": "speech_done", "id": pkt["id"], "status": "ended"})
			f.read(c, "speech_receipt")
		}
		select {
		case history := <-requests:
			return history
		case <-time.After(time.Second):
			t.Fatal("no model request")
			return ""
		}
	}
	play(Event{Kind: "danmaku", ID: "a", Text: "雨天"}, true)
	if h := play(Event{Kind: "danmaku", ID: "b", Text: "晴天"}, false); strings.Contains(h, "雨天") {
		t.Error("unplayed turn retained", h)
	}
	if h := play(Event{Kind: "danmaku", ID: "c", Text: "多云"}, false); !strings.Contains(h, "晴天") || strings.Contains(h, "雨天") {
		t.Error("wrong completed history", h)
	}
	if err := f.app.Ingest(Event{Kind: "delete", IDs: []string{"b"}}); err != nil {
		t.Fatal(err)
	}
	if h := play(Event{Kind: "danmaku", ID: "d", Text: "晚霞"}, false); strings.Contains(h, "晴天") || !strings.Contains(h, "多云") {
		t.Error("wrong retraction scope", h)
	}
	if h := play(Event{Kind: "live"}, false); h != "null" && h != "[]" {
		t.Error("new session inherited earlier messages", h)
	}
}

package speech

import (
	"os"
	"testing"
)

func TestEdgeOnlineOptIn(t *testing.T) {
	if os.Getenv("OPENLIVE_EDGE_TTS_TEST") != "1" {
		t.Skip("set OPENLIVE_EDGE_TTS_TEST=1 to exercise the online voice service")
	}
	env := map[string]string{
		"EDGE_TTS_VOICE": os.Getenv("OPENLIVE_EDGE_TTS_VOICE"),
		"EDGE_TTS_RATE":  os.Getenv("OPENLIVE_EDGE_TTS_RATE"),
		"EDGE_TTS_PROXY": os.Getenv("OPENLIVE_EDGE_TTS_PROXY"),
	}
	a, err := Synthesize(t.Context(), nil, map[string]string{"TTS_PROVIDER": "edge", "EDGE_TTS_VOICE": env["EDGE_TTS_VOICE"], "EDGE_TTS_RATE": env["EDGE_TTS_RATE"], "EDGE_TTS_PROXY": env["EDGE_TTS_PROXY"]}, "你好，欢迎来到 OpenLive。", false, 30)
	if err != nil {
		t.Fatal(err)
	}
	if a.Ext != ".mp3" || a.Duration <= 0 || len(a.Data) <= 1000 {
		t.Fatalf("unexpected audio: ext=%q duration=%g bytes=%d", a.Ext, a.Duration, len(a.Data))
	}
}

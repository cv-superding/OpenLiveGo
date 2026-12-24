package speech

import (
	"bytes"
	"context"
	"errors"
	"io"
	"testing"
)

func TestEdgeSettingsRejectBeforeProcess(t *testing.T) {
	for _, env := range []map[string]string{
		{"EDGE_TTS_VOICE": "../voice"}, {"EDGE_TTS_RATE": "+200%"},
		{"EDGE_TTS_PROXY": "https://external.invalid"}, {"EDGE_TTS_PROXY": "http://user:pass@127.0.0.1:7897"},
		{"EDGE_TTS_PYTHON": "relative/python.exe"},
	} {
		_, err := edgeWithRunner(t.Context(), env, "你好", 10, func(context.Context, edgeSettings, []byte) ([]byte, error) {
			t.Fatal("invalid settings started a process")
			return nil, nil
		})
		if err == nil {
			t.Fatal("invalid settings accepted", env)
		}
	}
}

func TestEdgeAudioIsBoundedValidatedAndHasNoFallback(t *testing.T) {
	frame := make([]byte, 144)
	copy(frame, []byte{0xff, 0xf3, 0x64, 0xc0}) // MPEG-2 Layer III, 48 kb/s, 24 kHz.
	audio := bytes.Repeat(frame, 42)
	a, err := edgeWithRunner(t.Context(), nil, "你好", 10, func(_ context.Context, s edgeSettings, raw []byte) ([]byte, error) {
		if s.Voice != "zh-CN-XiaoxiaoNeural" || s.Rate != "-5%" || len(raw) == 0 {
			t.Fatal(s)
		}
		return audio, nil
	})
	if err != nil || a.Ext != ".mp3" || a.Duration != 1.008 || len(a.Visemes) != 0 {
		t.Fatal(a, err)
	}
	for _, data := range [][]byte{nil, []byte("not audio"), append(bytes.Clone(audio), 1)} {
		if _, err := edgeWithRunner(t.Context(), nil, "你好", 10, func(context.Context, edgeSettings, []byte) ([]byte, error) { return data, nil }); err == nil {
			t.Fatal("invalid audio accepted")
		}
	}
	if _, err := edgeWithRunner(t.Context(), nil, "你好", .5, func(context.Context, edgeSettings, []byte) ([]byte, error) { return audio, nil }); !errors.Is(err, errDuration) {
		t.Fatal(err)
	}
	if _, err := edgeWithRunner(t.Context(), nil, "你好", 10, func(context.Context, edgeSettings, []byte) ([]byte, error) {
		return nil, errors.New("private-path-and-details")
	}); err == nil || bytes.Contains([]byte(err.Error()), []byte("private-path")) {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	if _, err := edgeWithRunner(ctx, nil, "你好", 10, func(context.Context, edgeSettings, []byte) ([]byte, error) {
		t.Fatal("cancelled process ran")
		return nil, nil
	}); !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
}

func TestEdgeOutputLimitAndEnvironment(t *testing.T) {
	b := &edgeBuffer{limit: 3}
	if _, err := b.Write([]byte("1234")); err == nil || b.Len() != 0 {
		t.Fatal("output limit ignored")
	}
	if _, err := io.WriteString(b, "123"); err != nil {
		t.Fatal(err)
	}
	env := edgeEnvironment([]string{"PATH=tools", "SYSTEMROOT=C:\\Windows", "DEEPSEEK_HOST_API_KEY=private", "ELEVENLABS_API_KEY=private", "HTTP_PROXY=http://private", "PYTHONPATH=untrusted"})
	if len(env) != 2 {
		t.Fatal("child received unrelated configuration", env)
	}
}

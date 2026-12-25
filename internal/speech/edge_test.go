package speech

import (
	"bytes"
	"context"
	"errors"
	"io"
	"os"
	"os/exec"
	"testing"
	"time"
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

func TestEdgeCancellationTakesPrecedenceOverOutputLimit(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	a, err := edgeWithRunner(ctx, nil, "你好", 10, func(context.Context, edgeSettings, []byte) ([]byte, error) {
		cancel()
		return nil, errEdgeAudioLimit
	})
	if !errors.Is(err, context.Canceled) || len(a.Data) != 0 {
		t.Fatalf("got %d bytes, err=%v", len(a.Data), err)
	}
}

func TestEdgeMP3FrameBoundaries(t *testing.T) {
	frame := func(size int, format byte) []byte {
		b := make([]byte, size)
		copy(b, []byte{0xff, 0xf3, format, 0xc0})
		return b
	}
	plain, padded := frame(144, 0x64), frame(145, 0x66)
	if duration, err := edgeMP3Duration(append(plain, padded...)); err != nil || duration != .048 {
		t.Fatalf("padded frame: duration=%g, err=%v", duration, err)
	}
	for name, data := range map[string][]byte{
		"single frame":       plain,
		"missing padding":    append(plain, padded[:144]...),
		"16 kHz":             bytes.Repeat(frame(216, 0x68), 2),
		"64 kb/s in frame 2": append(plain, frame(192, 0x84)...),
	} {
		if duration, err := edgeMP3Duration(data); err == nil {
			t.Errorf("accepted %s: duration=%g", name, duration)
		}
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
	if n, err := io.WriteString(b, "4"); err == nil || n != 0 || string(b.Bytes()) != "123" {
		t.Errorf("WriteString exceeded limit: wrote %d, retained %d, err=%v", n, b.Len(), err)
	}
	env := edgeEnvironment([]string{"PATH=tools", "SYSTEMROOT=C:\\Windows", "DEEPSEEK_HOST_API_KEY=private", "ELEVENLABS_API_KEY=private", "HTTP_PROXY=http://private", "PYTHONPATH=untrusted"})
	if len(env) != 2 {
		t.Fatal("child received unrelated configuration", env)
	}
	if env := edgeEnvironment([]string{"PYTHONPATH=untrusted"}); env == nil || len(env) != 0 {
		t.Error("empty allowlist must not inherit the parent environment")
	}
}

func TestEdgeBufferCopyLimit(t *testing.T) {
	b := &edgeBuffer{limit: maxAudioBytes}
	// Hide WriterTo so io.Copy can take the destination's ReadFrom fast path.
	src := bytes.NewReader(make([]byte, maxAudioBytes+1))
	if n, err := io.Copy(b, io.LimitReader(src, maxAudioBytes)); err != nil || n != maxAudioBytes || b.Len() != maxAudioBytes {
		t.Fatalf("at limit: wrote %d, retained %d, err=%v", n, b.Len(), err)
	}
	if n, err := io.Copy(b, io.LimitReader(src, 1)); !errors.Is(err, errEdgeAudioLimit) || n != 0 || b.Len() != maxAudioBytes {
		t.Fatalf("over limit: wrote %d, retained %d, err=%v", n, b.Len(), err)
	}
}

func TestEdgeOutputLimitStopsChild(t *testing.T) {
	switch os.Args[len(os.Args)-1] {
	case "edge-overflow":
		_, _ = os.Stdout.Write(make([]byte, maxAudioBytes+1))
		time.Sleep(time.Minute) // Closing stdout alone won't stop this child.
		os.Exit(0)
	case "edge-bridge-limit":
		os.Exit(65) // The bridge rejected the stream before writing stdout.
	}
	exe, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	for _, mode := range []string{"edge-overflow", "edge-bridge-limit"} {
		a, err := edgeWithRunner(ctx, nil, "你好", 10, func(ctx context.Context, _ edgeSettings, _ []byte) ([]byte, error) {
			cmd := exec.CommandContext(ctx, exe, "-test.run=^TestEdgeOutputLimitStopsChild$", "--", mode)
			cmd.Env = []string{}
			return edgeOutput(cmd)
		})
		if !errors.Is(err, errEdgeAudioLimit) || ctx.Err() != nil || len(a.Data) != 0 {
			t.Fatalf("%s: got %d bytes, err=%v, context=%v", mode, len(a.Data), err, ctx.Err())
		}
	}
}

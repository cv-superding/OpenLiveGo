package winvoice

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"math"
	"runtime"
	"testing"

	"github.com/cv-superding/OpenLiveGo/internal/speech"
)

func TestCanceledBeforeSynthesis(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	a, err := Synthesize(ctx, "你好", 5)
	if !errors.Is(err, context.Canceled) || len(a.Data) != 0 {
		t.Fatalf("got %d bytes, %v; want cancellation without audio", len(a.Data), err)
	}
}

func TestRejectInvalidInput(t *testing.T) {
	for _, limit := range []float64{0, -1, math.NaN(), math.Inf(1), math.Inf(-1)} {
		if _, err := Synthesize(t.Context(), "你好", limit); err == nil {
			t.Errorf("accepted duration limit %v", limit)
		}
	}
	for _, text := range []string{"", " \t\n", "你\x00好", "\xff"} {
		if _, err := Synthesize(t.Context(), text, 5); err == nil {
			t.Errorf("accepted invalid text %q", text)
		}
	}
}

func TestUnsupportedPlatform(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("non-Windows stub only")
	}
	a, err := Synthesize(t.Context(), "你好", 5)
	if !errors.Is(err, errors.ErrUnsupported) || len(a.Data) != 0 {
		t.Fatalf("got %d bytes, %v; want unsupported without audio", len(a.Data), err)
	}
}

func TestWAVAtDurationLimit(t *testing.T) {
	pcm := bytes.Repeat([]byte{0x34, 0x12}, 11025)
	a, err := wav(pcm, 0.5)
	if err != nil {
		t.Fatal(err)
	}
	checkWAV(t, a)
	if a.Duration != 0.5 || !bytes.Equal(a.Data[44:], pcm) {
		t.Errorf("did not preserve half-second PCM, got %.6fs", a.Duration)
	}
}

func TestRejectEmptyPartialAndOverlongPCM(t *testing.T) {
	for _, size := range []int{0, 3, 22052} {
		a, err := wav(make([]byte, size), 0.5)
		if err == nil || len(a.Data) != 0 {
			t.Errorf("expected rejection without WAV for %d bytes of PCM", size)
		}
	}
}

func checkWAV(t *testing.T, a speech.Audio) {
	t.Helper()
	b := a.Data
	if a.Ext != ".wav" || len(b) <= 44 || string(b[:4]) != "RIFF" || string(b[8:16]) != "WAVEfmt " || string(b[36:40]) != "data" {
		t.Fatalf("invalid WAV: ext=%q, size=%d", a.Ext, len(b))
	}
	le := binary.LittleEndian
	if int(le.Uint32(b[4:])) != len(b)-8 || int(le.Uint32(b[40:])) != len(b)-44 || len(b)%2 != 0 {
		t.Fatal("incorrect RIFF/data size or incomplete sample")
	}
	if le.Uint32(b[16:]) != 16 || le.Uint16(b[20:]) != 1 || le.Uint16(b[22:]) != 1 ||
		le.Uint32(b[24:]) != 22050 || le.Uint32(b[28:]) != 44100 || le.Uint16(b[32:]) != 2 || le.Uint16(b[34:]) != 16 {
		t.Fatal("expected 22050 Hz, mono, signed 16-bit PCM")
	}
	if want := float64(len(b)-44) / 44100; a.Duration != want {
		t.Fatalf("duration = %v, want %v", a.Duration, want)
	}
}

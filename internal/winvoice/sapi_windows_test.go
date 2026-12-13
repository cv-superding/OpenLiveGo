//go:build windows

package winvoice

import (
	"bytes"
	"context"
	"os"
	"runtime"
	"testing"
	"time"

	"github.com/go-ole/go-ole"
)

func TestChineseLanguage(t *testing.T) {
	for languages, want := range map[string]bool{
		"804": true, "0404": true, "c04": true, "1004": true, "1404": true,
		"409; 0804": true, "409": false, "411;412": false, "bad-value": false, "": false,
	} {
		if got := isChineseLanguage(languages); got != want {
			t.Errorf("isChineseLanguage(%q) = %v, want %v", languages, got, want)
		}
	}
}

func checkLocalOutput(t *testing.T) {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	if err := ole.CoInitializeEx(0, ole.COINIT_APARTMENTTHREADED); err != nil {
		t.Fatal(err)
	}
	defer ole.CoUninitialize()
	stream, err := createObject("SAPI.SpMemoryStream")
	if err != nil {
		t.Fatal(err)
	}
	defer stream.Release()
	voice, err := createObject("SAPI.SpVoice")
	if err != nil {
		t.Fatal(err)
	}
	defer voice.Release()
	preferChinese(voice)
	if err := setOutput(voice, stream); err != nil {
		t.Fatal(err)
	}
	selected, err := dispatch(voice.GetProperty("Voice"))
	if err != nil {
		t.Fatal(err)
	}
	defer selected.Release()
	lang, err := selected.CallMethod("GetAttribute", "Language")
	if err != nil {
		t.Fatal(err)
	}
	defer lang.Clear()
	t.Logf("selected SAPI language: %s", lang.ToString())
	if !isChineseLanguage(lang.ToString()) {
		// Ask SAPI independently whether a Mandarin voice was available.
		mandarin, err := dispatch(voice.CallMethod("GetVoices", "Language=804", ""))
		if err != nil {
			t.Fatal(err)
		}
		defer mandarin.Release()
		count, err := mandarin.GetProperty("Count")
		if err != nil {
			t.Fatal(err)
		}
		defer count.Clear()
		if count.Val > 0 {
			t.Error("did not select an available Chinese voice")
		}
	}
	format, err := dispatch(stream.GetProperty("Format"))
	if err != nil {
		t.Fatal(err)
	}
	defer format.Release()
	wave, err := dispatch(format.CallMethod("GetWaveFormatEx"))
	if err != nil {
		t.Fatal(err)
	}
	defer wave.Release()
	for field, want := range map[string]int64{"SamplesPerSec": 22050, "BitsPerSample": 16, "Channels": 1} {
		v, err := wave.GetProperty(field)
		if err != nil {
			t.Fatal(err)
		}
		if v.Val != want {
			t.Errorf("SAPI %s = %d, want %d", field, v.Val, want)
		}
		v.Clear()
	}
}

func TestLocalSAPI(t *testing.T) {
	if os.Getenv("OPENLIVE_TEST_SAPI") != "1" {
		t.Skip("set OPENLIVE_TEST_SAPI=1 to use the installed Windows voice")
	}
	t.Run("Output", checkLocalOutput)
	ctx, cancel := context.WithTimeout(t.Context(), 30*time.Second)
	defer cancel()
	// If SAPI parses markup, the second utterance produces only silence.
	for _, text := range []string{"你好", `<silence msec="1000"/>`} {
		a, err := Synthesize(ctx, text, 15)
		if err != nil {
			t.Fatalf("synthesize %q: %v", text, err)
		}
		checkWAV(t, a)
		if len(bytes.Trim(a.Data[44:], "\x00")) == 0 {
			t.Fatalf("silent PCM for %q", text)
		}
		t.Logf("%q: %d WAV bytes, %.3fs", text, len(a.Data), a.Duration)
	}
	if a, err := Synthesize(ctx, "你好", 0.001); err == nil || len(a.Data) != 0 {
		t.Error("expected a duration error without partial audio")
	}
}

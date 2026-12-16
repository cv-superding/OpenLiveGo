//go:build windows

package winvoice

import (
	"context"
	"errors"
	"fmt"
	"runtime"
	"strconv"
	"strings"
	"syscall"
	"unsafe"

	"github.com/cv-superding/OpenLiveGo/internal/speech"
	"github.com/go-ole/go-ole"
	"github.com/go-ole/go-ole/oleutil"
)

const (
	saft22kHz16BitMono   = 22
	svsFlagsAsync        = 1
	svsfPurgeBeforeSpeak = 2
	svsfIsNotXML         = 16
)

func synthesize(ctx context.Context, text string, maxSeconds float64) (speech.Audio, error) {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()

	// go-ole reports S_FALSE (already initialized) as an error. Both
	// successful HRESULTs require a matching CoUninitialize on this thread.
	err := ole.CoInitializeEx(0, ole.COINIT_APARTMENTTHREADED)
	if err != nil {
		var hr *ole.OleError
		if !errors.As(err, &hr) || hr.Code() != 1 {
			return speech.Audio{}, fmt.Errorf("winvoice: initialize COM: %w", err)
		}
	}
	defer ole.CoUninitialize()

	stream, err := createObject("SAPI.SpMemoryStream")
	if err != nil {
		return speech.Audio{}, err
	}
	defer stream.Release()
	voice, err := createObject("SAPI.SpVoice")
	if err != nil {
		return speech.Audio{}, err
	}
	defer voice.Release()
	preferChinese(voice)
	if err := setOutput(voice, stream); err != nil {
		return speech.Audio{}, fmt.Errorf("winvoice: configure memory output: %w", err)
	}
	if err := speak(ctx, voice, text); err != nil {
		return speech.Audio{}, err
	}
	return readAudio(stream, maxSeconds)
}

func createObject(name string) (*ole.IDispatch, error) {
	obj, err := oleutil.CreateObject(name)
	if err != nil {
		return nil, fmt.Errorf("winvoice: create %s: %w", name, err)
	}
	defer obj.Release()
	return obj.QueryInterface(ole.IID_IDispatch)
}

// Take ownership of the dispatch reference held by a returned VARIANT.
// The caller must Release the object instead of clearing the variant.
func dispatch(v *ole.VARIANT, err error) (*ole.IDispatch, error) {
	if err != nil {
		return nil, discard(v, err)
	}
	if obj := v.ToIDispatch(); obj != nil {
		return obj, nil
	}
	v.Clear()
	return nil, errors.New("winvoice: expected a SAPI object")
}

func discard(v *ole.VARIANT, err error) error {
	if v != nil {
		v.Clear()
	}
	return err
}

func setOutput(voice, stream *ole.IDispatch) error {
	format, err := dispatch(stream.GetProperty("Format"))
	if err != nil {
		return err
	}
	defer format.Release()
	if err := discard(format.PutProperty("Type", saft22kHz16BitMono)); err != nil {
		return err
	}
	if err := discard(oleutil.PutPropertyRef(stream, "Format", format)); err != nil {
		return err
	}
	if err := discard(voice.PutProperty("AllowAudioOutputFormatChangesOnNextSet", false)); err != nil {
		return err
	}
	// Do not Speak if this fails: the default output is the speakers.
	return discard(oleutil.PutPropertyRef(voice, "AudioOutputStream", stream))
}

// Voice discovery is optional; retain SAPI's default if no Chinese voice works.
func preferChinese(voice *ole.IDispatch) {
	tokens, err := dispatch(voice.CallMethod("GetVoices", "", ""))
	if err != nil {
		return
	}
	defer tokens.Release()
	count, err := tokens.GetProperty("Count")
	if err != nil {
		discard(count, err)
		return
	}
	defer count.Clear()
	for i := 0; i < int(count.Val); i++ {
		token, err := dispatch(tokens.CallMethod("Item", i))
		if err != nil {
			continue
		}
		lang, err := token.CallMethod("GetAttribute", "Language")
		chinese := err == nil && isChineseLanguage(lang.ToString())
		discard(lang, err)
		if chinese {
			err = discard(oleutil.PutPropertyRef(voice, "Voice", token))
		}
		token.Release()
		if chinese && err == nil {
			return
		}
	}
}

func isChineseLanguage(languages string) bool {
	// SAPI Language is a semicolon-delimited list of hexadecimal LANGIDs.
	// The low ten bits identify the primary language across all sublanguages.
	for _, language := range strings.Split(languages, ";") {
		id, err := strconv.ParseUint(strings.TrimSpace(language), 16, 16)
		if err == nil && id&0x3ff == 4 {
			return true
		}
	}
	return false
}

func speak(ctx context.Context, voice *ole.IDispatch, text string) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	const flags = svsFlagsAsync | svsfIsNotXML
	if err := discard(voice.CallMethod("Speak", text, flags)); err != nil {
		return fmt.Errorf("winvoice: Speak: %w", err)
	}
	for {
		// Wait briefly on the owning COM thread so cancellation can purge the queue.
		done, err := voice.CallMethod("WaitUntilDone", 25)
		finished := err == nil && done.Value() == true
		discard(done, err)
		if ctx.Err() != nil || err != nil {
			discard(voice.CallMethod("Speak", "", flags|svsfPurgeBeforeSpeak))
			if ctx.Err() != nil {
				return ctx.Err()
			}
			return fmt.Errorf("winvoice: WaitUntilDone: %w", err)
		}
		if finished {
			return nil
		}
	}
}

var (
	oleaut32     = syscall.NewLazyDLL("oleaut32.dll")
	accessData   = oleaut32.NewProc("SafeArrayAccessData")
	unaccessData = oleaut32.NewProc("SafeArrayUnaccessData")
)

func readAudio(stream *ole.IDispatch, maxSeconds float64) (speech.Audio, error) {
	data, err := stream.CallMethod("GetData")
	if err != nil {
		return speech.Audio{}, fmt.Errorf("winvoice: GetData: %w", discard(data, err))
	}
	defer data.Clear()
	if data.VT != ole.VT_ARRAY|ole.VT_UI1 || data.Val == 0 {
		return speech.Audio{}, errors.New("winvoice: expected a PCM byte array")
	}
	array := data.ToArray()
	n, err := array.TotalElements(1)
	if err != nil || n <= 0 {
		return speech.Audio{}, errors.New("winvoice: empty or invalid audio stream")
	}
	// go-ole's ToByteArray makes a Windows call per byte. Lock the SAFEARRAY
	// once and copy the samples into the WAV before unlocking and clearing it.
	var samples *byte
	hr, _, _ := accessData.Call(uintptr(unsafe.Pointer(array.Array)), uintptr(unsafe.Pointer(&samples)))
	if hr != 0 {
		return speech.Audio{}, fmt.Errorf("winvoice: SafeArrayAccessData: %#x", hr)
	}
	defer unaccessData.Call(uintptr(unsafe.Pointer(array.Array)))
	return wav(unsafe.Slice(samples, n), maxSeconds)
}

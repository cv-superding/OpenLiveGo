// Package winvoice synthesizes plain text with installed Windows SAPI voices.
package winvoice

import (
	"context"
	"encoding/binary"
	"errors"
	"math"
	"strings"
	"unicode/utf8"

	"github.com/cv-superding/OpenLiveGo/internal/speech"
)

// Synthesize returns an in-memory WAV without playing it. maxSeconds must be
// finite and positive; longer audio is rejected rather than truncated.
func Synthesize(ctx context.Context, text string, maxSeconds float64) (speech.Audio, error) {
	if err := ctx.Err(); err != nil {
		return speech.Audio{}, err
	}
	if !(maxSeconds > 0) || math.IsInf(maxSeconds, 1) {
		return speech.Audio{}, errors.New("winvoice: invalid duration limit")
	}
	if strings.TrimSpace(text) == "" || strings.ContainsRune(text, 0) || !utf8.ValidString(text) {
		return speech.Audio{}, errors.New("winvoice: invalid or empty text")
	}
	return synthesize(ctx, text, maxSeconds)
}

// SpMemoryStream supplies raw SAFT22kHz16BitMono samples, not a RIFF file.
func wav(pcm []byte, maxSeconds float64) (speech.Audio, error) {
	const rate = 22050
	const bytesPerSecond = rate * 2
	if len(pcm) == 0 || len(pcm)%2 != 0 || uint64(len(pcm)) > math.MaxUint32-36 || len(pcm) > math.MaxInt-44 {
		return speech.Audio{}, errors.New("winvoice: invalid PCM size")
	}
	duration := float64(len(pcm)) / bytesPerSecond
	if duration > maxSeconds {
		return speech.Audio{}, errors.New("winvoice: audio duration exceeds configured limit")
	}

	b := make([]byte, 44+len(pcm))
	le := binary.LittleEndian
	copy(b, "RIFF")
	le.PutUint32(b[4:], uint32(len(b)-8))
	copy(b[8:], "WAVEfmt ")
	le.PutUint32(b[16:], 16)
	le.PutUint16(b[20:], 1) // PCM
	le.PutUint16(b[22:], 1) // mono
	le.PutUint32(b[24:], rate)
	le.PutUint32(b[28:], bytesPerSecond)
	le.PutUint16(b[32:], 2)
	le.PutUint16(b[34:], 16)
	copy(b[36:], "data")
	le.PutUint32(b[40:], uint32(len(pcm)))
	copy(b[44:], pcm)
	return speech.Audio{Data: b, Ext: ".wav", Duration: duration}, nil
}

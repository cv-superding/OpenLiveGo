// Package speech produces in-memory audio and optional playback-relative mouth shapes.
package speech

import (
	"context"
	"encoding/binary"
	"errors"
	"math"
	"net/http"
	"strings"
)

// Audio holds the encoded file, its dotted extension, and timing in seconds.
type Audio struct {
	Data     []byte
	Ext      string
	Duration float64
	Visemes  []Viseme
}

// Viseme begins mouth shape V at T seconds from the start of audio.
type Viseme struct {
	T float64 `json:"t"`
	V string  `json:"v"`
}

// ErrEdge indicates that the Edge provider is not available in this implementation.
var ErrEdge = errors.New("speech: Edge TTS is unavailable in this Go implementation")

var errDuration = errors.New("speech: audio duration exceeds configured limit")

// Synthesize returns a one-second test tone offline, or requests ElevenLabs
// speech using only the supplied configuration. maxSeconds must be finite and positive.
func Synthesize(ctx context.Context, client *http.Client, env map[string]string, text string, offline bool, maxSeconds float64) (Audio, error) {
	if err := ctx.Err(); err != nil {
		return Audio{}, err
	}
	if !(maxSeconds > 0) || math.IsInf(maxSeconds, 1) {
		return Audio{}, errors.New("speech: invalid duration limit")
	}
	if offline {
		if maxSeconds < 1 {
			return Audio{}, errDuration
		}
		return Audio{Data: testTone(), Ext: ".wav", Duration: 1, Visemes: syntheticVisemes(text)}, nil
	}
	switch strings.ToLower(strings.TrimSpace(env["TTS_PROVIDER"])) {
	case "edge":
		return Audio{}, ErrEdge
	case "", "elevenlabs":
		return elevenLabs(ctx, client, env, text, maxSeconds)
	default:
		return Audio{}, errors.New("speech: unknown TTS provider")
	}
}

// testTone encodes a quiet 440 Hz sine wave as mono, signed 16-bit PCM.
func testTone() []byte {
	const rate = 22050
	const size = rate * 2
	b := make([]byte, 44+size)
	le := binary.LittleEndian
	copy(b, "RIFF")
	le.PutUint32(b[4:], 36+size)
	copy(b[8:], "WAVEfmt ")
	le.PutUint32(b[16:], 16)
	le.PutUint16(b[20:], 1)
	le.PutUint16(b[22:], 1)
	le.PutUint32(b[24:], rate)
	le.PutUint32(b[28:], size)
	le.PutUint16(b[32:], 2)
	le.PutUint16(b[34:], 16)
	copy(b[36:], "data")
	le.PutUint32(b[40:], size)
	for i := range rate {
		sample := int16(1400 * math.Sin(float64(i)*2*math.Pi*440/rate))
		le.PutUint16(b[44+2*i:], uint16(sample))
	}
	return b
}

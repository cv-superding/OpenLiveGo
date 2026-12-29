package speech

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io"
	"math"
	"net/http"
	"slices"
	"strings"
	"testing"
	"testing/iotest"
	"time"
)

// Intercept at the transport boundary: even redirect attempts stay in memory.
type fixtureTransport func(*http.Request) (*http.Response, error)

func (f fixtureTransport) RoundTrip(r *http.Request) (*http.Response, error) {
	defer r.Body.Close()
	return f(r)
}

func noHTTP(t *testing.T) *http.Client {
	return &http.Client{Transport: fixtureTransport(func(*http.Request) (*http.Response, error) {
		t.Fatal("unexpected HTTP request")
		return nil, nil
	})}
}

func fixtureEnv() map[string]string {
	return map[string]string{"ELEVENLABS_VOICE_ID": "Voice42", "ELEVENLABS_API_KEY": "fixture-only"}
}

func response(body io.Reader) *http.Response {
	return &http.Response{StatusCode: 200, Body: io.NopCloser(body), ContentLength: -1}
}

func jsonClient(body string) *http.Client {
	return &http.Client{Transport: fixtureTransport(func(*http.Request) (*http.Response, error) {
		return response(strings.NewReader(body)), nil
	})}
}

// MPEG-1 Layer III, 128 kb/s at 44100 Hz, mono, unpadded silent frames.
func frames(n int) []byte {
	frame := make([]byte, 417)
	copy(frame, []byte{0xff, 0xfb, 0x90, 0xc0})
	return bytes.Repeat(frame, n)
}

func audioJSON(data []byte) string {
	return `{"audio_base64":"` + base64.StdEncoding.EncodeToString(data) + `"}`
}

func TestOfflineWAV(t *testing.T) {
	a, err := Synthesize(t.Context(), noHTTP(t), map[string]string{"TTS_PROVIDER": "edge"}, "ai!", true, 1)
	if err != nil {
		t.Fatal(err)
	}
	if a.Ext != ".wav" || a.Duration != 1 || len(a.Data) != 44144 {
		t.Fatalf("got %s, %g s, %d bytes", a.Ext, a.Duration, len(a.Data))
	}
	b, le := a.Data, binary.LittleEndian
	if string(b[:4]) != "RIFF" || le.Uint32(b[4:]) != 44136 || string(b[8:16]) != "WAVEfmt " ||
		le.Uint32(b[16:]) != 16 || le.Uint16(b[20:]) != 1 || le.Uint16(b[22:]) != 1 ||
		le.Uint32(b[24:]) != 22050 || le.Uint32(b[28:]) != 44100 || le.Uint16(b[32:]) != 2 ||
		le.Uint16(b[34:]) != 16 || string(b[36:40]) != "data" || le.Uint32(b[40:]) != 44100 {
		t.Fatal("expected 22050 Hz mono 16-bit PCM WAV")
	}
	var prev, peak int16
	crossings := 0
	for i := 44; i < len(b); i += 2 {
		sample := int16(le.Uint16(b[i:]))
		if prev <= 0 && sample > 0 {
			crossings++
		}
		prev, peak = sample, max(peak, sample)
	}
	if crossings != 440 || peak < 1399 || peak > 1400 {
		t.Fatalf("expected quiet 440 Hz tone, got %d cycles, peak %d", crossings, peak)
	}
	v, err := json.Marshal(a.Visemes)
	if err != nil || string(v) != `[{"t":0,"v":"A"},{"t":0.333,"v":"I"},{"t":0.667,"v":"N"}]` {
		t.Fatalf("offline timeline = %s, %v", v, err)
	}
}

func TestRejectBeforeRequest(t *testing.T) {
	client := noHTTP(t)
	_, err := Synthesize(t.Context(), client, map[string]string{"TTS_PROVIDER": " Edge ", "EDGE_TTS_VOICE": "invalid/voice"}, "test", false, 10)
	if err == nil {
		t.Fatal("edge accepted an invalid voice")
	}
	for field, value := range map[string]string{"ELEVENLABS_VOICE_ID": "bad/voice", "ELEVENLABS_API_KEY": " ", "TTS_PROVIDER": "unknown"} {
		env := fixtureEnv()
		env[field] = value
		if _, err := Synthesize(t.Context(), client, env, "test", false, 10); err == nil {
			t.Errorf("accepted invalid %s", field)
		}
	}
	for _, offline := range []bool{true, false} {
		ctx, cancel := context.WithCancel(t.Context())
		cancel()
		if _, err := Synthesize(ctx, client, fixtureEnv(), "test", offline, 10); !errors.Is(err, context.Canceled) {
			t.Errorf("canceled: %v", err)
		}
		for _, limit := range []float64{0, -1, math.NaN(), math.Inf(1)} {
			if _, err := Synthesize(t.Context(), client, fixtureEnv(), "test", offline, limit); err == nil {
				t.Errorf("accepted invalid duration limit %g", limit)
			}
		}
	}
	if _, err := Synthesize(t.Context(), client, nil, "test", true, .999); err == nil {
		t.Error("accepted overlong offline audio")
	}
}

type cancelOnEOFReader struct {
	io.Reader
	cancel context.CancelFunc
}

func (r cancelOnEOFReader) Read(p []byte) (int, error) {
	n, err := r.Reader.Read(p)
	if err == io.EOF {
		r.cancel()
	}
	return n, err
}

func TestElevenLabsCanceledResponseDoesNotReturnAudio(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	client := &http.Client{Transport: fixtureTransport(func(*http.Request) (*http.Response, error) {
		return response(cancelOnEOFReader{strings.NewReader(audioJSON(frames(2))), cancel}), nil
	})}
	audio, err := Synthesize(ctx, client, fixtureEnv(), "test", false, 10)
	if !errors.Is(err, context.Canceled) || len(audio.Data) != 0 {
		t.Fatalf("canceled response returned %d audio bytes, %v", len(audio.Data), err)
	}
}

func TestElevenLabsRequestAndAudio(t *testing.T) {
	for _, model := range []string{"", "custom-model"} {
		env := fixtureEnv()
		wantModel := "eleven_v4_turbo"
		if model != "" {
			env["TTS_PROVIDER"], env["ELEVENLABS_MODEL"] = " ElevenLabs ", model
			wantModel = model
		}
		mp3 := frames(40)
		calls := 0
		client := &http.Client{Transport: fixtureTransport(func(r *http.Request) (*http.Response, error) {
			calls++
			if r.Method != "POST" || r.URL.String() != "https://api.elevenlabs.io/v1/text-to-speech/Voice42/with-timestamps?output_format=mp3_44100_128" {
				t.Errorf("unexpected endpoint: %s %s", r.Method, r.URL)
			}
			if r.Header.Get("xi-api-key") != "fixture-only" || r.Header.Get("Accept") != "application/json" || r.Header.Get("Content-Type") != "application/json" {
				t.Error("wrong request headers")
			}
			deadline, ok := r.Context().Deadline()
			if !ok || time.Until(deadline) > 40*time.Second {
				t.Error("request lacks 40s deadline")
			}
			var body map[string]string
			if err := json.NewDecoder(r.Body).Decode(&body); err != nil || len(body) != 3 || body["text"] != "你好" || body["model_id"] != wantModel || body["language_code"] != "zh" {
				t.Errorf("request body = %v, %v", body, err)
			}
			return response(strings.NewReader(audioJSON(mp3))), nil
		})}
		a, err := Synthesize(t.Context(), client, env, "你好", false, 2)
		if err != nil || calls != 1 || !bytes.Equal(mp3, a.Data) || a.Ext != ".mp3" || math.Abs(a.Duration-1.044897959) > 1e-8 {
			t.Fatalf("got %d calls, %s, %g s, %d bytes, %v", calls, a.Ext, a.Duration, len(a.Data), err)
		}
		if len(a.Visemes) != 0 {
			t.Errorf("invented online alignment: %v", a.Visemes)
		}
	}
}

func TestFailuresArePrivateAndNeverRetried(t *testing.T) {
	for _, failure := range []string{"403", "307", "transport", "read", "json"} {
		t.Run(failure, func(t *testing.T) {
			calls := 0
			client := &http.Client{Transport: fixtureTransport(func(*http.Request) (*http.Response, error) {
				calls++
				r := response(strings.NewReader("private-body"))
				switch failure {
				case "403":
					r.StatusCode, r.Status = 403, "403 private-status"
				case "307":
					r.StatusCode = 307
					r.Header = http.Header{"Location": {"https://private-host.invalid/"}}
				case "transport":
					return nil, errors.New("private-transport")
				case "read":
					return response(iotest.ErrReader(errors.New("private-read"))), nil
				}
				return r, nil
			})}
			client.CheckRedirect = func(*http.Request, []*http.Request) error {
				t.Fatal("delegated redirect to caller")
				return nil
			}
			a, err := Synthesize(t.Context(), client, fixtureEnv(), "private-text", false, 2)
			if err == nil || len(a.Data) != 0 || calls != 1 {
				t.Fatalf("failure returned %d bytes, %v after %d calls", len(a.Data), err, calls)
			}
			for _, forbidden := range []string{"private", "Voice42", "fixture-only", "elevenlabs.io"} {
				if strings.Contains(err.Error(), forbidden) {
					t.Errorf("leaky error: %v", err)
				}
			}
			if (failure == "403" || failure == "307") && !strings.Contains(err.Error(), failure) {
				t.Errorf("missing HTTP status: %v", err)
			}
		})
	}
}

func TestInvalidAudioRejected(t *testing.T) {
	badRate := frames(4)
	badRate[417+2] = 0x9c // reserved sample rate, after a valid frame
	for name, body := range map[string]string{
		"missing": `{}`, "wrong type": `{"audio_base64":123}`, "empty": `{"audio_base64":""}`,
		"invalid base64": `{"audio_base64":"???"}`, "newline": strings.Replace(audioJSON(frames(3)), `:"`, `:"\n`, 1),
		"trailing JSON": audioJSON(frames(3)) + `{}`, "junk": audioJSON([]byte("not an MP3")),
		"header only": audioJSON(frames(1)[:4]), "truncated": audioJSON(frames(4)[:1600]),
		"broken frame": audioJSON(badRate), "trailing junk": audioJSON(append(frames(3), 1)),
		"invalid tag": audioJSON(append([]byte("ID3\x04\x00\x00\x80\x00\x00\x00"), frames(3)...)),
		"duration":    audioJSON(frames(40)),
	} {
		if a, err := Synthesize(t.Context(), jsonClient(body), fixtureEnv(), "a", false, 1); err == nil || len(a.Data) != 0 {
			t.Errorf("accepted %s", name)
		}
	}
}

func TestResponseReadBound(t *testing.T) {
	body := strings.NewReader(audioJSON(frames(4)) + strings.Repeat(" ", 6_100_000))
	client := &http.Client{Transport: fixtureTransport(func(*http.Request) (*http.Response, error) {
		return response(body), nil
	})}
	if _, err := Synthesize(t.Context(), client, fixtureEnv(), "a", false, 1); err == nil || body.Size()-int64(body.Len()) > 6_000_001 {
		t.Error("oversized response accepted or read past limit")
	}
}

func TestDecodedAudioBound(t *testing.T) {
	// These two payload sizes encode to the same base64 length. Pad the ID3v2
	// tag to the boundary so both have exactly the same playable frames.
	for _, size := range []int{4_000_000, 4_000_001} {
		data := make([]byte, size)
		mp3 := frames(4)
		copy(data, "ID3\x04")
		n := size - len(mp3) - 10
		for i := 9; i >= 6; i-- {
			data[i] = byte(n & 127)
			n >>= 7
		}
		copy(data[size-len(mp3):], mp3)
		a, err := Synthesize(t.Context(), jsonClient(audioJSON(data)), fixtureEnv(), "a", false, 1)
		if size == 4_000_000 && (err != nil || len(a.Data) != size) || size > 4_000_000 && err == nil {
			t.Errorf("%d decoded bytes: got %d bytes, %v", size, len(a.Data), err)
		}
	}
}

func TestPaddedAndVariableBitrateFrames(t *testing.T) {
	// A 128 kb/s padded frame and a 192 kb/s frame each contribute 1152 samples.
	mp3 := frames(2)
	mp3[2] = 0x92
	mp3 = slices.Insert(mp3, 417, 0)
	mp3[418+2] = 0xb0
	mp3 = append(mp3, make([]byte, 626-417)...)
	a, err := Synthesize(t.Context(), jsonClient(audioJSON(mp3)), fixtureEnv(), "a", false, 1)
	if err != nil || math.Abs(a.Duration-2304.0/44100) > 1e-9 {
		t.Errorf("duration = %g, %v", a.Duration, err)
	}
}

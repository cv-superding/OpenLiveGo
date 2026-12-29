package speech

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"regexp"
	"strings"
	"time"
)

const (
	maxResponseBytes = 6_000_000
	maxAudioBytes    = 4_000_000
)

var voiceID = regexp.MustCompile(`^[a-zA-Z0-9]+$`)

func elevenLabs(ctx context.Context, client *http.Client, env map[string]string, text string, maxSeconds float64) (Audio, error) {
	voice, key := env["ELEVENLABS_VOICE_ID"], strings.TrimSpace(env["ELEVENLABS_API_KEY"])
	if !voiceID.MatchString(voice) {
		return Audio{}, errors.New("ElevenLabs: missing or invalid voice ID")
	}
	if key == "" {
		return Audio{}, errors.New("ElevenLabs: missing API key")
	}
	model := strings.TrimSpace(env["ELEVENLABS_MODEL"])
	if model == "" {
		model = "eleven_v4_turbo"
	}
	payload, err := json.Marshal(map[string]string{"text": text, "model_id": model, "language_code": "zh"})
	if err != nil {
		return Audio{}, errors.New("ElevenLabs: invalid request")
	}
	ctx, cancel := context.WithTimeout(ctx, 40*time.Second)
	defer cancel()
	url := "https://api.elevenlabs.io/v1/text-to-speech/" + voice + "/with-timestamps?output_format=mp3_44100_128"
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, url, bytes.NewReader(payload))
	if err != nil {
		return Audio{}, errors.New("ElevenLabs: invalid request")
	}
	req.Header.Set("xi-api-key", key)
	req.Header.Set("Accept", "application/json")
	req.Header.Set("Content-Type", "application/json")

	// Never forward the API key, reuse a cookie jar, or alter the caller's client.
	if client == nil {
		client = http.DefaultClient
	}
	httpClient := http.Client{
		Transport: client.Transport, Timeout: client.Timeout,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	resp, err := httpClient.Do(req)
	if err != nil {
		return Audio{}, requestFailure(ctx)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return Audio{}, fmt.Errorf("ElevenLabs HTTP %d", resp.StatusCode)
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, maxResponseBytes+1))
	if err != nil {
		return Audio{}, requestFailure(ctx)
	}
	if err := ctx.Err(); err != nil {
		return Audio{}, err
	}
	if len(body) > maxResponseBytes {
		return Audio{}, errors.New("ElevenLabs timestamp response too large")
	}
	return decodeResponse(body, maxSeconds)
}

// net/http errors may include the request URL or upstream-controlled details.
func requestFailure(ctx context.Context) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	return errors.New("ElevenLabs request failed")
}

func decodeResponse(body []byte, maxSeconds float64) (Audio, error) {
	// Decode alignment separately: bad timing must not invalidate good audio.
	var result struct {
		Encoded    string          `json:"audio_base64"`
		Original   json.RawMessage `json:"alignment"`
		Normalized json.RawMessage `json:"normalized_alignment"`
	}
	invalid := errors.New("ElevenLabs invalid timestamp response")
	if json.Unmarshal(body, &result) != nil || result.Encoded == "" ||
		len(result.Encoded) > base64.StdEncoding.EncodedLen(maxAudioBytes) || strings.ContainsAny(result.Encoded, "\r\n") {
		return Audio{}, invalid
	}
	data, err := base64.StdEncoding.Strict().DecodeString(result.Encoded)
	if err != nil || len(data) == 0 || len(data) > maxAudioBytes {
		return Audio{}, invalid
	}
	duration, err := mp3Duration(data)
	if err != nil {
		return Audio{}, err
	}
	if duration > maxSeconds {
		return Audio{}, errDuration
	}
	return Audio{
		Data: data, Ext: ".mp3", Duration: duration,
		Visemes: alignedVisemes(result.Original, result.Normalized, duration),
	}, nil
}

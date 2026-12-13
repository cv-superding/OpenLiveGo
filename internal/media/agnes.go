package media

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/url"
	"strings"
	"time"
)

const requestTimeout = 180 * time.Second

var (
	errResponse  = errors.New("invalid Agnes response")
	errTransient = errors.New("temporary Agnes error")
)

type agnes struct {
	base, key, imageModel, videoModel string
	local                             bool
	client                            http.Client
	cooldown                          cooldown
	pollEvery, pollTimeout            time.Duration
}

func loopback(host string) bool {
	return strings.EqualFold(host, "localhost") || net.ParseIP(host).IsLoopback()
}

func newAgnes(env map[string]string, client *http.Client) *agnes {
	setting := func(k, fallback string) string {
		if v := strings.TrimSpace(env[k]); v != "" {
			return v
		}
		return fallback
	}
	base := strings.TrimRight(setting("AGNES_BASE_URL", "https://apihub.agnes-ai.com"), "/")
	key := setting("AGNES_API_KEY", "")
	u, err := url.Parse(base)
	if key == "" || strings.ContainsAny(key, "\r\n") || err != nil || u.Hostname() == "" || u.User != nil || strings.ContainsAny(base, "?#") {
		return nil
	}
	local := loopback(u.Hostname())
	if u.Scheme != "https" && !(local && u.Scheme == "http") {
		return nil
	}
	if client == nil {
		client = http.DefaultClient
	}
	// Keep transport settings and any shorter timeout, not the cookie jar or
	// redirect policy. Neither API requests nor downloads may follow redirects.
	return &agnes{
		base: base, key: key, local: local,
		imageModel: setting("AGNES_IMAGE_MODEL", "agnes-image-2.1-flash"),
		videoModel: setting("AGNES_VIDEO_MODEL", "agnes-video-v2.0"),
		pollEvery:  5 * time.Second, pollTimeout: 240 * time.Second,
		client: http.Client{Transport: client.Transport, Timeout: client.Timeout,
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }},
	}
}

type result struct {
	Data []struct {
		URL string `json:"url"`
	} `json:"data"`
	URL      string          `json:"url"`
	VideoURL string          `json:"video_url"`
	Status   string          `json:"status"`
	Remixed  string          `json:"remixed_from_video_id"`
	VideoID  json.RawMessage `json:"video_id"`
	TaskID   json.RawMessage `json:"task_id"`
}

// Agnes returns either an opaque string or an integer; avoid float64 rounding.
func (r result) id() string {
	for _, raw := range []json.RawMessage{r.VideoID, r.TaskID} {
		var text string
		if json.Unmarshal(raw, &text) == nil && text != "" {
			return text
		}
		if len(raw) > 0 && raw[0] >= '0' && raw[0] <= '9' {
			return string(raw)
		}
	}
	return ""
}

func (r result) address() string {
	for _, d := range r.Data {
		if d.URL != "" {
			return d.URL
		}
	}
	if r.VideoURL != "" {
		return r.VideoURL
	}
	if r.URL == "" && r.Status == "completed" && strings.HasPrefix(r.Remixed, "http") {
		return r.Remixed
	}
	return r.URL
}

// Only fixed API endpoints reach this method. Never attach credentials to a
// URL supplied by a response, even if its host matches the API host.
func (a *agnes) api(ctx context.Context, method, path string, payload map[string]any) (result, error) {
	var body io.Reader
	if payload != nil {
		data, err := json.Marshal(payload)
		if err != nil {
			return result{}, err
		}
		body = bytes.NewReader(data)
	}
	req, err := http.NewRequestWithContext(ctx, method, a.base+path, body)
	if err != nil {
		return result{}, err
	}
	req.Header.Set("Authorization", "Bearer "+a.key)
	if payload != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	res, err := a.client.Do(req)
	if err != nil {
		return result{}, err
	}
	defer res.Body.Close()
	if res.StatusCode == 429 || res.StatusCode >= 500 {
		return result{}, errTransient
	}
	if res.StatusCode != http.StatusOK {
		return result{}, errResponse
	}
	const limit = 1 << 20
	raw, err := io.ReadAll(io.LimitReader(res.Body, limit+1))
	if err != nil {
		return result{}, err
	}
	var out result
	if len(raw) > limit || json.Unmarshal(raw, &out) != nil {
		return result{}, errResponse
	}
	return out, nil
}

func (a *agnes) create(ctx context.Context, g generation) (string, error) {
	path := "/v1/images/generations"
	payload := map[string]any{"model": a.imageModel, "prompt": g.Prompt, "size": g.Size,
		"extra_body": map[string]string{"response_format": "url"}}
	if g.Kind == "video" {
		path = "/v1/videos"
		payload = map[string]any{"model": a.videoModel, "prompt": g.Prompt, "width": g.Width,
			"height": g.Height, "num_frames": 121, "frame_rate": 24}
	}
	postCtx, cancel := context.WithTimeout(ctx, requestTimeout)
	out, err := a.api(postCtx, http.MethodPost, path, payload)
	cancel()
	if err != nil {
		return "", err
	}
	if out.Status == "failed" {
		return "", errResponse
	}
	if address := out.address(); address != "" {
		return address, nil
	}
	if id := out.id(); g.Kind == "video" && id != "" {
		return a.poll(ctx, id)
	}
	return "", errResponse
}

func (a *agnes) poll(ctx context.Context, id string) (string, error) {
	ctx, cancel := context.WithTimeout(ctx, a.pollTimeout)
	defer cancel()
	query := url.Values{"video_id": {id}, "model_name": {a.videoModel}}
	path := "/agnesapi?" + query.Encode()
	for {
		select {
		case <-ctx.Done():
			return "", ctx.Err()
		case <-time.After(a.pollEvery):
		}
		step, stop := context.WithTimeout(ctx, 30*time.Second)
		out, err := a.api(step, http.MethodGet, path, nil)
		stop()
		if ctx.Err() != nil {
			return "", ctx.Err()
		}
		// Only retry a transient status on the read-only poll, never the POST.
		if errors.Is(err, errTransient) {
			continue
		}
		if err != nil {
			return "", err
		}
		if out.Status == "failed" {
			return "", errResponse
		}
		if address := out.address(); address != "" {
			return address, nil
		}
	}
}

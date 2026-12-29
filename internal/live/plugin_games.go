package live

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"strings"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/game"
)

func validPluginEndpoint(address string) bool {
	if len(address) > 2048 || strings.ContainsAny(address, "?#\\ \r\n\x00") {
		return false
	}
	u, err := url.Parse(address)
	if err != nil || u.Scheme != "http" || u.User != nil {
		return false
	}
	ap, err := netip.ParseAddrPort(u.Host)
	return err == nil && ap.Port() != 0 && ap.Addr().Zone() == "" && ap.Addr().IsLoopback()
}

func fetchPluginJSON(ctx context.Context, address string) (json.RawMessage, error) {
	if !validPluginEndpoint(address) {
		return nil, errors.New("game endpoint denied")
	}
	ctx, cancel := context.WithTimeout(ctx, 300*time.Millisecond)
	defer cancel()
	transport := &http.Transport{Proxy: nil, DisableKeepAlives: true, DialContext: (&net.Dialer{Timeout: 200 * time.Millisecond}).DialContext}
	defer transport.CloseIdleConnections()
	client := &http.Client{Transport: transport, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, address, nil)
	if err != nil {
		return nil, err
	}
	res, err := client.Do(req)
	if err != nil {
		return nil, errors.New("game endpoint unavailable")
	}
	defer res.Body.Close()
	if res.StatusCode != 200 || res.ContentLength > 16384 {
		return nil, errors.New("game endpoint response denied")
	}
	raw, err := io.ReadAll(io.LimitReader(res.Body, 16385))
	if err != nil || len(raw) > 16384 || !json.Valid(raw) {
		return nil, errors.New("invalid game JSON")
	}
	return raw, nil
}

func decodePluginGame(raw json.RawMessage) (game.State, error) {
	var p struct {
		Character string          `json:"character"`
		Location  string          `json:"location"`
		Demo      bool            `json:"demo"`
		Line      string          `json:"line"`
		Context   json.RawMessage `json:"context"`
	}
	if decodePluginPayload(raw, &p) != nil || len(p.Character) > 100 || len(p.Location) > 200 || len(p.Line) > 500 {
		return game.State{}, errors.New("game projection invalid")
	}
	var context *game.Context
	if len(p.Context) != 0 {
		var err error
		context, err = game.ParseContext(p.Context, time.Now())
		if err != nil {
			return game.State{}, errors.New("game context invalid")
		}
	}
	return game.State{Character: p.Character, Location: p.Location, Demo: p.Demo, Line: p.Line, Context: context}, nil
}

// Called without the host lock during I/O. Only a user-configured endpoint can
// be fetched; no URL from a guest request or manifest is ever used here.
func (s *Server) pluginGameFetch(ctx context.Context, a *pluginActor, e pluginEvent) (any, error) {
	s.mu.Lock()
	allowed := s.actorCurrent(a) && a.status == "loaded" && e.epoch == s.pluginEpoch && s.since != nil && a.descriptor.Runtime.Role == "game" && s.game.provider == a.descriptor.ID
	endpoint, generation := s.game.endpoint, s.game.sourceGeneration
	now := time.Now()
	if !allowed || !validPluginEndpoint(endpoint) || now.Before(a.nextFetch) {
		s.mu.Unlock()
		return nil, errors.New("game fetch denied")
	}
	a.nextFetch = now.Add(time.Second)
	s.mu.Unlock()
	raw, err := fetchPluginJSON(ctx, endpoint)
	s.mu.Lock()
	defer s.mu.Unlock()
	if !s.actorCurrent(a) || e.epoch != s.pluginEpoch || s.game.provider != a.descriptor.ID || generation != s.game.sourceGeneration {
		return nil, errors.New("game provider changed")
	}
	if err != nil {
		s.applyGame(game.State{})
		return nil, err
	}
	a.lastFetch = time.Now()
	return raw, nil
}

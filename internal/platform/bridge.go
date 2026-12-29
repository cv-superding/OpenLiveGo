// Package platform consumes normalized events from a local, authorized collector.
package platform

import (
	"context"
	"encoding/json"
	"errors"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"time"

	"github.com/coder/websocket"
)

type Event struct {
	Source string   `json:"source,omitempty"`
	ID     string   `json:"id"`
	IDs    []string `json:"ids"`
	UID    string   `json:"uid"`
	Kind   string   `json:"kind"`
	Name   string   `json:"name"`
	Text   string   `json:"text"`
}

// Use the same lossless conversion for incoming, viewer and withdrawn IDs.
// encoding/json has already checked JSON syntax. Only accept strings or digits.
type identifier string

func (id *identifier) UnmarshalJSON(raw []byte) error {
	if len(raw) > 0 && raw[0] == '"' {
		return json.Unmarshal(raw, (*string)(id))
	}
	for _, b := range raw {
		if b < '0' || b > '9' {
			return errors.New("无效的事件编号")
		}
	}
	*id = identifier(raw)
	return nil
}

func (e *Event) UnmarshalJSON(raw []byte) error {
	type plain Event
	var v struct {
		plain
		ID  identifier   `json:"id"`
		UID identifier   `json:"uid"`
		IDs []identifier `json:"ids"`
	}
	if err := json.Unmarshal(raw, &v); err != nil {
		return err
	}
	v.plain.ID, v.plain.UID = string(v.ID), string(v.UID)
	for _, id := range v.IDs {
		v.plain.IDs = append(v.plain.IDs, string(id))
	}
	*e = Event(v.plain)
	return nil
}

func Validate(source, addr string) error {
	u, err := url.Parse(addr)
	if source != "bilibili" && source != "douyin" || err != nil || u.Scheme != "ws" || !net.ParseIP(u.Hostname()).IsLoopback() || u.Port() == "" || u.User != nil || u.RawQuery != "" || u.ForceQuery || u.Fragment != "" {
		return errors.New("请指定 -platform bilibili 或 douyin，以及本机 -bridge ws://127.0.0.1:端口/路径")
	}
	port, err := strconv.Atoi(u.Port())
	if err != nil || port < 1 || port > 65535 {
		return errors.New("本机桥接端口必须为 1 至 65535")
	}
	return nil
}

func Run(ctx context.Context, source, addr string, accept func(Event) error, state func(string)) error {
	if err := Validate(source, addr); err != nil {
		return err
	}
	tr := http.DefaultTransport.(*http.Transport).Clone()
	tr.Proxy = nil
	defer tr.CloseIdleConnections()
	client := &http.Client{Transport: tr, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	state("connecting")
	defer state("disabled")
	backoff := time.Second
	for ctx.Err() == nil {
		dial, cancel := context.WithTimeout(ctx, 6*time.Second)
		ws, _, err := websocket.Dial(dial, addr, &websocket.DialOptions{HTTPClient: client})
		cancel()
		if err == nil {
			ws.SetReadLimit(64 << 10)
			state("connected")
			for ctx.Err() == nil {
				read, stop := context.WithTimeout(ctx, 90*time.Second)
				typ, raw, err := ws.Read(read)
				stop()
				if err != nil {
					break
				}
				if typ != websocket.MessageText {
					continue
				}
				var e Event
				if json.Unmarshal(raw, &e) != nil || e.Kind == "" {
					continue
				}
				backoff = time.Second
				if e.Kind == "heartbeat" {
					continue
				}
				e.Source = source
				_ = accept(e)
			}
			ws.CloseNow()
		}
		if ctx.Err() != nil {
			break
		}
		state("reconnecting")
		select {
		case <-ctx.Done():
			return nil
		case <-time.After(backoff):
		}
		backoff = min(30*time.Second, backoff*2)
	}
	return nil
}

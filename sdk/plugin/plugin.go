// Package plugin is the OpenLive WASM ABI 1 SDK. Guests run as WASI reactors,
// not as native programs; register a handler in init, not main.
package plugin

import (
	"encoding/json"
	"errors"
)

const ABIVersion = 1
const MaxMessageBytes = 32 << 10

type Event struct {
	Kind string          `json:"kind"`
	Now  int64           `json:"now"`
	ID   string          `json:"id,omitempty"`
	UID  string          `json:"uid,omitempty"`
	Name string          `json:"name,omitempty"`
	Text string          `json:"text,omitempty"`
	Data json.RawMessage `json:"data,omitempty"`
}

type Offer struct {
	Text     string `json:"text"`
	Priority int    `json:"priority"`
	TTL      int    `json:"ttl"`
	Key      string `json:"key"`
}

var handler func(Event) (any, error)

func Handle(fn func(Event) (any, error)) { handler = fn }

func Submit(offer Offer) bool {
	var accepted bool
	return Call("offer", offer, &accepted) == nil && accepted
}

func Call(method string, payload, result any) error {
	request, err := json.Marshal(map[string]any{"method": method, "payload": payload})
	if err != nil || len(request) > MaxMessageBytes {
		return errors.New("host request exceeds ABI limits")
	}
	data := callHost(request)
	var response struct {
		OK     bool            `json:"ok"`
		Result json.RawMessage `json:"result"`
	}
	if json.Unmarshal(data, &response) != nil || !response.OK {
		return errors.New("host capability denied or failed")
	}
	if result != nil {
		return json.Unmarshal(response.Result, result)
	}
	return nil
}

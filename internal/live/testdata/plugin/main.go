package main

import (
	"errors"
	"github.com/cv-superding/OpenLiveGo/sdk/plugin"
)

var failInit string

func init() {
	plugin.Handle(func(e plugin.Event) (any, error) {
		if e.Kind == "init" && failInit == "yes" {
			return nil, errors.New("init failed")
		}
		if e.Kind == "danmaku" && e.Text == "!loop" {
			for {
			}
		}
		if e.Kind == "danmaku" && e.Text == "!plugin" {
			return plugin.Submit(plugin.Offer{Text: "Synthetic plugin greeting", Priority: 55, TTL: 30, Key: "hello"}), nil
		}
		return nil, nil
	})
}
func main() {}

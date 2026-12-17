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
		if e.Kind == "init" && failInit == "log" {
			var ok bool
			if err := plugin.Call("log", map[string]string{"text": "init capability used"}, &ok); err != nil {
				return nil, err
			}
			return map[string]bool{"logged": ok}, nil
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

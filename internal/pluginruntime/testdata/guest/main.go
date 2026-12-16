package main

import (
	"errors"
	"os"

	"github.com/cv-superding/OpenLiveGo/sdk/plugin"
)

func init() {
	plugin.Handle(func(e plugin.Event) (any, error) {
		switch e.Kind {
		case "hello":
			var accepted bool
			if err := plugin.Call("offer", map[string]any{"text": "hello"}, &accepted); err != nil {
				return nil, err
			}
			return map[string]bool{"accepted": accepted}, nil
		case "environment":
			f, err := os.Open("/etc/passwd")
			if f != nil {
				f.Close()
			}
			return struct {
				Env  string `json:"env"`
				File bool   `json:"file"`
			}{os.Getenv("PATH"), err == nil}, nil
		case "loop":
			for {
			}
		default:
			return nil, errors.New("unknown event")
		}
	})
}

func main() {}

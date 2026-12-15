//go:build !windows

package relay

import "os/exec"

func startChild(*exec.Cmd) (func(), error) { return nil, errUnsupported }

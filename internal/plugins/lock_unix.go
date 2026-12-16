//go:build !windows

package plugins

import (
	"os"

	"golang.org/x/sys/unix"
)

func lockState(r *os.Root) (func(), error) {
	f, err := r.OpenFile(".go-plugins.lock", os.O_CREATE|os.O_RDWR, 0600)
	if err != nil {
		return nil, err
	}
	if err := unix.Flock(int(f.Fd()), unix.LOCK_EX|unix.LOCK_NB); err != nil {
		f.Close()
		return nil, err
	}
	return func() { unix.Flock(int(f.Fd()), unix.LOCK_UN); f.Close() }, nil
}

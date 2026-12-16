//go:build !wasip1 || !wasm

package plugin

// Native SDK builds exist for author unit tests only, never for host execution.
func callHost([]byte) []byte { return nil }

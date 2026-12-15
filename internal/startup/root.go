// Package startup contains the shared launch behavior of the host and desktop pet.
package startup

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

// Root leaves an explicit -root (including ".") alone. Don't chdir: relative
// command-line arguments such as -config still belong to the caller.
func Root(override, marker string) (string, error) {
	if override != "" {
		return override, nil
	}
	exe, _ := os.Executable()
	return findRoot(exe, marker)
}

func findRoot(exe, marker string) (string, error) {
	var dirs []string
	if exe != "" {
		dir := filepath.Dir(exe)
		dirs = append(dirs, dir)
		if strings.EqualFold(filepath.Base(dir), "build") {
			dirs = append(dirs, filepath.Dir(dir))
		}
	}
	if cwd, err := os.Getwd(); err == nil { // go run or a separately built binary
		dirs = append(dirs, cwd)
	}
	for _, dir := range dirs {
		if info, err := os.Stat(filepath.Join(dir, marker)); err == nil && info.Mode().IsRegular() {
			return dir, nil
		}
	}
	return "", fmt.Errorf("找不到 %s。请保留完整项目，将 EXE 放回项目的 build 目录，或用 -root 指定项目根目录", filepath.FromSlash(marker))
}

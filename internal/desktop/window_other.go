//go:build !windows

package desktop

import "errors"

func uninstallEntries(func(uninstallEntry) bool) {}

func localCompanionDir(string) bool { return true }

func Run(*Launcher) error {
	return errors.New("独立桌面启动器需要 Windows；其他系统请用 -offline 启动本地服务")
}

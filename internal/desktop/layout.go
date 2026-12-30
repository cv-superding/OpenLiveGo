package desktop

import (
	"crypto/rand"
	"encoding/json"
	"fmt"
	"iter"
	"maps"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"unicode"

	"github.com/cv-superding/OpenLiveGo/internal/config"
	"github.com/cv-superding/OpenLiveGo/internal/obs"
)

const (
	layoutRuntime = "dafeiyu-vtuber/runtime"
	layoutScene   = layoutRuntime + "/OpenLive.json"
)

// layoutCall owns only form data, local program discovery and portable export.
// The caller owns the host, its current config and all native UI operations.
func layoutCall(root string, cfg *config.Config, running bool, method string, args []json.RawMessage) map[string]any {
	argc := 0
	switch method {
	case "save_runtime_config", "save_obs_config":
		argc = 1
	case "make_obs_scene":
		// The desktop editor exports the revision it just saved.
		if len(args) == 1 {
			argc = 1
		}
	case "get_runtime_config", "get_obs_config", "detect_paths":
	default:
		return nil
	}
	if len(args) != argc || !filepath.IsAbs(root) {
		return map[string]any{"ok": false, "message": "参数不正确"}
	}
	if cfg == nil {
		cfg = &config.Config{}
	}
	var view config.DesktopLayout
	var err error
	switch method {
	case "save_runtime_config":
		view, err = config.SaveDesktopRuntime(root, cfg, args[0])
	case "save_obs_config":
		view, err = config.SaveDesktopOBS(root, cfg, args[0])
	default:
		view, err = config.ReadDesktopLayout(root, cfg)
	}
	if err != nil {
		return map[string]any{"ok": false, "message": err.Error(), "conflict": config.SettingsConflict(err)}
	}
	out := map[string]any{"ok": true, "revision": view.Revision, "hasBackup": view.HasBackup}
	if method == "detect_paths" {
		out["paths"] = view.Paths
		out["items"] = map[string]any{
			"obs":       layoutProgram(root, "obs", view.Paths),
			"companion": layoutProgram(root, "companion", view.Paths),
		}
		return out
	}
	current := cfg.Server.Port
	if current == 0 {
		current = view.Server["port"].(int)
	}
	out["currentPort"], out["hostRunning"] = current, running
	if method == "get_runtime_config" || method == "save_runtime_config" {
		out["server"], out["network"] = view.Server, view.Network
		out["restartRequired"] = view.Server["port"] != current
		if method == "save_runtime_config" {
			out["message"] = "网络设置已保存，下次启动主播程序生效；更改端口后请重新导出并手动导入 OBS 场景"
		} else {
			out["obs"] = view.OBS
		}
		return out
	}

	path := filepath.Join(root, layoutScene)
	out["scenePath"], out["sceneReady"] = path, false
	out["sceneReason"] = "仅导出场景集合，需在 OBS 中手动导入；未检测导入或推流状态"
	if method == "make_obs_scene" {
		if len(args) != 0 && arg(args, 0) != view.Revision {
			return map[string]any{"ok": false, "conflict": true, "message": "设置已变化，未导出场景。请重新检测后重试。"}
		}
		// Config.layout does not copy launcher source flags. Use the saved
		// editor snapshot (including the next port), not the running overlay.
		overlay := maps.Clone(view.OBS)
		overlay["game_delay_seconds"] = view.OBS["delay"]
		overlay["game_window"], _ = cfg.Overlay["game_window"].(string)
		collection, err := obs.Collection(view.Server["port"].(int), overlay)
		if err != nil {
			return map[string]any{"ok": false, "sceneReady": false, "message": "无法生成场景，请检查端口和布局"}
		}
		if err := layoutExport(root, collection); err != nil {
			return map[string]any{"ok": false, "sceneReady": false, "message": "无法写入项目运行目录中的 OBS 场景文件"}
		}
		out["path"], out["sceneExists"] = path, true
		out["message"] = "已导出 OBS 场景集合，请在 OBS 中手动导入：" + path
		return out
	}
	out["obs"] = view.OBS
	out["obsRunning"], out["obsRunningKnown"] = false, false
	out["obsPath"], _ = layoutProgram(root, "obs", view.Paths)["path"].(string)
	out["profilePath"], out["profileExists"] = "", false
	out["sceneExists"] = false
	if project, err := os.OpenRoot(root); err == nil {
		info, err := project.Lstat(layoutScene)
		out["sceneExists"] = err == nil && info.Mode().IsRegular()
		project.Close()
	}
	out["previewUrl"] = ""
	if running {
		out["previewUrl"] = fmt.Sprintf("http://127.0.0.1:%d/overlay/preview/", current)
	}
	if method == "save_obs_config" {
		out["message"] = "OBS 布局已保存；请重新导出并手动导入场景集合"
	}
	return out
}

// Stage and rename within the project. Never truncate a linked destination,
// consult APPDATA or take a destination path from the webview.
func layoutExport(root string, collection map[string]any) error {
	r, err := os.OpenRoot(root)
	if err != nil {
		return err
	}
	defer r.Close()
	if err := r.MkdirAll(layoutRuntime, 0700); err != nil {
		return err
	}
	tmp := layoutScene + "." + rand.Text() + ".tmp"
	f, err := r.OpenFile(tmp, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return err
	}
	defer r.Remove(tmp)
	enc := json.NewEncoder(f)
	enc.SetIndent("", "  ")
	err = enc.Encode(collection)
	if closeErr := f.Close(); err != nil {
		return err
	} else if closeErr != nil {
		return closeErr
	}
	return r.Rename(tmp, layoutScene)
}

// An entry's values are only available until the next uninstall key is opened.
// Read DisplayName first, so unrelated programs never need to expose their paths.
type uninstallEntry func(field string) string

var (
	companionProduct = regexp.MustCompile(`^(?:抖音)?直播伴侣(?:[ \t]+[vV]?[0-9]+(?:\.[0-9]+)*)?$`)
	iconIndex        = regexp.MustCompile(`,\s*-?[0-9]+$`)
)

// Unlike a saved project-relative path, an installer record must stand on its
// own. Never turn a partial path, command line or device name into a probe.
func registrationPath(raw string) string {
	path := strings.TrimSpace(raw)
	if len(path) >= 2 && path[0] == '"' && path[len(path)-1] == '"' {
		path = path[1 : len(path)-1]
	}
	if !filepath.IsAbs(path) || strings.HasPrefix(strings.ReplaceAll(path, `\`, "/"), "//") ||
		strings.ContainsAny(path, `"<>|?*`) || strings.IndexFunc(path, unicode.IsControl) >= 0 {
		return ""
	}
	return filepath.Clean(path)
}

func layoutProgram(root, kind string, paths map[string]any) map[string]any {
	return detectProgram(root, kind, paths, uninstallEntries)
}

func detectProgram(root, kind string, paths map[string]any, entries iter.Seq[uninstallEntry]) map[string]any {
	label, download := "OBS Studio", "https://obsproject.com/download"
	exes := []string{"obs64.exe"}
	dirs := []string{"obs-studio", "OBS Studio"}
	if kind == "companion" {
		label, download = "抖音直播伴侣", "https://stream.douyin.com/"
		exes = []string{"直播伴侣 Launcher.exe", "直播伴侣.exe"}
		dirs = []string{"DouyinMoyu", "webcast_mate"}
	}
	item := map[string]any{"label": label, "download": download, "ok": false, "source": nil, "path": nil}
	probe := func(dir, source string) bool {
		if dir == "" || strings.HasPrefix(strings.ReplaceAll(dir, `\`, "/"), "//") {
			return false // no UNC or device paths
		}
		if !filepath.IsAbs(dir) {
			if !filepath.IsLocal(dir) {
				return false
			}
			dir = filepath.Join(root, dir)
		}
		for _, exe := range exes {
			if strings.EqualFold(filepath.Base(dir), exe) {
				dir = filepath.Dir(dir)
				break
			}
		}
		candidates := []string{dir}
		if kind == "obs" {
			candidates = []string{filepath.Join(dir, "bin", "64bit"), dir}
		} else if !strings.EqualFold(filepath.Base(dir), "webcast_mate") {
			candidates = append(candidates, filepath.Join(dir, "webcast_mate"))
		}
		for _, candidate := range candidates {
			if kind == "companion" && !localCompanionDir(candidate) {
				continue
			}
			for _, exe := range exes {
				if info, err := os.Lstat(filepath.Join(candidate, exe)); err == nil && info.Mode().IsRegular() {
					item["ok"], item["path"], item["source"] = true, candidate, source
					return true
				}
			}
		}
		return false
	}
	saved, _ := paths[kind].(string)
	if probe(saved, "saved") || entries == nil { // picker: no automatic fallback
		return item
	}
	if kind == "companion" {
		for entry := range entries {
			if !companionProduct.MatchString(strings.TrimSpace(entry("DisplayName"))) {
				continue
			}
			if probe(registrationPath(entry("InstallLocation")), "registry") {
				return item
			}
			// Remove only a trailing numeric resource index; commas are legal in paths.
			icon := registrationPath(iconIndex.ReplaceAllString(strings.TrimSpace(entry("DisplayIcon")), ""))
			for _, exe := range exes {
				if strings.EqualFold(filepath.Base(icon), exe) && probe(icon, "registry") {
					return item
				}
			}
		}
	}
	bases := []string{root, os.Getenv("ProgramFiles"), os.Getenv("ProgramFiles(x86)")}
	if local := os.Getenv("LOCALAPPDATA"); local != "" && kind == "companion" {
		bases = append(bases, local, filepath.Join(local, "Programs"))
	}
	for _, base := range bases {
		if !filepath.IsAbs(base) {
			continue
		}
		for _, dir := range dirs {
			if probe(filepath.Join(base, dir), "known") {
				return item
			}
		}
	}
	return item
}

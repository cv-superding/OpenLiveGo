package desktop

import (
	"bytes"
	_ "embed"

	launcherui "github.com/cv-superding/OpenLiveGo/launcher_ui"
)

const launcherOrigin = "https://openlive.invalid/"
const launcherPage = launcherOrigin + "index.html"

//go:embed bridge.js
var bridge []byte

// Nothing from the working directory can provide scripts for the native bridge.
func asset(uri string) ([]byte, string) {
	var name, mime string
	switch uri {
	case launcherPage:
		name, mime = "index.html", "text/html; charset=utf-8"
	case launcherOrigin + "bridge.js":
		return bridge, "text/javascript; charset=utf-8"
	case launcherOrigin + "app.js":
		name, mime = "app.js", "text/javascript; charset=utf-8"
	case launcherOrigin + "app.css":
		name, mime = "app.css", "text/css; charset=utf-8"
	case launcherOrigin + "desktop.css":
		name, mime = "desktop.css", "text/css; charset=utf-8"
	case launcherOrigin + "mark.png":
		name, mime = "mark.png", "image/png"
	case launcherOrigin + "studio-portrait.webp":
		name, mime = "studio-portrait.webp", "image/webp"
	default:
		return nil, ""
	}
	data, err := launcherui.Files.ReadFile(name)
	if err != nil {
		return nil, ""
	}
	if name == "index.html" {
		data = bytes.Replace(data, []byte(`<title>OpenLive</title>`), []byte(`<title>OpenLiveGo</title>`), 1)
		data = bytes.Replace(data, []byte(`<strong>OpenLive</strong>`), []byte(`<strong>OpenLiveGo</strong>`), 1)
		data = bytes.Replace(data, []byte(`<span class="titlebar-root">OpenLive</span>`), []byte(`<span class="titlebar-root">OpenLiveGo</span>`), 1)
		data = bytes.Replace(data, []byte(`</head>`), []byte(`<link rel="stylesheet" href="desktop.css"></head>`), 1)
		data = bytes.Replace(data, []byte(`<script src="app.js">`), []byte(`<script src="bridge.js"></script><script src="app.js">`), 1)
	}
	return data, mime
}

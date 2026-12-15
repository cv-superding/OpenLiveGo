// Package launcherui bundles the original desktop assets with the Windows EXE.
package launcherui

import "embed"

//go:embed index.html app.css desktop.css app.js mark.png studio-portrait.webp
var Files embed.FS

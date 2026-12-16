package desktop

import (
	"bytes"
	"testing"

	launcherui "github.com/cv-superding/OpenLiveGo/launcher_ui"
)

func TestEmbeddedLauncherUsesGoBranding(t *testing.T) {
	page, _ := asset(launcherPage)
	shared, err := launcherui.Files.ReadFile("index.html")
	if err != nil {
		t.Fatal(err)
	}
	for _, text := range []struct{ shared, desktop string }{
		{`<title>OpenLive</title>`, `<title>OpenLiveGo</title>`},
		{`<strong>OpenLive</strong>`, `<strong>OpenLiveGo</strong>`},
		{`<span class="titlebar-root">OpenLive</span>`, `<span class="titlebar-root">OpenLiveGo</span>`},
	} {
		if !bytes.Contains(page, []byte(text.desktop)) || bytes.Contains(page, []byte(text.shared)) {
			t.Errorf("Go launcher must use %s", text.desktop)
		}
		if !bytes.Contains(shared, []byte(text.shared)) || bytes.Contains(shared, []byte(text.desktop)) {
			t.Errorf("shared launcher must retain %s", text.shared)
		}
	}
}

func TestEmbeddedLauncherUsesOriginalSixPages(t *testing.T) {
	page, _ := asset(launcherPage)
	for _, tab := range []string{"env", "console", "games", "obs", "plugins", "settings"} {
		if !bytes.Contains(page, []byte(`data-tab="`+tab+`"`)) || !bytes.Contains(page, []byte(`id="panel-`+tab+`"`)) {
			t.Errorf("missing page %s", tab)
		}
	}
	if !bytes.Contains(page, []byte(`<script src="bridge.js"></script><script src="app.js"></script>`)) {
		t.Fatal("desktop adapter is missing or runs too late")
	}
	if !bytes.Contains(page, []byte(`href="desktop.css"`)) {
		t.Fatal("missing desktop styles")
	}
	for _, name := range []string{"app.js", "bridge.js", "app.css", "desktop.css", "mark.png", "studio-portrait.webp"} {
		if data, mime := asset(launcherOrigin + name); len(data) == 0 || mime == "" {
			t.Fatal(name)
		}
	}
	for _, uri := range []string{"file:///index.html", launcherOrigin + "../.env", launcherOrigin + "console.js", "https://other.invalid/app.js"} {
		if data, _ := asset(uri); data != nil {
			t.Fatal(uri)
		}
	}
}

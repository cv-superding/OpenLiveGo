package desktop

import (
	"bytes"
	"testing"
)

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

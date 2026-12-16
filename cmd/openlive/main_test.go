package main

import (
	"bytes"
	"strings"
	"testing"

	"github.com/cv-superding/OpenLiveGo/internal/live"
)

func TestDefaultToOfflineAndExplicitPaidMode(t *testing.T) {
	for _, tt := range []struct {
		args          []string
		paid, invalid bool
	}{
		{nil, false, false}, {[]string{"--offline", "--manual-chat"}, false, false}, {[]string{"--dry-run"}, true, false}, {[]string{"--dry-run", "--offline"}, false, true}, {[]string{"--dry-run", "unrecognized"}, false, true},
	} {
		opt, err := parse(tt.args)
		if (err != nil) != tt.invalid || err == nil && opt.live.Online != tt.paid {
			t.Errorf("%v: %v", tt.args, err)
		}
	}
}
func TestWindowsDoubleClickUsesLauncherNotBrowser(t *testing.T) {
	for _, tc := range []struct {
		args                      []string
		windows, desktop, browser bool
	}{
		{nil, true, true, false},
		{nil, false, false, false},
		{[]string{"-desktop", "-root", "测试副本"}, true, true, false},
		{[]string{"-offline", "-root", "."}, true, false, false},
		{[]string{"-tts", "tone", "-open"}, true, false, true},
	} {
		o, err := parse(launchArgs(tc.args, tc.windows))
		if err != nil || o.live.Online || o.live.PaidMedia || o.desktop != tc.desktop || o.open != tc.browser {
			t.Fatalf("windows=%t args=%v: %+v, err=%v", tc.windows, tc.args, o, err)
		}
		if o.desktop && o.browserTarget("http://localhost/", nil) != "" {
			t.Fatal("desktop started browser")
		}
	}
	for _, flag := range []string{"-open", "-preset", "-stdin", "-dry-run", "-paid-media", "-allow-update-check"} {
		if _, err := parse([]string{"-desktop", flag}); err == nil {
			t.Fatal("ambiguous desktop arguments", flag)
		}
	}
}

func TestPresetOnlyChoosesPreviewNotBilling(t *testing.T) {
	opt, err := parse([]string{"-preset"})
	if err != nil || !opt.preset || opt.live.Online {
		t.Fatal(opt, err)
	}
	if target := opt.browserTarget("http://localhost:8765/", map[string]any{"hostMode": "live", "openPreview": true, "openObs": true}); target != "http://localhost:8765/overlay/preview/?avatar" {
		t.Fatal(target)
	}
	if target := opt.browserTarget("http://localhost:8765/", map[string]any{"hostMode": "live", "openPreview": false}); target != "" {
		t.Fatal(target)
	}
}

func TestJSONLRejectsInvalidLinesWithoutPrintingPayloads(t *testing.T) {
	var events []live.Event
	var log bytes.Buffer
	err := readEvents(strings.NewReader(`not-a-secret-should-not-log
{"kind":"danmaku","name":"阿明","text":"你好"}
{"kind":"delete","ids":["1"]}`), &log, func(ev live.Event) error { events = append(events, ev); return nil })
	if err != nil || len(events) != 2 || events[0].Name != "阿明" || events[1].IDs[0] != "1" || log.Len() == 0 || strings.Contains(log.String(), "secret") {
		t.Fatal(events, err, log.String())
	}
}

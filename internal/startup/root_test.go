package startup

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func putMarker(t *testing.T, root, marker string) {
	t.Helper()
	path := filepath.Join(root, marker)
	if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte("fixture"), 0600); err != nil {
		t.Fatal(err)
	}
}

func TestProjectRootForBothExecutables(t *testing.T) {
	for _, test := range []struct{ exe, marker string }{
		{"OpenLiveGo.exe", "dafeiyu-vtuber/config.yaml"},
		{"OpenLiveGo-pet.exe", "assets/chibi/chibi_base.png"},
	} {
		t.Run(test.exe, func(t *testing.T) {
			root := filepath.Join(t.TempDir(), "大肥鱼 测试")
			build := filepath.Join(root, "build")
			if err := os.MkdirAll(build, 0700); err != nil {
				t.Fatal(err)
			}
			putMarker(t, root, test.marker)
			t.Chdir(build)
			exe := filepath.Join(build, test.exe)
			if got, err := findRoot(exe, test.marker); err != nil || got != root {
				t.Fatalf("double click in build: root=%q, error=%v", got, err)
			}
			// A shortcut can start in another project. Use the EXE's own assets.
			elsewhere := t.TempDir()
			putMarker(t, elsewhere, test.marker)
			t.Chdir(elsewhere)
			if got, err := findRoot(exe, test.marker); err != nil || got != root {
				t.Fatalf("shortcut: root=%q, error=%v", got, err)
			}
			putMarker(t, build, test.marker)
			if got, err := findRoot(exe, test.marker); err != nil || got != build {
				t.Fatalf("assets next to EXE: root=%q, error=%v", got, err)
			}
		})
	}
}

func TestRootExecutablePrefersItsOwnResourcesFromUnrelatedCWD(t *testing.T) {
	const marker = "dafeiyu-vtuber/config.yaml"
	root := filepath.Join(t.TempDir(), "大肥鱼 测试")
	putMarker(t, root, marker)
	elsewhere := t.TempDir()
	putMarker(t, elsewhere, marker)
	t.Chdir(elsewhere)
	if got, err := findRoot(filepath.Join(root, "OpenLiveGo.exe"), marker); err != nil || got != root {
		t.Fatalf("root EXE shortcut: root=%q, error=%v", got, err)
	}
}

func TestGoRunExplicitRootAndMissingAssets(t *testing.T) {
	const marker = "dafeiyu-vtuber/config.yaml"
	cwd := t.TempDir()
	t.Chdir(cwd)
	exe := filepath.Join(t.TempDir(), "host.exe")
	if _, err := findRoot(exe, marker); err == nil || !strings.Contains(err.Error(), "-root") || !strings.Contains(err.Error(), "config.yaml") || !strings.Contains(err.Error(), "EXE 与配置、资源目录放在同一目录") {
		t.Fatalf("missing project must include recovery instructions: %v", err)
	}
	putMarker(t, cwd, marker)
	if got, err := findRoot(exe, marker); err != nil || got != cwd {
		t.Fatalf("go run: root=%q, error=%v", got, err)
	}
	for _, override := range []string{".", "missing-project"} {
		if got, err := Root(override, marker); err != nil || got != override {
			t.Fatalf("explicit -root %q was silently replaced with %q: %v", override, got, err)
		}
	}
}

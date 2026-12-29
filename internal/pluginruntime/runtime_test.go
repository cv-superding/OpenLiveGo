package pluginruntime

import (
	"context"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func buildGuest(t *testing.T) []byte {
	t.Helper()
	out := filepath.Join(t.TempDir(), "guest.wasm")
	cmd := exec.Command("go", "build", "-trimpath", "-buildmode=c-shared", "-o", out, "./testdata/guest")
	cmd.Env = append(os.Environ(), "GOOS=wasip1", "GOARCH=wasm", "CGO_ENABLED=0", "GOTOOLCHAIN=local", "GOWORK=off")
	if data, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("build real Go guest: %v\n%s", err, data)
	}
	data, err := os.ReadFile(out)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

func TestRealGoGuestLifecycleAndCapabilities(t *testing.T) {
	wasm := buildGuest(t)
	for cycle := 0; cycle < 2; cycle++ {
		var calls int
		instance, err := Open(context.Background(), wasm, Options{Timeout: time.Second, Call: func(ctx context.Context, method string, payload json.RawMessage) (any, error) {
			calls++
			if method != "offer" || !strings.Contains(string(payload), "hello") {
				t.Fatalf("unexpected call %s %s", method, payload)
			}
			return true, nil
		}})
		if err != nil {
			t.Fatal(err)
		}
		result, err := instance.Event(context.Background(), json.RawMessage(`{"kind":"hello"}`))
		if err != nil || string(result) != `{"accepted":true}` || calls != 1 {
			t.Fatalf("event: %s, %v, calls=%d", result, err, calls)
		}
		result, err = instance.Event(context.Background(), json.RawMessage(`{"kind":"environment"}`))
		if err != nil || string(result) != `{"env":"","file":false}` {
			t.Fatalf("sandbox defaults: %s %v", result, err)
		}
		if err := instance.Close(context.Background()); err != nil {
			t.Fatal(err)
		}
		if _, err := instance.Event(context.Background(), json.RawMessage(`{}`)); err == nil {
			t.Fatal("closed instance accepted event")
		}
	}
}

func TestGuestTimeoutClosesOnlyThatInstance(t *testing.T) {
	wasm := buildGuest(t)
	instance, err := Open(context.Background(), wasm, Options{Timeout: time.Second})
	if err != nil {
		t.Fatal(err)
	}
	defer instance.Close(context.Background())
	ctx, cancel := context.WithTimeout(context.Background(), 50*time.Millisecond)
	defer cancel()
	if _, err := instance.Event(ctx, json.RawMessage(`{"kind":"loop"}`)); err == nil {
		t.Fatal("infinite guest did not time out")
	}
	if _, err := instance.Event(context.Background(), json.RawMessage(`{}`)); err == nil {
		t.Fatal("timed-out instance was reused")
	}
}

func TestCompileValidationNeverExecutesGuest(t *testing.T) {
	if err := Validate(context.Background(), []byte{0, 97, 115, 109, 1, 0, 0, 0}); err == nil {
		t.Fatal("module without ABI accepted")
	}
	if err := Validate(context.Background(), buildGuest(t)); err != nil {
		t.Fatal(err)
	}
}

// importedFunctionGuest is a small reactor with valid ABI exports and one
// unused function import. It has no start section or guest-side effects.
func importedFunctionGuest(module, name string, params, results []byte) []byte {
	wasm := []byte{0, 97, 115, 109, 1, 0, 0, 0}
	text := func(s string) []byte { return append([]byte{byte(len(s))}, s...) }
	section := func(id byte, data []byte) {
		// All sections in this fixed fixture fit in a single-byte ULEB128.
		wasm = append(wasm, id, byte(len(data)))
		wasm = append(wasm, data...)
	}
	types := []byte{5,
		0x60, 0, 1, 0x7f, // () -> i32: ABI version
		0x60, 1, 0x7f, 1, 0x7f, // (i32) -> i32: alloc
		0x60, 2, 0x7f, 0x7f, 1, 0x7e, // (i32, i32) -> i64: event
		0x60, byte(len(params)),
	}
	types = append(types, params...)
	types = append(types, byte(len(results)))
	types = append(types, results...)
	types = append(types, 0x60, 0, 0) // () -> (): reactor initializer
	section(1, types)
	imports := append([]byte{1}, text(module)...)
	imports = append(imports, text(name)...)
	section(2, append(imports, 0, 3)) // function import with type 3
	section(3, []byte{4, 0, 1, 2, 4})
	section(5, []byte{1, 1, 1, 1}) // one memory, min=max=one page
	exports := []byte{5}
	for _, export := range []struct {
		name        string
		kind, index byte
	}{
		{"memory", 2, 0},
		{"openlive_abi_version", 0, 1},
		{"openlive_alloc", 0, 2},
		{"openlive_event", 0, 3},
		{"_initialize", 0, 4},
	} {
		exports = append(exports, text(export.name)...)
		exports = append(exports, export.kind, export.index)
	}
	section(7, exports)
	section(10, []byte{4, 4, 0, 0x41, 1, 0x0b, 4, 0, 0x41, 8, 0x0b, 4, 0, 0x42, 0, 0x0b, 2, 0, 0x0b})
	return wasm
}

func TestValidationChecksFunctionImportSignatures(t *testing.T) {
	const i32, i64 = 0x7f, 0x7e
	for _, tc := range []struct {
		name, module, function string
		params, results        []byte
		valid                  bool
	}{
		{"host call", "openlive_v1", "call", []byte{i32, i32, i32, i32}, []byte{i32}, true},
		{"host parameter mismatch", "openlive_v1", "call", []byte{i64, i32, i32, i32}, []byte{i32}, false},
		{"host result mismatch", "openlive_v1", "call", []byte{i32, i32, i32, i32}, []byte{i64}, false},
		{"WASI function", "wasi_snapshot_preview1", "sched_yield", nil, []byte{i32}, true},
		{"WASI void result", "wasi_snapshot_preview1", "proc_exit", []byte{i32}, nil, true},
		{"unknown WASI function", "wasi_snapshot_preview1", "missing", nil, nil, false},
		{"WASI parameter mismatch", "wasi_snapshot_preview1", "fd_write", nil, []byte{i32}, false},
		{"WASI result mismatch", "wasi_snapshot_preview1", "sched_yield", nil, []byte{i64}, false},
		{"unknown module", "unknown", "call", nil, nil, false},
		{"unknown host function", "openlive_v1", "missing", nil, nil, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			wasm := importedFunctionGuest(tc.module, tc.function, tc.params, tc.results)
			instance, openErr := Open(t.Context(), wasm, Options{})
			if instance != nil {
				defer instance.Close(context.Background())
			}
			if (openErr == nil) != tc.valid {
				t.Fatalf("fixture link result: %v, want valid=%v", openErr, tc.valid)
			}
			if err := Validate(t.Context(), wasm); (err == nil) != tc.valid {
				t.Errorf("Validate returned %v, want valid=%v (Open returned %v)", err, tc.valid, openErr)
			}
		})
	}
}

func TestRejectInvalidModuleAndInput(t *testing.T) {
	if _, err := Open(context.Background(), []byte("not wasm"), Options{}); err == nil {
		t.Fatal("invalid WASM accepted")
	}
	instance, err := Open(context.Background(), buildGuest(t), Options{})
	if err != nil {
		t.Fatal(err)
	}
	defer instance.Close(context.Background())
	if _, err := instance.Event(context.Background(), json.RawMessage(`broken`)); err == nil {
		t.Fatal("invalid JSON sent to guest")
	}
	if result, err := instance.Event(context.Background(), json.RawMessage(`{"kind":"hello"}`)); err != nil || !strings.Contains(string(result), "plugin handler failed") {
		t.Fatalf("host capabilities defaulted to allowed: %s %v", result, err)
	}
}

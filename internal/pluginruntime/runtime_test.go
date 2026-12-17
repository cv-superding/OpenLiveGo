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

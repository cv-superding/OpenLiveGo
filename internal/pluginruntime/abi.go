// Package pluginruntime hosts capability-limited WASI reactor plugins.
package pluginruntime

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"sync"
	"time"

	"github.com/tetratelabs/wazero"
	"github.com/tetratelabs/wazero/api"
	"github.com/tetratelabs/wazero/imports/wasi_snapshot_preview1"
)

const (
	ABIVersion       = 1
	DefaultMemoryMiB = 32
	MaxMessageBytes  = 32 << 10
	MaxModuleBytes   = 16 << 20
)

// CallFunc must enforce grants and be bounded and context-aware. Guests cannot
// access a host capability unless the embedder supplies this handler.
type CallFunc func(context.Context, string, json.RawMessage) (any, error)

type Options struct {
	Timeout   time.Duration
	MemoryMiB uint32
	Call      CallFunc
}

type Instance struct {
	mu          sync.Mutex
	r           wazero.Runtime
	mod         api.Module
	call        CallFunc
	defaultCall CallFunc
	timeout     time.Duration
	running     bool
	calls       int
	closed      bool
}

var compileSlots = make(chan struct{}, 2)

// Validate compiles and checks the ABI without instantiating a module or running
// its start section, Go init functions, reactor initializer or event handler.
func Validate(ctx context.Context, wasm []byte) error {
	if len(wasm) < 8 || len(wasm) > MaxModuleBytes {
		return errors.New("WASM 插件大小无效")
	}
	select {
	case compileSlots <- struct{}{}:
	case <-ctx.Done():
		return ctx.Err()
	}
	defer func() { <-compileSlots }()
	r := wazero.NewRuntimeWithConfig(ctx, wazero.NewRuntimeConfigInterpreter().WithMemoryLimitPages(DefaultMemoryMiB*16))
	defer r.Close(context.Background())
	compiled, err := r.CompileModule(ctx, wasm)
	if err != nil {
		return errors.New("WASM 模块验证失败")
	}
	defer compiled.Close(ctx)
	// Compile only host metadata: validation must never instantiate the guest.
	wasi, err := wasi_snapshot_preview1.NewBuilder(r).Compile(ctx)
	if err != nil {
		return err
	}
	defer wasi.Close(ctx)
	return validateCompiled(compiled, wasi.ExportedFunctions())
}

func validateCompiled(compiled wazero.CompiledModule, wasiFunctions map[string]api.FunctionDefinition) error {
	for name, sig := range map[string]struct{ in, out []api.ValueType }{
		"openlive_abi_version": {nil, []api.ValueType{api.ValueTypeI32}},
		"openlive_alloc":       {[]api.ValueType{api.ValueTypeI32}, []api.ValueType{api.ValueTypeI32}},
		"openlive_event":       {[]api.ValueType{api.ValueTypeI32, api.ValueTypeI32}, []api.ValueType{api.ValueTypeI64}},
		"_initialize":          {nil, nil},
	} {
		def := compiled.ExportedFunctions()[name]
		if def == nil || !slices.Equal(def.ParamTypes(), sig.in) || !slices.Equal(def.ResultTypes(), sig.out) {
			return errors.New("WASM 插件 ABI 导出无效: " + name)
		}
	}
	if compiled.ExportedMemories()["memory"] == nil || len(compiled.ImportedMemories()) > 0 {
		return errors.New("WASM 内存导出或导入无效")
	}
	for _, fn := range compiled.ImportedFunctions() {
		module, name, _ := fn.Import()
		var in, out []api.ValueType
		switch {
		case module == "wasi_snapshot_preview1":
			def := wasiFunctions[name]
			if def == nil {
				return errors.New("WASM 请求未开放的宿主函数")
			}
			in, out = def.ParamTypes(), def.ResultTypes()
		case module == "openlive_v1" && name == "call":
			in = []api.ValueType{api.ValueTypeI32, api.ValueTypeI32, api.ValueTypeI32, api.ValueTypeI32}
			out = []api.ValueType{api.ValueTypeI32}
		default:
			return errors.New("WASM 请求未开放的宿主模块")
		}
		if !slices.Equal(fn.ParamTypes(), in) || !slices.Equal(fn.ResultTypes(), out) {
			return errors.New("WASM 宿主函数签名无效: " + module + "." + name)
		}
	}
	return nil
}

func Open(ctx context.Context, wasm []byte, opts Options) (_ *Instance, err error) {
	if len(wasm) < 8 || len(wasm) > MaxModuleBytes {
		return nil, errors.New("WASM 插件大小无效")
	}
	if opts.Timeout <= 0 || opts.Timeout > 2*time.Second {
		opts.Timeout = 500 * time.Millisecond
	}
	if opts.MemoryMiB == 0 || opts.MemoryMiB > 128 {
		opts.MemoryMiB = DefaultMemoryMiB
	}
	i := &Instance{call: opts.Call, defaultCall: opts.Call, timeout: opts.Timeout}
	i.r = wazero.NewRuntimeWithConfig(ctx, wazero.NewRuntimeConfig().
		WithMemoryLimitPages(opts.MemoryMiB*16).WithCloseOnContextDone(true))
	defer func() {
		if err != nil {
			i.r.Close(context.Background())
		}
	}()
	if _, err = wasi_snapshot_preview1.Instantiate(ctx, i.r); err != nil {
		return nil, err
	}
	if _, err = i.r.NewHostModuleBuilder("openlive_v1").NewFunctionBuilder().
		WithFunc(i.hostCall).Export("call").Instantiate(ctx); err != nil {
		return nil, err
	}
	select {
	case compileSlots <- struct{}{}:
	case <-ctx.Done():
		return nil, ctx.Err()
	}
	compiled, err := i.r.CompileModule(ctx, wasm)
	<-compileSlots
	if err != nil {
		return nil, fmt.Errorf("compile WASM: %w", err)
	}
	defer compiled.Close(ctx)
	if err := validateCompiled(compiled, i.r.Module(wasi_snapshot_preview1.ModuleName).ExportedFunctionDefinitions()); err != nil {
		return nil, err
	}
	initCtx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	// No inherited environment, arguments, stdio, network or filesystem preopens.
	i.mod, err = i.r.InstantiateModule(initCtx, compiled, wazero.NewModuleConfig().
		WithStartFunctions("_initialize").WithSysWalltime().WithSysNanotime())
	if err != nil {
		return nil, fmt.Errorf("initialize WASM: %w", err)
	}
	result, err := i.mod.ExportedFunction("openlive_abi_version").Call(initCtx)
	if err != nil || len(result) != 1 || uint32(result[0]) != ABIVersion || i.mod.Memory() == nil {
		return nil, errors.New("WASM 插件 ABI 版本或内存无效")
	}
	return i, nil
}

// Event serializes a bounded message, copying output before any further guest
// execution. The SDK owns and reuses its buffers; host memory is never exposed.
func (i *Instance) Event(ctx context.Context, payload json.RawMessage) (json.RawMessage, error) {
	return i.EventWithCall(ctx, payload, i.defaultCall)
}

// EventWithCall scopes host capabilities to the event's activation and sources.
func (i *Instance) EventWithCall(ctx context.Context, payload json.RawMessage, call CallFunc) (json.RawMessage, error) {
	if len(payload) == 0 || len(payload) > MaxMessageBytes || !json.Valid(payload) {
		return nil, errors.New("插件事件 JSON 无效或超长")
	}
	i.mu.Lock()
	defer i.mu.Unlock()
	previous := i.call
	i.call = call
	defer func() { i.call = previous }()
	if i.closed || i.mod.IsClosed() {
		return nil, errors.New("插件实例已关闭")
	}
	ctx, cancel := context.WithTimeout(ctx, i.timeout)
	defer cancel()
	i.running, i.calls = true, 0
	defer func() { i.running = false }()
	ptr, err := i.mod.ExportedFunction("openlive_alloc").Call(ctx, uint64(len(payload)))
	if err != nil || len(ptr) != 1 || !i.mod.Memory().Write(uint32(ptr[0]), payload) {
		return nil, errors.New("WASM 插件输入分配失败")
	}
	result, err := i.mod.ExportedFunction("openlive_event").Call(ctx, ptr[0], uint64(len(payload)))
	if err != nil {
		return nil, fmt.Errorf("WASM 插件事件失败: %w", err)
	}
	outPtr, outLen := uint32(result[0]), uint32(result[0]>>32)
	if outLen == 0 || outLen > MaxMessageBytes {
		return nil, errors.New("WASM 插件响应超长或为空")
	}
	view, ok := i.mod.Memory().Read(outPtr, outLen)
	if !ok || !json.Valid(view) {
		return nil, errors.New("WASM 插件响应越界或 JSON 无效")
	}
	return bytes.Clone(view), nil
}

func (i *Instance) hostCall(ctx context.Context, mod api.Module, ptr, size, reply, capacity uint32) uint32 {
	if !i.running || i.calls >= 16 || size == 0 || size > MaxMessageBytes || capacity > MaxMessageBytes {
		return 0
	}
	i.calls++
	data, ok := mod.Memory().Read(ptr, size)
	if !ok {
		return 0
	}
	var request struct {
		Method  string          `json:"method"`
		Payload json.RawMessage `json:"payload"`
	}
	var result any
	err := json.Unmarshal(bytes.Clone(data), &request)
	if err == nil && len(request.Method) <= 64 && json.Valid(request.Payload) && i.call != nil {
		result, err = i.call(ctx, request.Method, request.Payload)
	} else {
		err = errors.New("invalid or ungranted capability")
	}
	response := map[string]any{"ok": err == nil, "result": result}
	if err != nil {
		// Errors can contain secrets or raw upstream bodies; never cross the ABI.
		response = map[string]any{"ok": false, "error": "capability denied or failed"}
	}
	encoded, err := json.Marshal(response)
	if err != nil || len(encoded) > int(capacity) || !mod.Memory().Write(reply, encoded) {
		return 0
	}
	return uint32(len(encoded))
}

func (i *Instance) Close(ctx context.Context) error {
	// Closing the runtime interrupts guest execution before taking the call lock.
	err := i.r.Close(ctx)
	i.mu.Lock()
	i.closed = true
	i.mu.Unlock()
	return err
}

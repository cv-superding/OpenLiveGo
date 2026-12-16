//go:build wasip1 && wasm

package plugin

import (
	"encoding/json"
	"unsafe"
)

var input, output, requestBuffer, replyBuffer [MaxMessageBytes]byte

//go:wasmimport openlive_v1 call
func hostCall(ptr, size, reply, capacity uint32) uint32

func address(p *byte) uint32 { return uint32(uintptr(unsafe.Pointer(p))) }

func callHost(data []byte) []byte {
	copy(requestBuffer[:], data)
	n := hostCall(address(&requestBuffer[0]), uint32(len(data)), address(&replyBuffer[0]), MaxMessageBytes)
	if n == 0 || n > MaxMessageBytes {
		return nil
	}
	return replyBuffer[:n]
}

//go:wasmexport openlive_abi_version
func abiVersion() uint32 { return ABIVersion }

//go:wasmexport openlive_alloc
func allocate(size uint32) uint32 {
	if size > MaxMessageBytes {
		return 0
	}
	return address(&input[0])
}

//go:wasmexport openlive_event
func event(ptr, size uint32) (pair uint64) {
	defer func() {
		if recover() != nil {
			pair = encode(map[string]any{"error": "plugin panic"})
		}
	}()
	if ptr != address(&input[0]) || size == 0 || size > MaxMessageBytes || handler == nil {
		return encode(map[string]any{"error": "invalid event"})
	}
	var e Event
	if json.Unmarshal(input[:size], &e) != nil {
		return encode(map[string]any{"error": "invalid event"})
	}
	result, err := handler(e)
	if err != nil {
		return encode(map[string]any{"error": "plugin handler failed"})
	}
	return encode(result)
}

func encode(value any) uint64 {
	data, err := json.Marshal(value)
	if err != nil || len(data) > MaxMessageBytes {
		data = []byte(`{"error":"invalid plugin output"}`)
	}
	copy(output[:], data)
	return uint64(address(&output[0])) | uint64(len(data))<<32
}

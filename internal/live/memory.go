package live

import "net/http"

func (s *Server) memoryState() object {
	if s.memory == nil {
		return object{"enabled": false}
	}
	data := s.memory.Snapshot()
	data["enabled"] = true
	return data
}

func (s *Server) clearMemory(w http.ResponseWriter, r *http.Request) {
	var req struct{ Confirm bool }
	if !decodeJSON(w, r, &req) {
		return
	}
	if !req.Confirm {
		reject(w, 400, "请先确认清除本地记忆")
		return
	}
	s.mu.Lock()
	available := s.since == nil && s.memory != nil
	var err error
	if available {
		err = s.memory.Clear()
	}
	s.mu.Unlock()
	if !available {
		reject(w, 409, "仅在已启用记忆且结束彩排后可清除")
		return
	}
	if err != nil {
		reject(w, 409, "清除失败，请检查文件是否已更改或被占用")
		return
	}
	respond(w, 200, object{"ok": true})
}

package media

import (
	"context"
	"errors"
	"fmt"
	"io/fs"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode/utf8"
)

type generation struct {
	placement
	Kind   string `json:"kind"`
	Prompt string `json:"prompt"`
	Size   string `json:"size"`
	Width  int    `json:"width"`
	Height int    `json:"height"`
}

func (g *generation) validate() bool {
	g.Prompt = strings.TrimSpace(g.Prompt)
	if !g.placement.valid() || g.Prompt == "" || utf8.RuneCountInString(g.Prompt) > 2000 {
		return false
	}
	switch g.Kind {
	case "image":
		w, h, ok := strings.Cut(g.Size, "x")
		width, errW := strconv.Atoi(w)
		height, errH := strconv.Atoi(h)
		return ok && errW == nil && errH == nil && width >= 256 && width <= 2048 && height >= 256 && height <= 2048 &&
			g.Size == fmt.Sprintf("%dx%d", width, height)
	case "video":
		// Match web.py: bound each dimension, then round down to even.
		g.Width = min(1920, max(256, g.Width)) &^ 1
		g.Height = min(1920, max(256, g.Height)) &^ 1
		return true
	default:
		return false
	}
}

// One in-flight operation, with independent minimum start intervals. A failed
// or interrupted request may already have been billed, so never refund its slot.
type cooldown struct {
	mu           sync.Mutex
	busy         bool
	image, video time.Time
}

func (c *cooldown) begin(kind string) bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	next, gap := &c.image, 150*time.Second
	if kind == "video" {
		next, gap = &c.video, 300*time.Second
	}
	now := time.Now()
	if c.busy || now.Before(*next) {
		return false
	}
	c.busy = true
	*next = now.Add(gap)
	return true
}

func (c *cooldown) end() {
	c.mu.Lock()
	c.busy = false
	c.mu.Unlock()
}

func (s *Service) generate(w http.ResponseWriter, r *http.Request) {
	a := s.agnes
	if a == nil {
		reject(w, 403, "未启用付费生成或 Agnes 配置无效")
		return
	}
	g := generation{placement: defaultPlacement(), Kind: "image", Size: "1024x768", Width: 1280, Height: 720}
	if !decode(w, r, &g) {
		return
	}
	if !g.validate() || (s.AllowPrompt != nil && !s.AllowPrompt(g.Prompt)) {
		reject(w, 400, "请检查素材类型、提示词、尺寸和显示参数")
		return
	}
	ctx := r.Context()
	if ctx.Err() != nil {
		generationError(w, ctx.Err())
		return
	}
	if !a.cooldown.begin(g.Kind) {
		reject(w, 429, "正在生成或冷却中，请稍后再试")
		return
	}
	defer a.cooldown.end()
	// Ensure we can open the destination before sending any paid request.
	if !filepath.IsAbs(s.dir) {
		reject(w, 500, "素材目录无效")
		return
	}
	if err := os.MkdirAll(s.dir, 0700); err != nil && !errors.Is(err, fs.ErrExist) {
		reject(w, 500, "无法创建素材目录")
		return
	}
	root, err := s.openDir()
	if err != nil {
		reject(w, 500, "无法打开素材目录")
		return
	}
	defer root.Close()
	address, err := a.create(ctx, g)
	if err != nil {
		generationError(w, err)
		return
	}
	name, err := a.download(ctx, root, address, g.Kind)
	if err != nil {
		generationError(w, err)
		return
	}
	if ctx.Err() != nil {
		_ = root.Remove(name)
		generationError(w, ctx.Err())
		return
	}
	u := prefix + name
	s.show(u, g.Kind, g.placement)
	reply(w, 200, map[string]any{"ok": true, "url": u, "kind": g.Kind, "name": name, "message": "已生成并贴到画面"})
}

// Upstream errors can contain signed URLs, prompts, or authorization details.
func generationError(w http.ResponseWriter, err error) {
	switch {
	case errors.Is(err, context.DeadlineExceeded):
		reject(w, 504, "素材生成或下载超时")
	case errors.Is(err, context.Canceled):
		reject(w, 408, "生成已取消")
	default:
		reject(w, 502, "素材生成或下载失败")
	}
}

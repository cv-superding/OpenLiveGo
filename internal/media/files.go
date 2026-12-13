package media

import (
	"bytes"
	"context"
	"errors"
	"image"
	_ "image/jpeg"
	_ "image/png"
	"io"
	"io/fs"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"unicode"
)

const prefix = "/overlay/media/"

var mediaTypes = map[string]string{
	".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
	".mp4": "video/mp4", ".webm": "video/webm",
}

type item struct {
	URL   string `json:"url"`
	Name  string `json:"name"`
	Kind  string `json:"kind"`
	Size  int64  `json:"size"`
	MTime int64  `json:"mtime"`
}

func maxBytes(kind string) int64 {
	if kind == "video" {
		return 128 << 20
	}
	return 20 << 20
}

func validName(name string) bool {
	return fs.ValidPath(name) && filepath.IsLocal(name) && !strings.HasPrefix(name, ".") &&
		!strings.ContainsAny(name, `/\:%?#`) && strings.IndexFunc(name, unicode.IsControl) == -1 &&
		mediaTypes[strings.ToLower(filepath.Ext(name))] != ""
}

// The directory is supplied by the host; its parent is trusted, but media
// itself and the individual entries must not be symlinks.
func (s *Service) openDir() (*os.Root, error) {
	if !filepath.IsAbs(s.dir) {
		return nil, fs.ErrInvalid
	}
	info, err := os.Lstat(s.dir)
	if err != nil {
		return nil, err
	}
	if !info.IsDir() {
		return nil, fs.ErrInvalid
	}
	root, err := os.OpenRoot(s.dir)
	if err != nil {
		return nil, err
	}
	if opened, err := root.Stat("."); err != nil || !os.SameFile(info, opened) {
		root.Close()
		return nil, fs.ErrInvalid
	}
	return root, nil
}

// Check the container and image dimensions, never decode full frames.
func matches(f *os.File, content string) bool {
	if strings.HasPrefix(content, "image/") {
		cfg, format, err := image.DecodeConfig(io.LimitReader(f, 1<<20))
		return err == nil && "image/"+format == content && cfg.Width > 0 && cfg.Height > 0 &&
			int64(cfg.Width)*int64(cfg.Height) <= 40_000_000
	}
	var buf [512]byte
	n, _ := io.ReadFull(f, buf[:])
	return http.DetectContentType(buf[:n]) == content &&
		(content != "video/webm" || bytes.Contains(buf[:n], []byte("\x42\x82\x84webm")))
}

func openChecked(root *os.Root, info fs.FileInfo) (*os.File, string, error) {
	name := info.Name()
	content := mediaTypes[strings.ToLower(filepath.Ext(name))]
	kind, _, _ := strings.Cut(content, "/")
	if !validName(name) || !info.Mode().IsRegular() || info.Size() <= 0 || info.Size() > maxBytes(kind) {
		return nil, "", fs.ErrInvalid
	}
	f, err := root.Open(name)
	if err != nil {
		return nil, "", err
	}
	opened, err := f.Stat()
	if err != nil || !os.SameFile(info, opened) || opened.Size() != info.Size() || !matches(f, content) {
		f.Close()
		return nil, "", fs.ErrInvalid
	}
	return f, content, nil
}

func inspect(root *os.Root, info fs.FileInfo) (item, bool) {
	f, content, err := openChecked(root, info)
	if err != nil {
		return item{}, false
	}
	f.Close()
	name := info.Name()
	kind, _, _ := strings.Cut(content, "/")
	return item{prefix + url.PathEscape(name), name, kind, info.Size(), info.ModTime().Unix()}, true
}

// ServeFile applies the catalog's restrictions even to direct requests. Serve
// the very same file descriptor whose header we checked, including range reads.
func (s *Service) ServeFile(w http.ResponseWriter, r *http.Request) {
	name := strings.TrimPrefix(r.URL.Path, prefix)
	if !validName(name) {
		http.NotFound(w, r)
		return
	}
	root, err := s.openDir()
	if err != nil {
		http.NotFound(w, r)
		return
	}
	defer root.Close()
	info, err := root.Lstat(name)
	if err != nil {
		http.NotFound(w, r)
		return
	}
	f, content, err := openChecked(root, info)
	if err != nil {
		http.NotFound(w, r)
		return
	}
	defer f.Close()
	w.Header().Set("Content-Type", content)
	http.ServeContent(w, r, name, info.ModTime(), f)
}

func (s *Service) lookup(name string) (item, bool) {
	root, err := s.openDir()
	if err != nil {
		return item{}, false
	}
	defer root.Close()
	info, err := root.Lstat(name)
	if err != nil {
		return item{}, false
	}
	return inspect(root, info)
}

func (s *Service) list(ctx context.Context) ([]item, error) {
	items := make([]item, 0, 40)
	root, err := s.openDir()
	if errors.Is(err, fs.ErrNotExist) {
		return items, nil
	}
	if err != nil {
		return nil, err
	}
	defer root.Close()
	entries, err := fs.ReadDir(root.FS(), ".")
	if err != nil {
		return nil, err
	}
	var files []fs.FileInfo
	for _, entry := range entries {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		if entry.Type().IsRegular() && validName(entry.Name()) {
			if info, err := root.Lstat(entry.Name()); err == nil {
				files = append(files, info)
			}
		}
	}
	sort.SliceStable(files, func(i, j int) bool { return files[i].ModTime().After(files[j].ModTime()) })
	for _, info := range files {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		if it, ok := inspect(root, info); ok {
			items = append(items, it)
			if len(items) == cap(items) {
				break
			}
		}
	}
	return items, nil
}

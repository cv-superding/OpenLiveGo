package music

import (
	"crypto/sha1"
	"fmt"
	"io/fs"
	"net/http"
	"net/url"
	"os"
	"path"
	"path/filepath"
	"strings"
	"time"
)

var audioTypes = map[string]string{
	".mp3": "audio/mpeg", ".flac": "audio/flac", ".wav": "audio/wav", ".ogg": "audio/ogg",
	".m4a": "audio/mp4", ".aac": "audio/aac", ".opus": "audio/ogg", ".webm": "audio/webm",
}

type track struct {
	id, name, title, artist, url string
}

func (s track) metadata() map[string]any {
	return map[string]any{"id": s.id, "name": s.name, "title": s.title, "artist": s.artist}
}

func audioType(rel string) string {
	if !fs.ValidPath(rel) || strings.ContainsAny(rel, "\\:\x00") || path.Base(rel) == path.Ext(rel) {
		return ""
	}
	return audioTypes[strings.ToLower(path.Ext(rel))]
}

func newTrack(rel string) track {
	name := strings.TrimSpace(strings.TrimSuffix(path.Base(rel), path.Ext(rel)))
	// Python's quote leaves slashes (but not literal plus signs) unescaped.
	escaped := strings.ReplaceAll(strings.ReplaceAll(url.QueryEscape(rel), "+", "%20"), "%2F", "/")
	s := track{id: fmt.Sprintf("%x", sha1.Sum([]byte(rel)))[:12], name: name, title: name, url: "/music/" + escaped}
	for _, sep := range []string{" - ", " – ", "—", " -"} {
		if left, right, ok := strings.Cut(name, sep); ok {
			left, right = strings.TrimSpace(left), strings.TrimSpace(right)
			if left != "" && right != "" {
				s.artist, s.title = left, right
			}
			break
		}
	}
	return s
}

func (p *Player) refresh(force bool) {
	if !force && time.Since(p.scanAt) < 20*time.Second {
		return
	}
	p.scanAt = time.Now()
	p.tracks = nil
	root, err := os.OpenRoot(p.dir)
	if err != nil {
		return
	}
	defer root.Close()
	fs.WalkDir(root.FS(), ".", func(rel string, d fs.DirEntry, err error) error {
		if err == nil && d.Type().IsRegular() && audioType(rel) != "" {
			p.tracks = append(p.tracks, newTrack(rel))
		}
		return nil
	})
}

// ServeHTTP serves GET and HEAD on the full /music/... path, including ranges.
func (p *Player) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		w.Header().Set("Allow", "GET, HEAD")
		http.Error(w, "Method Not Allowed", http.StatusMethodNotAllowed)
		return
	}
	rel, ok := strings.CutPrefix(r.URL.Path, "/music/")
	mime := audioType(rel)
	if !ok || mime == "" {
		http.NotFound(w, r)
		return
	}
	// Root confines the actual open even if a directory is replaced by a link.
	root, err := os.OpenRoot(p.dir)
	if err != nil {
		http.NotFound(w, r)
		return
	}
	defer root.Close()
	name := filepath.FromSlash(rel)
	info, err := root.Lstat(name)
	if err != nil || !info.Mode().IsRegular() {
		http.NotFound(w, r)
		return
	}
	file, err := root.Open(name)
	if err != nil {
		http.NotFound(w, r)
		return
	}
	defer file.Close()
	w.Header().Set("Content-Type", mime)
	http.ServeContent(w, r, rel, info.ModTime(), file)
}

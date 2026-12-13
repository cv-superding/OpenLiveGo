package media

import (
	"bufio"
	"context"
	"crypto/rand"
	"fmt"
	"io"
	"mime"
	"net"
	"net/http"
	"net/url"
	"os"
	"strings"
)

func (a *agnes) validDownload(address string) bool {
	u, err := url.Parse(address)
	if err != nil || u.Hostname() == "" || u.User != nil || u.Fragment != "" {
		return false
	}
	host := strings.TrimSuffix(u.Hostname(), ".")
	if a.local {
		return loopback(host) && (u.Scheme == "http" || u.Scheme == "https")
	}
	if u.Scheme != "https" || loopback(host) || strings.Contains(host, "%") {
		return false
	}
	if ip := net.ParseIP(host); ip != nil {
		return ip.IsGlobalUnicast() && !ip.IsPrivate()
	}
	return strings.Contains(host, ".") && !strings.HasSuffix(strings.ToLower(host), ".local")
}

func (a *agnes) download(ctx context.Context, root *os.Root, address, kind string) (string, error) {
	if !a.validDownload(address) {
		return "", errResponse
	}
	ctx, cancel := context.WithTimeout(ctx, requestTimeout)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, address, nil)
	if err != nil {
		return "", err
	}
	res, err := a.client.Do(req)
	if err != nil {
		return "", err
	}
	defer res.Body.Close()
	limit := maxBytes(kind)
	if res.StatusCode != http.StatusOK || res.ContentLength > limit {
		return "", errResponse
	}
	reader := bufio.NewReader(res.Body)
	header, err := reader.Peek(512)
	if err != nil && err != io.EOF {
		return "", err
	}
	content := http.DetectContentType(header)
	declared := res.Header.Get("Content-Type")
	if declared != "" {
		mt, _, err := mime.ParseMediaType(declared)
		if err != nil || mt != content && mt != "application/octet-stream" {
			return "", errResponse
		}
	}
	if !strings.HasPrefix(content, kind+"/") {
		return "", errResponse
	}
	var ext string
	switch content {
	case "image/png":
		ext = ".png"
	case "image/jpeg":
		ext = ".jpg"
	case "video/mp4":
		ext = ".mp4"
	case "video/webm":
		ext = ".webm"
	default:
		return "", errResponse
	}
	return save(ctx, root, kind, ext, reader, limit)
}

// The temporary file is neither a list entry nor a playable URL. Only publish
// once the bounded stream and header validation have both succeeded.
func save(ctx context.Context, root *os.Root, kind, ext string, src io.Reader, limit int64) (string, error) {
	var id [6]byte
	if _, err := rand.Read(id[:]); err != nil {
		return "", err
	}
	name := fmt.Sprintf("%s-%x%s", kind, id, ext)
	tmp := "." + name + ".part"
	f, err := root.OpenFile(tmp, os.O_CREATE|os.O_EXCL|os.O_RDWR, 0600)
	if err != nil {
		return "", err
	}
	defer root.Remove(tmp)
	defer f.Close()
	n, err := io.Copy(f, io.LimitReader(src, limit+1))
	if err != nil {
		return "", err
	}
	if n == 0 || n > limit {
		return "", errResponse
	}
	if _, err := f.Seek(0, io.SeekStart); err != nil || !matches(f, mediaTypes[ext]) {
		return "", errResponse
	}
	if err := f.Close(); err != nil {
		return "", err
	}
	if err := ctx.Err(); err != nil {
		return "", err
	}
	if err := root.Rename(tmp, name); err != nil {
		return "", err
	}
	return name, nil
}

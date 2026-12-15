// Package relay manages only the pinned LiveGo Windows release. It never runs
// a program or loads a configuration supplied by a plugin manifest.
package relay

import (
	"archive/tar"
	"bytes"
	"compress/gzip"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"time"
)

const (
	cache       = "dafeiyu-vtuber/runtime/livego"
	archive     = "livego_0.0.20_windows_amd64.tar.gz"
	downloadURL = "https://github.com/gwuhaolin/livego/releases/download/0.0.20/" + archive
	packageSize = 3388045
	packageHash = "51ad5da2736827909f3b1e8787182d680d753dd1e20fc05eeb5836c56572df41"
	exeHash     = "d1d3650ec56175b41adb796e3e78889a3f9d6e279f0bc35c6d57008e60d66f6f"
)

var (
	errInvalid     = errors.New("LiveGo 0.0.20 文件校验失败，请重新下载官方组件")
	errUnsupported = errors.New("LiveGo 本机中转仅支持 Windows x64")
)

func Supported() bool { return runtime.GOOS == "windows" && runtime.GOARCH == "amd64" }

// Download is always explicit. Only the original archive (including LICENSE)
// is cached. Every launch revalidates and extracts from the same byte slice.
func (r *Relay) Download(ctx context.Context) error {
	if !Supported() {
		return errUnsupported
	}
	if r.Prepared() {
		return nil
	}
	client := http.Client{Timeout: 45 * time.Second, CheckRedirect: func(req *http.Request, via []*http.Request) error {
		if req.URL.Scheme != "https" || len(via) > 4 || (req.URL.Hostname() != "github.com" && !strings.HasSuffix(req.URL.Hostname(), ".githubusercontent.com")) {
			return http.ErrUseLastResponse
		}
		return nil
	}}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, downloadURL, nil)
	if err != nil {
		return err
	}
	resp, err := client.Do(req)
	if err != nil {
		return errors.New("无法连接 GitHub，请检查网络或手动放入官方压缩包")
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("GitHub 下载失败（HTTP %d），可手动放入官方压缩包", resp.StatusCode)
	}
	return savePackage(r.root, resp.Body)
}

func checked(src io.Reader) ([]byte, error) {
	b, err := io.ReadAll(io.LimitReader(src, packageSize+1))
	if err != nil || len(b) != packageSize || fmt.Sprintf("%x", sha256.Sum256(b)) != packageHash {
		return nil, errInvalid
	}
	return b, nil
}

func openCache(root string, create bool) (*os.Root, error) {
	dir, err := os.OpenRoot(root)
	if err != nil {
		return nil, err
	}
	for _, part := range strings.Split(cache, "/") {
		info, err := dir.Lstat(part)
		if create && errors.Is(err, os.ErrNotExist) {
			if err = dir.Mkdir(part, 0700); err == nil {
				info, err = dir.Lstat(part)
			}
		}
		if err != nil || !info.IsDir() {
			dir.Close()
			return nil, errors.New("LiveGo 组件目录不存在或无效")
		}
		next, err := dir.OpenRoot(part)
		dir.Close()
		if err != nil {
			return nil, err
		}
		dir = next
	}
	return dir, nil
}

func savePackage(root string, src io.Reader) error {
	data, err := checked(src)
	if err != nil {
		return err
	}
	dir, err := openCache(root, true)
	if err != nil {
		return errors.New("无法创建 LiveGo 组件目录")
	}
	defer dir.Close()
	failed := errors.New("无法保存 LiveGo 组件，请检查 runtime/livego 目录和写入权限")
	if info, err := dir.Lstat(archive); !errors.Is(err, os.ErrNotExist) && (err != nil || !info.Mode().IsRegular()) {
		return failed
	}
	tmp := rand.Text() + ".tmp"
	f, err := dir.OpenFile(tmp, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return failed
	}
	defer dir.Remove(tmp)
	_, err = f.Write(data)
	if f.Close() != nil || err != nil || dir.Rename(tmp, archive) != nil {
		return failed
	}
	return nil
}

func (r *Relay) readPackage() ([]byte, error) {
	missing := errors.New("请先下载 LiveGo 0.0.20 组件")
	dir, err := openCache(r.root, false)
	if err != nil {
		return nil, missing
	}
	defer dir.Close()
	info, err := dir.Lstat(archive)
	if err != nil {
		return nil, missing
	}
	if !info.Mode().IsRegular() || info.Size() != packageSize {
		return nil, errInvalid
	}
	f, err := dir.Open(archive)
	if err != nil {
		return nil, errInvalid
	}
	defer f.Close()
	return checked(f)
}

func (r *Relay) Prepared() bool {
	_, err := r.readPackage()
	return err == nil
}

func extract(dir string, data []byte) error {
	gz, err := gzip.NewReader(bytes.NewReader(data))
	if err != nil {
		return errInvalid
	}
	defer gz.Close()
	tr := tar.NewReader(gz)
	var exe, license bool
	for {
		h, err := tr.Next()
		if err == io.EOF {
			break
		}
		if err != nil {
			return errInvalid
		}
		if h.Name != "livego.exe" && h.Name != "LICENSE" {
			continue
		}
		if h.Typeflag != tar.TypeReg || h.Size > 9<<20 {
			return errInvalid
		}
		b, err := io.ReadAll(tr)
		if err != nil {
			return errInvalid
		}
		if h.Name == "livego.exe" {
			if fmt.Sprintf("%x", sha256.Sum256(b)) != exeHash {
				return errInvalid
			}
			exe = true
		} else {
			license = true
		}
		if err := os.WriteFile(filepath.Join(dir, h.Name), b, 0700); err != nil {
			return errors.New("无法解压 LiveGo，请检查临时目录权限")
		}
	}
	if !exe || !license {
		return errInvalid
	}
	return nil
}

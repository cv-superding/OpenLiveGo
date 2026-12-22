package plugins

import (
	"archive/zip"
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"strings"
)

// ControlRequest is shared by the native bridge and the same-origin web API.
// A web request can upload bytes, never choose a path on the server filesystem.
type ControlRequest struct {
	ID        string         `json:"id,omitempty"`
	Action    string         `json:"action"`
	Source    string         `json:"source,omitempty"`
	SHA256    string         `json:"sha256,omitempty"`
	Grants    []string       `json:"grants,omitempty"`
	Config    map[string]any `json:"config,omitempty"`
	Archive   string         `json:"archive,omitempty"`
	Ref       PackageRef     `json:"ref,omitempty"`
	KeyID     string         `json:"keyId,omitempty"`
	PublicKey string         `json:"publicKey,omitempty"`
	Endpoint  string         `json:"endpoint,omitempty"`
	// UploadBytes is an internal native-bridge path; HTTP callers may only send Archive.
	UploadBytes []byte `json:"-"`
}

func uploadPackage(encoded string) ([]byte, PackageRef, error) {
	invalid := errors.New("上传包无效或超过限额")
	if len(encoded) > base64.StdEncoding.EncodedLen(MaxPackageBytes) {
		return nil, PackageRef{}, invalid
	}
	data, err := base64.StdEncoding.DecodeString(encoded)
	if err != nil {
		return nil, PackageRef{}, invalid
	}
	return uploadPackageBytes(data)
}

// InspectUpload validates an uploaded archive without installing or running it.
func InspectUpload(data []byte) (map[string]any, error) {
	data, ref, err := uploadPackageBytes(data)
	if err != nil {
		return nil, err
	}
	pkg, err := InspectPackage(data, ref)
	if err != nil {
		return nil, err
	}
	return object{"ok": true, "ref": ref, "manifest": pkg.Manifest, "signatureStatus": "unsigned"}, nil
}

func requestUpload(req ControlRequest) ([]byte, PackageRef, error) {
	if req.UploadBytes != nil {
		if req.Archive != "" {
			return nil, PackageRef{}, errors.New("上传包无效或超过限额")
		}
		return uploadPackageBytes(req.UploadBytes)
	}
	return uploadPackage(req.Archive)
}

func uploadPackageBytes(data []byte) ([]byte, PackageRef, error) {
	invalid := errors.New("上传包无效或超过限额")
	if len(data) == 0 || len(data) > MaxPackageBytes {
		return nil, PackageRef{}, invalid
	}
	z, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
	if err != nil || len(z.File) > 128 {
		return nil, PackageRef{}, invalid
	}
	var manifest struct {
		ID      string `json:"id"`
		Version string `json:"version"`
	}
	found := false
	for _, f := range z.File {
		if f.Name == "plugin.json" {
			if found || f.UncompressedSize64 > 32768 {
				return nil, PackageRef{}, invalid
			}
			found = true
			r, e := f.Open()
			if e != nil {
				return nil, PackageRef{}, invalid
			}
			raw, e := io.ReadAll(io.LimitReader(r, 32769))
			r.Close()
			if e != nil || json.Unmarshal(raw, &manifest) != nil {
				return nil, PackageRef{}, invalid
			}
		}
	}
	sum := sha256.Sum256(data)
	ref := PackageRef{ID: manifest.ID, Version: manifest.Version, SHA256: hex.EncodeToString(sum[:]), Source: "local:upload"}
	if _, err := InspectPackage(data, ref); err != nil {
		return nil, PackageRef{}, err
	}
	return data, ref, nil
}

// Control is serialized by its caller. Guest code is never run by this API.
func (m *Manager) Control(ctx context.Context, req ControlRequest, native bool) (map[string]any, error) {
	if ctx.Err() != nil {
		return nil, ctx.Err()
	}
	if req.ID == LiveGoID && !native {
		return nil, errors.New("LiveGo 只能在桌面管理")
	}
	if _, err := m.Refresh(); err != nil {
		return nil, err
	}
	var err error
	switch req.Action {
	case "browse":
		source := req.Source
		if source == "" {
			source = OfficialSource
		}
		if !native && !strings.HasPrefix(source, "https://") {
			return nil, errors.New("网页仅支持 HTTPS 插件源或上传包，不接受本机路径")
		}
		_, err = m.Browse(ctx, source)
	case "clear-source":
		previous := m.source
		m.source = ""
		if err = m.commit(m.installed, m.packages); err != nil {
			m.source = previous
		} else {
			m.candidates = nil
		}
	case "inspect-upload":
		data, ref, e := requestUpload(req)
		if e != nil {
			return nil, e
		}
		pkg, e := InspectPackage(data, ref)
		if e != nil {
			return nil, e
		}
		return object{"ok": true, "ref": ref, "manifest": pkg.Manifest, "readme": string(pkg.Files[pkg.Manifest.ReadmeFile]), "signatureStatus": "unsigned"}, nil
	case "import":
		data, ref, e := requestUpload(req)
		if e != nil {
			return nil, e
		}
		if ref.ID != req.Ref.ID || ref.Version != req.Ref.Version || ref.SHA256 != req.Ref.SHA256 {
			return nil, errors.New("上传包与确认摘要不一致")
		}
		err = m.InstallPackage(data, ref)
	case "install", "update":
		if p := m.catalog[req.ID]; p != nil && !m.IsDynamic(req.ID) {
			if req.Action != "install" {
				return nil, errors.New("内置项更新随主程序发布")
			}
			err = m.Action(req.ID, "install")
		} else {
			err = m.InstallCandidate(ctx, req.ID)
		}
	case "rollback":
		err = m.Rollback(req.ID)
	case "authorize":
		err = m.Authorize(req.ID, req.SHA256, req.Grants)
	case "config":
		err = m.SaveConfig(req.ID, req.Config)
	case "enable", "disable", "remove":
		err = m.Action(req.ID, req.Action)
	case "reload":
		if !m.Enabled(req.ID) {
			return nil, errors.New("请先启用插件")
		}
	case "trust":
		if !native {
			return nil, errors.New("签名信任只能由本机原生界面设置")
		}
		err = m.TrustKey(req.Source, req.KeyID, req.PublicKey)
	default:
		return nil, errors.New("不支持的插件操作")
	}
	if err != nil {
		return nil, err
	}
	return object{"ok": true, "items": m.MarketRows(), "message": "插件状态已保存；运行状态请查看实际加载结果", "pluginId": req.ID, "restartRequired": false}, nil
}

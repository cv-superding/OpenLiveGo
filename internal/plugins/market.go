package plugins

import (
	"context"
	"crypto/ed25519"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"os"
	"path"
	"path/filepath"
	"slices"
	"strings"
	"time"
)

const OfficialSource = "https://raw.githubusercontent.com/cv-superding/OpenLiveGo-plugin-market/main/catalog-go.json"

type Candidate struct {
	PackageRef
	Name       string       `json:"name"`
	Type       string       `json:"type"`
	Package    string       `json:"package"`
	APIVersion int          `json:"apiVersion"`
	GoRuntime  *RuntimeSpec `json:"goRuntime,omitempty"`
	Signature  string       `json:"signature,omitempty"`
	KeyID      string       `json:"keyId,omitempty"`
	base       string
}

func remoteURL(raw string) (*url.URL, error) {
	u, err := url.Parse(raw)
	if err != nil || u.Scheme != "https" || u.Hostname() == "" || u.User != nil || u.Fragment != "" || u.RawQuery != "" || u.Port() != "" && u.Port() != "443" || strings.ContainsAny(raw, "\r\n\x00") {
		return nil, errors.New("插件源必须是无凭据的 HTTPS 地址")
	}
	host := strings.ToLower(u.Hostname())
	if host == "localhost" || strings.HasSuffix(host, ".localhost") || !strings.Contains(host, ".") {
		return nil, errors.New("插件源不能指向本机或内网")
	}
	if ip, err := netip.ParseAddr(host); err == nil && !publicAddress(ip) {
		return nil, errors.New("插件源不能指向本机或内网")
	}
	return u, nil
}

func publicAddress(ip netip.Addr) bool {
	ip = ip.Unmap()
	return ip.IsValid() && ip.IsGlobalUnicast() && !ip.IsPrivate() && !ip.IsLoopback() && !ip.IsLinkLocalUnicast() && !ip.IsUnspecified() && !ip.IsMulticast() &&
		!netip.MustParsePrefix("100.64.0.0/10").Contains(ip) && !netip.MustParsePrefix("198.18.0.0/15").Contains(ip) && !netip.MustParsePrefix("192.0.0.0/24").Contains(ip)
}

func fetchPublic(ctx context.Context, raw string, limit int64) ([]byte, error) {
	u, err := remoteURL(raw)
	if err != nil {
		return nil, err
	}
	ctx, cancel := context.WithTimeout(ctx, 20*time.Second)
	defer cancel()
	transport := &http.Transport{Proxy: nil, TLSHandshakeTimeout: 5 * time.Second, ResponseHeaderTimeout: 8 * time.Second, DisableCompression: true, DialContext: func(ctx context.Context, network, address string) (net.Conn, error) {
		host, port, err := net.SplitHostPort(address)
		if err != nil {
			return nil, err
		}
		ips, err := net.DefaultResolver.LookupNetIP(ctx, "ip", host)
		if err != nil || len(ips) == 0 {
			return nil, errors.New("插件源域名解析失败")
		}
		for _, ip := range ips {
			if !publicAddress(ip) {
				return nil, errors.New("插件源解析到非公开地址")
			}
		}
		var last error
		for _, ip := range ips {
			conn, err := (&net.Dialer{Timeout: 5 * time.Second}).DialContext(ctx, network, net.JoinHostPort(ip.String(), port))
			if err == nil {
				return conn, nil
			}
			last = err
		}
		return nil, last
	}}
	defer transport.CloseIdleConnections()
	client := &http.Client{Transport: transport, CheckRedirect: func(*http.Request, []*http.Request) error { return errors.New("插件下载不允许重定向") }}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, u.String(), nil)
	if err != nil {
		return nil, err
	}
	req.Header.Set("Accept", "application/json, application/zip, application/wasm")
	resp, err := client.Do(req)
	if err != nil {
		return nil, errors.New("无法访问插件源，请检查网络或使用本地市场")
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 || resp.ContentLength > limit {
		return nil, errors.New("插件源响应状态或大小无效")
	}
	b, err := io.ReadAll(io.LimitReader(resp.Body, limit+1))
	if err != nil || int64(len(b)) > limit {
		return nil, errors.New("插件源响应超限或中断")
	}
	return b, nil
}

// Browse is an explicit user-triggered operation. Source data only describes
// candidates and never activates packages or changes the configured source.
func (m *Manager) Browse(ctx context.Context, source string) ([]Candidate, error) {
	var data []byte
	var err error
	remote := strings.HasPrefix(source, "https:") || strings.Contains(source, "://")
	if remote {
		data, err = fetchPublic(ctx, source, 2_000_000)
	} else {
		if !filepath.IsAbs(source) {
			return nil, errors.New("本地市场目录必须是绝对路径")
		}
		source, err = filepath.Abs(source)
		if err != nil {
			return nil, err
		}
		r, e := os.OpenRoot(source)
		if e != nil {
			return nil, e
		}
		defer r.Close()
		data, err = binaryFile(r, "catalog-go.json", 2_000_000)
		if errors.Is(err, os.ErrNotExist) {
			data, err = binaryFile(r, "catalog.json", 2_000_000)
		}
	}
	if err != nil {
		return nil, err
	}
	if _, err := parseDocument(data, 10); err != nil {
		return nil, errors.New("市场索引 JSON 无效")
	}
	var index struct {
		Schema  int         `json:"schema"`
		Plugins []Candidate `json:"plugins"`
	}
	if json.Unmarshal(data, &index) != nil || (index.Schema != 1 && index.Schema != 2) || len(index.Plugins) > 256 {
		return nil, errors.New("市场索引格式或数量无效")
	}
	candidates := map[string]Candidate{}
	for _, c := range index.Plugins {
		if !validID(c.ID) || !version.MatchString(c.Version) || !digest.MatchString(c.SHA256) || !safePath(c.Package) || !strings.HasSuffix(c.Package, ".zip") || c.APIVersion != 1 || c.Name == "" {
			return nil, errors.New("市场项标识、版本、路径、摘要或 API 无效")
		}
		if _, duplicate := candidates[c.ID]; duplicate {
			return nil, errors.New("市场含重复 ID")
		}
		if _, builtin := builtins[c.ID]; builtin {
			continue
		}
		c.Source = source
		c.base = source
		candidates[c.ID] = c
	}
	oldSource := m.source
	m.source = source
	if err := m.commit(m.installed, m.packages); err != nil {
		m.source = oldSource
		return nil, err
	}
	m.candidates = candidates
	rows := make([]Candidate, 0, len(candidates))
	for _, c := range index.Plugins {
		if v, ok := candidates[c.ID]; ok {
			rows = append(rows, v)
		}
	}
	return rows, nil
}

func sameRuntime(a, b *RuntimeSpec) bool {
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	canonical := func(v *RuntimeSpec) string {
		copy := *v
		copy.Events, copy.Capabilities = slices.Clone(copy.Events), slices.Clone(copy.Capabilities)
		slices.Sort(copy.Events)
		slices.Sort(copy.Capabilities)
		raw, _ := json.Marshal(copy)
		return string(raw)
	}
	return canonical(a) == canonical(b)
}

func (m *Manager) InstallCandidate(ctx context.Context, id string) error {
	c, ok := m.candidates[id]
	if !ok {
		return errors.New("请先刷新并选择可信市场候选")
	}
	var data []byte
	var err error
	if strings.HasPrefix(c.base, "https:") {
		base, e := remoteURL(c.base)
		if e != nil {
			return e
		}
		ref := &url.URL{Path: path.Join(path.Dir(base.Path), c.Package)}
		data, err = fetchPublic(ctx, base.ResolveReference(ref).String(), MaxPackageBytes)
	} else {
		r, e := os.OpenRoot(c.base)
		if e != nil {
			return e
		}
		defer r.Close()
		data, err = binaryFile(r, c.Package, MaxPackageBytes)
	}
	if err != nil {
		return err
	}
	if err := m.verifySignature(c); err != nil {
		return err
	}
	pkg, err := InspectPackage(data, c.PackageRef)
	if err != nil {
		return err
	}
	if pkg.Manifest.Type != c.Type || !sameRuntime(pkg.Manifest.GoRuntime, c.GoRuntime) {
		return errors.New("索引与包的类型或运行时不一致")
	}
	return m.InstallPackage(data, c.PackageRef)
}

// TrustKey is explicit local trust, never a key supplied by the remote catalog.
func (m *Manager) TrustKey(source, keyID, encoded string) error {
	b, err := base64.StdEncoding.DecodeString(encoded)
	if err != nil || len(b) != ed25519.PublicKeySize || !validID(keyID) {
		return errors.New("Ed25519 信任公钥无效")
	}
	if len(source) > 2048 || len(m.trusted) >= 32 {
		return errors.New("信任来源超过限额")
	}
	if !filepath.IsAbs(source) {
		if _, err := remoteURL(source); err != nil {
			return err
		}
	}
	previous := m.trusted
	m.trusted = cloneTrust(previous)
	if m.trusted[source] == nil {
		m.trusted[source] = map[string]ed25519.PublicKey{}
	}
	if len(m.trusted[source]) >= 16 {
		return errors.New("来源公钥过多")
	}
	m.trusted[source][keyID] = b
	if err := m.commit(m.installed, m.packages); err != nil {
		m.trusted = previous
		return err
	}
	return nil
}

func (m *Manager) verifySignature(c Candidate) error {
	if c.Signature == "" {
		if len(m.trusted[c.Source]) > 0 {
			return errors.New("已信任签名的来源不接受未签名包")
		}
		return nil
	}
	key := m.trusted[c.Source][c.KeyID]
	sig, err := base64.StdEncoding.DecodeString(c.Signature)
	message := []byte(fmt.Sprintf("OpenLiveGo-package-v1\n%s\n%s\n%s\n", c.ID, c.Version, c.SHA256))
	if err != nil || len(key) != ed25519.PublicKeySize || !ed25519.Verify(key, message, sig) {
		return errors.New("插件签名未被信任或验证失败")
	}
	return nil
}

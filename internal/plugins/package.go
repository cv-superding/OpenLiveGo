package plugins

import (
	"archive/zip"
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"maps"
	"os"
	"path"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"unicode/utf8"

	"github.com/cv-superding/OpenLiveGo/internal/pluginruntime"
)

const storeDir = "plugins/go-store"
const MaxPackageBytes = 24 << 20

var slug = regexp.MustCompile(`^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$`)
var digest = regexp.MustCompile(`^[a-f0-9]{64}$`)

// PackageRef records a source identity separately from an untrusted download URL.
type PackageRef struct {
	ID      string `json:"id"`
	Version string `json:"version"`
	SHA256  string `json:"sha256"`
	Source  string `json:"source"`
}

type Activation struct {
	ApprovedSHA256 string   `json:"approvedSHA256,omitempty"`
	Grants         []string `json:"grants,omitempty"`
	Config         object   `json:"config,omitempty"`
}

type PackageRecord struct {
	HealthySHA256      string      `json:"healthySHA256,omitempty"`
	FailedSHA256       string      `json:"failedSHA256,omitempty"`
	FailedVersion      string      `json:"failedVersion,omitempty"`
	PreviousActivation *Activation `json:"previousActivation,omitempty"`
	Current            PackageRef  `json:"current"`
	Previous           *PackageRef `json:"previous,omitempty"`
	Grants             []string    `json:"grants,omitempty"`
	ApprovedSHA256     string      `json:"approvedSHA256,omitempty"`
	Config             object      `json:"config,omitempty"`
	KV                 object      `json:"kv,omitempty"`
}

type RuntimeSpec struct {
	Engine       string   `json:"engine"`
	ABI          int      `json:"abi"`
	API          int      `json:"api"`
	Entry        string   `json:"entry"`
	Role         string   `json:"role"`
	Events       []string `json:"events"`
	Capabilities []string `json:"capabilities"`
}

type Manifest struct {
	ID           string       `json:"id"`
	Name         string       `json:"name"`
	Type         string       `json:"type"`
	Version      string       `json:"version"`
	APIVersion   int          `json:"apiVersion"`
	Author       string       `json:"author,omitempty"`
	Description  string       `json:"description,omitempty"`
	License      string       `json:"license,omitempty"`
	Entry        string       `json:"entry,omitempty"`
	File         string       `json:"file,omitempty"`
	ReadmeFile   string       `json:"readmeFile,omitempty"`
	GoRuntime    *RuntimeSpec `json:"goRuntime,omitempty"`
	Game         object       `json:"game,omitempty"`
	ConfigSchema object       `json:"configSchema,omitempty"`
}

type Package struct {
	Manifest Manifest
	Files    map[string][]byte
}

func validID(id string) bool { return len(id) <= 80 && slug.MatchString(id) && safePart(id) }

func safePart(s string) bool {
	base := strings.ToLower(strings.SplitN(s, ".", 2)[0])
	if s == "" || strings.HasSuffix(s, " ") || strings.HasSuffix(s, ".") || strings.ContainsAny(s, "\\:<>\"|?*\x00") {
		return false
	}
	if base == "con" || base == "prn" || base == "aux" || base == "nul" {
		return false
	}
	if len(base) == 4 && (strings.HasPrefix(base, "com") || strings.HasPrefix(base, "lpt")) && base[3] >= '0' && base[3] <= '9' {
		return false
	}
	for _, c := range s {
		if c < 32 || c == 127 {
			return false
		}
	}
	return true
}

func safePath(name string) bool {
	if name == "" || len(name) > 220 || !utf8.ValidString(name) || path.IsAbs(name) || path.Clean(name) != name {
		return false
	}
	for _, part := range strings.Split(name, "/") {
		if part == "." || part == ".." || !safePart(part) {
			return false
		}
	}
	return true
}

// InspectPackage never imports or executes guest code. Archives stay immutable;
// loading checks the archive's hash again rather than trusting extracted files.
func InspectPackage(data []byte, ref PackageRef) (*Package, error) {
	if !validID(ref.ID) || !version.MatchString(ref.Version) || !digest.MatchString(ref.SHA256) || len(ref.Source) == 0 || len(ref.Source) > 512 || len(data) > MaxPackageBytes {
		return nil, errors.New("插件来源、标识、版本、摘要或大小无效")
	}
	sum := sha256.Sum256(data)
	if hex.EncodeToString(sum[:]) != ref.SHA256 {
		return nil, errors.New("插件 SHA256 不匹配")
	}
	z, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
	if err != nil || len(z.File) == 0 || len(z.File) > 128 {
		return nil, errors.New("插件 ZIP 无效或成员过多")
	}
	pkg := &Package{Files: map[string][]byte{}}
	seen := map[string]bool{}
	files, dirs := map[string]bool{}, map[string]bool{}
	var total uint64
	for _, f := range z.File {
		name := strings.TrimSuffix(f.Name, "/")
		key := strings.ToLower(name)
		if !safePath(name) || seen[key] || f.Mode()&os.ModeType != 0 && !f.FileInfo().IsDir() {
			return nil, errors.New("ZIP 路径、重复成员或文件类型无效")
		}
		seen[key] = true
		for parent := path.Dir(key); parent != "."; parent = path.Dir(parent) {
			if files[parent] {
				return nil, errors.New("ZIP 文件目录冲突")
			}
			dirs[parent] = true
		}
		if f.FileInfo().IsDir() {
			dirs[key] = true
			continue
		}
		if dirs[key] {
			return nil, errors.New("ZIP 文件目录冲突")
		}
		files[key] = true
		for _, part := range strings.Split(name, "/") {
			if strings.HasPrefix(part, ".") {
				return nil, errors.New("ZIP 不允许隐藏文件或私有配置")
			}
		}
		limit := uint64(256 << 10)
		if strings.HasSuffix(name, ".wasm") {
			limit = pluginruntime.MaxModuleBytes
		}
		if f.UncompressedSize64 > limit || f.UncompressedSize64 > 1<<20 && f.CompressedSize64 > 0 && f.UncompressedSize64/f.CompressedSize64 > 300 {
			return nil, errors.New("ZIP 成员大小或压缩率超限")
		}
		total += f.UncompressedSize64
		if total > MaxPackageBytes {
			return nil, errors.New("插件展开大小超限")
		}
		r, err := f.Open()
		if err != nil {
			return nil, err
		}
		b, err := io.ReadAll(io.LimitReader(r, int64(limit)+1))
		r.Close()
		if err != nil || uint64(len(b)) != f.UncompressedSize64 {
			return nil, errors.New("ZIP 成员损坏")
		}
		pkg.Files[name] = b
	}
	if err := pkg.validate(ref); err != nil {
		return nil, err
	}
	return pkg, nil
}

func (p *Package) validate(ref PackageRef) error {
	raw := p.Files["plugin.json"]
	m, err := parseDocument(raw, 8)
	if err != nil || len(raw) > 32768 {
		return errors.New("插件清单 JSON 无效")
	}
	if err := json.Unmarshal(raw, &p.Manifest); err != nil {
		return err
	}
	v := p.Manifest
	if v.ID != ref.ID || v.Version != ref.Version || v.APIVersion != 1 || strings.TrimSpace(v.Name) == "" || len(v.Name) > 160 {
		return errors.New("插件清单与索引不匹配或 API 不兼容")
	}
	for key := range m {
		if !slices.Contains([]string{"id", "name", "type", "version", "apiVersion", "author", "description", "license", "entry", "file", "readmeFile", "goRuntime", "game", "configSchema", "permissions", "tags", "homepage", "repository", "icon"}, key) {
			return errors.New("插件清单含未知字段: " + key)
		}
	}
	if v.ReadmeFile == "" {
		p.Manifest.ReadmeFile = "README.md"
	}
	for _, name := range []string{p.Manifest.ReadmeFile, "LICENSE"} {
		if !safePath(name) || len(p.Files[name]) == 0 || !utf8.Valid(p.Files[name]) {
			return errors.New("插件缺少 README 或许可证")
		}
	}
	switch v.Type {
	case "persona", "theme", "startup":
		if v.GoRuntime != nil || v.Entry != "" || m["permissions"] != nil || m["game"] != nil || m["configSchema"] != nil {
			return errors.New("数据插件不能声明执行能力")
		}
		expected := v.Type + ".json"
		if v.Type == "persona" {
			expected = "persona.md"
		}
		if v.File != expected {
			return errors.New("数据插件文件名无效")
		}
		b := p.Files[expected]
		if len(b) == 0 || len(b) > 32768 || !utf8.Valid(b) || v.Type == "persona" && strings.TrimSpace(string(b)) == "" {
			return errors.New("数据插件载荷无效")
		}
		if v.Type != "persona" {
			value, err := parse(b)
			if err != nil {
				return err
			}
			if err := validateData(v.Type, value); err != nil {
				return err
			}
		}
		for name := range p.Files {
			if name != "plugin.json" && name != expected && name != p.Manifest.ReadmeFile && name != "LICENSE" && name != "icon.png" {
				return errors.New("数据插件含不允许的成员")
			}
		}
	case "wasm", "python", "game":
		if v.File != "" {
			return errors.New("代码插件不能声明数据入口")
		}
		if v.Type != "wasm" && (!safePath(v.Entry) || !strings.HasSuffix(v.Entry, ".py") || p.Files[v.Entry] == nil) {
			return errors.New("Python 兼容入口缺失")
		}
		if v.Type == "wasm" && v.Entry != "" {
			return errors.New("WASM 使用 goRuntime.entry")
		}
		if v.GoRuntime == nil {
			return errors.New("当前 Go 宿主不执行 Python 插件，请使用 WASM 版本")
		}
		r := v.GoRuntime
		if r.Engine != "wasi" || r.ABI != 1 || r.API != 1 || (r.Role != "interaction" && r.Role != "game") || !safePath(r.Entry) || !strings.HasSuffix(r.Entry, ".wasm") {
			return errors.New("Go 运行时或 ABI 不兼容")
		}
		wasm := p.Files[r.Entry]
		if len(wasm) < 8 || !bytes.Equal(wasm[:8], []byte{0, 97, 115, 109, 1, 0, 0, 0}) {
			return errors.New("WASM 入口无效")
		}
		if len(r.Events) == 0 || len(r.Events) > 8 || len(r.Capabilities) > 7 {
			return errors.New("事件或能力清单无效")
		}
		for _, pair := range []struct{ values, allowed []string }{
			{r.Events, []string{"init", "start", "end", "tick", "danmaku", "delete", "game", "speech"}},
			{r.Capabilities, []string{"speak", "status", "kv", "config", "game", "http", "log"}},
		} {
			set := map[string]bool{}
			for _, val := range pair.values {
				if set[val] || !slices.Contains(pair.allowed, val) {
					return errors.New("未知或重复的事件/能力")
				}
				set[val] = true
			}
		}
		if r.Role == "game" {
			kind, _ := v.Game["kind"].(string)
			if !validID(kind) || !slices.Contains(r.Capabilities, "game") {
				return errors.New("游戏插件缺少 kind 或能力")
			}
		}
	default:
		return errors.New("当前 Go 宿主不支持此插件类型")
	}
	return nil
}

func packagePath(ref PackageRef) string { return storeDir + "/" + ref.ID + "/" + ref.SHA256 + ".zip" }

func binaryFile(r *os.Root, name string, limit int64) ([]byte, error) {
	if err := directory(r, filepath.ToSlash(filepath.Dir(name)), false); err != nil {
		return nil, err
	}
	info, err := r.Lstat(name)
	if err != nil {
		return nil, err
	}
	if !info.Mode().IsRegular() || info.Size() <= 0 || info.Size() > limit {
		return nil, errors.New("插件文件类型或大小无效")
	}
	f, err := r.Open(name)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	return io.ReadAll(io.LimitReader(f, limit+1))
}

func loadPackage(r *os.Root, ref PackageRef) (*Package, error) {
	if !validID(ref.ID) || !digest.MatchString(ref.SHA256) {
		return nil, errors.New("插件记录标识无效")
	}
	b, err := binaryFile(r, packagePath(ref), MaxPackageBytes)
	if err != nil {
		return nil, err
	}
	return InspectPackage(b, ref)
}

func pluginFromPackage(pkg *Package) *plugin {
	v := pkg.Manifest
	p := &plugin{name: v.Name, kind: v.Type, version: v.Version, pkg: pkg}
	if v.Type == "persona" {
		text := []rune(strings.TrimSpace(string(pkg.Files[v.File])))
		p.persona = string(text[:min(len(text), 8000)])
	}
	if v.Type == "theme" || v.Type == "startup" {
		p.data, _ = parse(pkg.Files[v.File])
	}
	return p
}

func (m *Manager) discover(r *os.Root) {
	for id, rec := range m.packages {
		if _, builtin := builtins[id]; builtin {
			continue
		}
		pkg, err := loadPackage(r, rec.Current)
		p := &plugin{name: id, kind: "wasm", err: err}
		if err == nil {
			p = pluginFromPackage(pkg)
			rec.syncGrants(pkg.Manifest.GoRuntime)
			m.packages[id] = rec
		}
		m.catalog[id] = p
	}
	for id := range m.installed {
		if m.catalog[id] == nil {
			m.catalog[id] = &plugin{name: id, kind: "unknown", err: errors.New("已安装插件文件缺失，请恢复或卸载该项")}
		}
	}
}

// InstallPackage commits only verified immutable bytes. No guest code is run.
func (m *Manager) InstallPackage(data []byte, ref PackageRef) error {
	if _, builtin := builtins[ref.ID]; builtin {
		return errors.New("不能覆盖内置插件")
	}
	pkg, err := InspectPackage(data, ref)
	if err != nil {
		return err
	}
	if err := m.gameKindConflict(ref.ID, pkg); err != nil {
		return err
	}
	if runtime := pkg.Manifest.GoRuntime; runtime != nil {
		if err := pluginruntime.Validate(context.Background(), pkg.Files[runtime.Entry]); err != nil {
			return err
		}
	}
	old, exists := m.packages[ref.ID]
	if exists && old.Current.Source != ref.Source {
		return errors.New("同名插件来源冲突")
	}
	if exists && old.Current.Version == ref.Version {
		if old.Current.SHA256 == ref.SHA256 {
			return nil
		}
		return errors.New("同版本内容不可更改，请升版")
	}
	if exists && compareVersion(ref.Version, old.Current.Version) <= 0 {
		return errors.New("更新版本必须较新；降级请使用回滚")
	}
	r, err := os.OpenRoot(m.root)
	if err != nil {
		return err
	}
	defer r.Close()
	if err := directory(r, storeDir+"/"+ref.ID, true); err != nil {
		return err
	}
	name := packagePath(ref)
	if b, err := binaryFile(r, name, MaxPackageBytes); err == nil {
		if !bytes.Equal(data, b) {
			return errors.New("不可变插件存储内容冲突")
		}
	} else if errors.Is(err, os.ErrNotExist) {
		if err := writeImmutable(r, name, data); err != nil {
			return err
		}
	} else {
		return err
	}
	nextPackages := maps.Clone(m.packages)
	rec := PackageRecord{Current: ref, Config: old.Config, KV: old.KV, HealthySHA256: old.HealthySHA256, FailedSHA256: old.FailedSHA256, FailedVersion: old.FailedVersion}
	if exists {
		previous := old.Current
		rec.Previous = &previous
		rec.PreviousActivation = &Activation{ApprovedSHA256: old.ApprovedSHA256, Grants: slices.Clone(old.Grants), Config: cloneObject(old.Config)}
	}
	if pkg.Manifest.GoRuntime != nil {
		config, err := validateConfig(pkg.Manifest.ConfigSchema, rec.Config)
		if err != nil {
			return errors.New("新版本配置不兼容，请先调整插件配置")
		}
		rec.Config = config
	}
	next := maps.Clone(m.installed)
	if !exists {
		next[ref.ID] = false
	}
	if runtime := pkg.Manifest.GoRuntime; runtime != nil {
		if m.authorized(ref.ID) && granted(m.catalog[ref.ID].pkg.Manifest.GoRuntime.Capabilities, runtime.Capabilities) {
			rec.ApprovedSHA256 = ref.SHA256
			rec.Grants = slices.Clone(runtime.Capabilities)
		} else {
			next[ref.ID] = false
		}
	}
	nextPackages[ref.ID] = rec
	if err := m.commit(next, nextPackages); err != nil {
		return err
	}
	m.installed, m.packages = next, nextPackages
	m.catalog[ref.ID] = pluginFromPackage(pkg)
	return nil
}

func (m *Manager) Rollback(id string) error {
	rec, ok := m.packages[id]
	if !ok || rec.Previous == nil {
		return errors.New("无可回滚版本")
	}
	r, err := os.OpenRoot(m.root)
	if err != nil {
		return err
	}
	defer r.Close()
	pkg, err := loadPackage(r, *rec.Previous)
	if err != nil {
		return err
	}
	if err := m.gameKindConflict(id, pkg); err != nil {
		return err
	}
	previous := rec.Current
	activation := &Activation{ApprovedSHA256: rec.ApprovedSHA256, Grants: slices.Clone(rec.Grants), Config: cloneObject(rec.Config)}
	rec.Current, rec.Previous = *rec.Previous, &previous
	next := maps.Clone(m.installed)
	if old := rec.PreviousActivation; old != nil {
		rec.ApprovedSHA256, rec.Grants, rec.Config = old.ApprovedSHA256, old.Grants, cloneObject(old.Config)
	} else {
		rec.ApprovedSHA256, rec.Grants = "", nil
	}
	rec.PreviousActivation = activation
	rec.syncGrants(pkg.Manifest.GoRuntime)
	if pkg.Manifest.GoRuntime != nil {
		if rec.ApprovedSHA256 == "" {
			next[id] = false
		}
		config, err := validateConfig(pkg.Manifest.ConfigSchema, rec.Config)
		if err != nil {
			return errors.New("回滚版本配置不兼容")
		}
		rec.Config = config
	}
	packages := maps.Clone(m.packages)
	packages[id] = rec
	if err := m.commit(next, packages); err != nil {
		return err
	}
	m.installed, m.packages = next, packages
	m.catalog[id] = pluginFromPackage(pkg)
	return nil
}

// Older releases could retain removed grants in both current and rollback records.
// Keep an exact approval only for capabilities declared by the verified package.
func (rec *PackageRecord) syncGrants(runtime *RuntimeSpec) {
	if runtime == nil || rec.ApprovedSHA256 != rec.Current.SHA256 || !granted(rec.Grants, runtime.Capabilities) {
		rec.ApprovedSHA256, rec.Grants = "", nil
		return
	}
	rec.Grants = slices.Clone(runtime.Capabilities)
}

func granted(grants, required []string) bool {
	for _, capability := range required {
		if !slices.Contains(grants, capability) {
			return false
		}
	}
	return true
}

func compareVersion(a, b string) int {
	// The manifest regex already checks SemVer syntax. Numeric identifiers are
	// compared by decimal length, avoiding machine integer overflow.
	ap, bp := strings.SplitN(strings.SplitN(a, "+", 2)[0], "-", 2), strings.SplitN(strings.SplitN(b, "+", 2)[0], "-", 2)
	cmpNumber := func(x, y string) int {
		if len(x) != len(y) {
			return len(x) - len(y)
		}
		return strings.Compare(x, y)
	}
	ac, bc := strings.Split(ap[0], "."), strings.Split(bp[0], ".")
	for n := range 3 {
		if c := cmpNumber(ac[n], bc[n]); c != 0 {
			return c
		}
	}
	if len(ap) == 1 && len(bp) == 1 {
		return 0
	}
	if len(ap) == 1 {
		return 1
	}
	if len(bp) == 1 {
		return -1
	}
	ac, bc = strings.Split(ap[1], "."), strings.Split(bp[1], ".")
	for n := 0; n < min(len(ac), len(bc)); n++ {
		x, y := ac[n], bc[n]
		numeric := func(s string) bool {
			for _, c := range s {
				if c < '0' || c > '9' {
					return false
				}
			}
			return true
		}
		xn, yn := numeric(x), numeric(y)
		if xn && yn {
			if c := cmpNumber(x, y); c != 0 {
				return c
			}
		} else if xn != yn {
			if xn {
				return -1
			}
			return 1
		} else if c := strings.Compare(x, y); c != 0 {
			return c
		}
	}
	return len(ac) - len(bc)
}

func writeImmutable(r *os.Root, name string, data []byte) error {
	tmp := name + "." + rand.Text() + ".tmp"
	f, err := r.OpenFile(tmp, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return err
	}
	defer r.Remove(tmp)
	_, err = f.Write(data)
	if err == nil {
		err = f.Sync()
	}
	if e := f.Close(); err == nil {
		err = e
	}
	if err != nil {
		return fmt.Errorf("写入插件存储失败: %w", err)
	}
	// Linking a fully flushed staged file is atomic and cannot replace an
	// existing archive. A crash can leave an unreferenced temp, never half a ZIP.
	if err := r.Link(tmp, name); err != nil {
		if old, e := binaryFile(r, name, MaxPackageBytes); e != nil || !bytes.Equal(old, data) {
			return err
		}
	}
	return nil
}

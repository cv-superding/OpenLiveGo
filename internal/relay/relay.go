package relay

import (
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"time"
)

// Relay is owned and serialized by one desktop Launcher. The child never
// inherits user configuration, platform credentials or proxy settings.
type Relay struct {
	root                string
	rtmp, flv, hls, api string
	cmd                 *exec.Cmd
	done                chan struct{}
	release             func()
	key, token, problem string
}

type State struct {
	Running   bool   `json:"running"`
	Receiving bool   `json:"receiving"`
	Server    string `json:"server,omitempty"`
	Key       string `json:"key,omitempty"`
	FLV       string `json:"flv,omitempty"`
	HLS       string `json:"hls,omitempty"`
	Message   string `json:"message,omitempty"`
}

func New(root string) *Relay {
	return &Relay{root: root, rtmp: "127.0.0.1:1935", flv: "127.0.0.1:7001", hls: "127.0.0.1:7002"}
}

// Keep all four ports reserved until just before starting the child. Existing
// listeners are never adopted, queried or killed.
func (r *Relay) reserve() (func(), error) {
	var held []net.Listener
	release := func() {
		for _, ln := range held {
			ln.Close()
		}
	}
	r.api = "127.0.0.1:0"
	for _, addr := range []*string{&r.rtmp, &r.flv, &r.hls, &r.api} {
		ln, err := net.Listen("tcp4", *addr)
		if err != nil {
			release()
			return nil, fmt.Errorf("无法监听 %s，请检查端口是否被占用", *addr)
		}
		held = append(held, ln)
		*addr = ln.Addr().String()
	}
	return release, nil
}

func (r *Relay) Start(ctx context.Context) error {
	if !Supported() {
		return errUnsupported
	}
	if r.running() {
		return errors.New("本机中转已启动")
	}
	r.problem = ""
	data, err := r.readPackage()
	if err != nil {
		return err
	}
	dir, err := os.MkdirTemp("", "openlive-relay-*")
	if err != nil {
		return errors.New("无法创建 LiveGo 临时目录")
	}
	started := false
	defer func() {
		if !started {
			r.Stop()
			os.RemoveAll(dir)
		}
	}()
	if err := extract(dir, data); err != nil {
		return err
	}
	free, err := r.reserve()
	if err != nil {
		return err
	}
	secret := rand.Text() + rand.Text()
	cmd := exec.Command(filepath.Join(dir, "livego.exe"), "--rtmp_addr="+r.rtmp, "--httpflv_addr="+r.flv, "--hls_addr="+r.hls, "--api_addr="+r.api, "--level=error")
	cmd.Dir = dir
	// The release reads Viper overrides after defaults. Set ONLY the local
	// management secret and never persist it, include it in argv or log it.
	cmd.Env = []string{"JWT_SECRET=" + secret}
	free()
	if ctx.Err() != nil {
		return ctx.Err()
	}
	job, err := startChild(cmd)
	if err != nil {
		return errors.New("无法启动或托管 LiveGo，请检查 Windows 运行权限")
	}
	done := make(chan struct{})
	r.cmd, r.done, r.release = cmd, done, job
	go func() {
		cmd.Wait()
		os.RemoveAll(dir)
		close(done)
	}()
	ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	r.token = sign(secret)
	for {
		if !r.running() {
			return errors.New("LiveGo 启动时退出，请检查本机端口和运行权限")
		}
		if reachable(ctx, r.rtmp) && reachable(ctx, r.flv) && reachable(ctx, r.hls) {
			if err := r.room(ctx); err != nil {
				return err
			}
			started = true
			return nil
		}
		select {
		case <-ctx.Done():
			return errors.New("LiveGo 启动超时或已取消")
		case <-done:
		case <-time.After(70 * time.Millisecond):
		}
	}
}

func reachable(ctx context.Context, addr string) bool {
	d := net.Dialer{Timeout: 200 * time.Millisecond}
	conn, err := d.DialContext(ctx, "tcp4", addr)
	if err != nil {
		return false
	}
	conn.Close()
	return true
}

func (r *Relay) running() bool {
	if r.cmd == nil {
		return false
	}
	select {
	case <-r.done:
		r.Stop()
		r.problem = "LiveGo 意外退出，请检查本机端口后重新启动"
		return false
	default:
		return true
	}
}

func (r *Relay) Stop() {
	if r.cmd != nil {
		r.release()
		r.cmd.Process.Kill()
		<-r.done
		r.cmd, r.done, r.release = nil, nil, nil
	}
	r.key, r.token, r.problem = "", "", ""
}

// LiveGo supports authenticated HTTP management via HS256. This signature
// exists only for the lifetime of this instance, never in desktop replies.
func sign(secret string) string {
	encode := base64.RawURLEncoding.EncodeToString
	payload := encode([]byte(`{"alg":"HS256","typ":"JWT"}`)) + "." + encode([]byte(`{"sub":"openlive"}`))
	mac := hmac.New(sha256.New, []byte(secret))
	mac.Write([]byte(payload))
	return payload + "." + encode(mac.Sum(nil))
}

var localClient = &http.Client{
	Transport:     &http.Transport{DisableKeepAlives: true},
	Timeout:       time.Second,
	CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
}
var errDenied = errors.New("本机管理服务拒绝访问")

func request(ctx context.Context, url, token string, out any) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return err
	}
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	resp, err := localClient.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode == http.StatusForbidden {
		return errDenied
	}
	if resp.StatusCode != http.StatusOK {
		return errors.New("LiveGo 管理请求失败")
	}
	return json.NewDecoder(io.LimitReader(resp.Body, 64<<10)).Decode(out)
}

var validKey = regexp.MustCompile(`^[a-zA-Z0-9_-]{48}$`)

func (r *Relay) room(ctx context.Context) error {
	base := "http://" + r.api
	if request(ctx, base+"/stat/livestat", "", nil) != errDenied {
		return errors.New("无法确认 LiveGo 管理接口已受保护，中转已停止")
	}
	var res struct {
		Status int
		Data   string
	}
	if request(ctx, base+"/control/get?room=openlive", r.token, &res) != nil || res.Status != 200 || !validKey.MatchString(res.Data) {
		return errors.New("无法初始化 LiveGo 本机推流码，中转已停止")
	}
	r.key = res.Data
	return nil
}

func (r *Relay) Status(ctx context.Context) State {
	if !r.running() {
		return State{Message: r.problem}
	}
	s := State{Running: true, Server: "rtmp://" + r.rtmp + "/live", Key: r.key, FLV: "http://" + r.flv + "/live/openlive.flv", HLS: "http://" + r.hls + "/live/openlive.m3u8"}
	var res struct {
		Status int
		Data   struct {
			Publishers []struct {
				Key   string
				Video uint64 `json:"video_total_bytes"`
				Audio uint64 `json:"audio_total_bytes"`
			}
		}
	}
	if request(ctx, "http://"+r.api+"/stat/livestat", r.token, &res) != nil || res.Status != 200 {
		s.Message = "暂时无法读取收流状态"
		return s
	}
	for _, p := range res.Data.Publishers {
		if p.Key == "live/openlive" && (p.Video > 0 || p.Audio > 0) {
			s.Receiving = true
		}
	}
	return s
}

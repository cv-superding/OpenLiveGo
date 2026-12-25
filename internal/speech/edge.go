package speech

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"math"
	"net"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	_ "embed"
)

//go:embed edge_bridge.py
var edgeBridge string

type edgeSettings struct{ Python, Voice, Rate, Proxy string }
type edgeRunner func(context.Context, edgeSettings, []byte) ([]byte, error)

// Edge synthesis is explicitly online and optional. Only text and public voice
// settings cross this bridge; private host configuration is never inherited.
func edgeWithRunner(ctx context.Context, env map[string]string, text string, maxSeconds float64, run edgeRunner) (Audio, error) {
	if err := ctx.Err(); err != nil {
		return Audio{}, err
	}
	if !utf8.ValidString(text) || strings.TrimSpace(text) == "" || utf8.RuneCountInString(text) > 5000 || strings.ContainsRune(text, 0) || !(maxSeconds > 0) || math.IsInf(maxSeconds, 0) {
		return Audio{}, errors.New("Edge: 台词或时长限制无效")
	}
	s := edgeSettings{Python: env["EDGE_TTS_PYTHON"], Voice: env["EDGE_TTS_VOICE"], Rate: env["EDGE_TTS_RATE"], Proxy: env["EDGE_TTS_PROXY"]}
	if s.Voice == "" {
		s.Voice = "zh-CN-XiaoxiaoNeural"
	}
	if s.Rate == "" {
		s.Rate = "-5%"
	}
	if s.Voice != "zh-CN-XiaoxiaoNeural" && s.Voice != "zh-CN-XiaoyiNeural" {
		return Audio{}, errors.New("Edge: 请选择晓晓或晓伊中文音色")
	}
	rate, e := strconv.Atoi(strings.TrimSuffix(s.Rate, "%"))
	if e != nil || !strings.HasSuffix(s.Rate, "%") || rate < -30 || rate > 30 {
		return Audio{}, errors.New("Edge: 语速必须为 -30% 至 +30%")
	}
	s.Rate = strconv.Itoa(rate) + "%"
	if rate >= 0 {
		s.Rate = "+" + s.Rate
	}
	if s.Python != "" && !filepath.IsAbs(s.Python) {
		return Audio{}, errors.New("Edge: Python 路径必须为绝对路径")
	}
	if s.Proxy != "" {
		u, e := url.Parse(s.Proxy)
		if e != nil || u.Scheme != "http" || u.User != nil || u.Path != "" || u.RawQuery != "" || u.Fragment != "" || u.ForceQuery || !net.ParseIP(u.Hostname()).IsLoopback() {
			return Audio{}, errors.New("Edge: 代理仅支持带端口的本机 HTTP 地址")
		}
		p, e := strconv.Atoi(u.Port())
		if e != nil || p < 1 || p > 65535 {
			return Audio{}, errors.New("Edge: 代理端口无效")
		}
	}
	payload, _ := json.Marshal(map[string]string{"text": text, "voice": s.Voice, "rate": s.Rate, "proxy": s.Proxy})
	ctx, cancel := context.WithTimeout(ctx, 45*time.Second)
	defer cancel()
	data, err := run(ctx, s, payload)
	if ctx.Err() != nil {
		return Audio{}, ctx.Err()
	}
	if errors.Is(err, errEdgeAudioLimit) || len(data) > maxAudioBytes {
		return Audio{}, errEdgeAudioLimit
	}
	if err != nil {
		return Audio{}, errors.New("Edge 在线语音失败：请检查 Python、edge-tts 和网络；未回退系统音色")
	}
	duration, err := edgeMP3Duration(data)
	if err != nil {
		return Audio{}, errors.New("Edge: 服务未返回有效 MP3")
	}
	if duration > maxSeconds {
		return Audio{}, errDuration
	}
	return Audio{Data: data, Ext: ".mp3", Duration: duration, Visemes: []Viseme{}}, nil
}

func edge(ctx context.Context, env map[string]string, text string, maxSeconds float64) (Audio, error) {
	return edgeWithRunner(ctx, env, text, maxSeconds, runEdge)
}

var errEdgeAudioLimit = errors.New("Edge: 音频超过限额")

type edgeBuffer struct {
	// Embedding promotes ReadFrom and WriteString, bypassing Write's limit.
	buf      bytes.Buffer
	limit    int
	cancel   func() error
	exceeded bool
}

func (b *edgeBuffer) Len() int      { return b.buf.Len() }
func (b *edgeBuffer) Bytes() []byte { return b.buf.Bytes() }

func (b *edgeBuffer) Write(p []byte) (int, error) {
	if len(p) > b.limit-b.Len() {
		b.exceeded = true
		if b.cancel != nil {
			_ = b.cancel() // Closing the stdout pipe alone need not stop the child.
		}
		return 0, errEdgeAudioLimit
	}
	return b.buf.Write(p)
}

func edgeEnvironment(env []string) []string {
	out := []string{} // A nil Cmd.Env would inherit the entire parent environment.
	for _, entry := range env {
		k, _, _ := strings.Cut(entry, "=")
		switch strings.ToUpper(k) {
		case "SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "LOCALAPPDATA", "USERPROFILE", "HOME":
			out = append(out, entry)
		}
	}
	return out
}
func runEdge(ctx context.Context, s edgeSettings, payload []byte) ([]byte, error) {
	python := s.Python
	if python == "" {
		var err error
		python, err = exec.LookPath("python")
		if err != nil {
			return nil, err
		}
	}
	if !filepath.IsAbs(python) {
		return nil, errors.New("Python executable is not absolute")
	}
	cmd := exec.CommandContext(ctx, python, "-I", "-B", "-X", "utf8", "-c", edgeBridge)
	cmd.Env = edgeEnvironment(os.Environ())
	cmd.Stdin = bytes.NewReader(payload)
	return edgeOutput(cmd)
}

func edgeOutput(cmd *exec.Cmd) ([]byte, error) {
	output := &edgeBuffer{limit: maxAudioBytes, cancel: cmd.Cancel}
	cmd.Stdout = output
	cmd.Stderr = io.Discard
	cmd.WaitDelay = 2 * time.Second
	err := cmd.Run()
	// Run joins the copy goroutine but prefers the child's exit error.
	// The bridge can also reject the stream before writing stdout (exit 65).
	if output.exceeded || (cmd.ProcessState != nil && cmd.ProcessState.ExitCode() == 65) {
		return nil, errEdgeAudioLimit
	}
	if err != nil {
		return nil, err
	}
	return output.Bytes(), nil
}

// Edge currently returns MPEG-2 Layer III, 24 kHz, 48 kb/s. Reject other
// formats and incomplete frames instead of guessing duration from byte count.
func edgeMP3Duration(data []byte) (float64, error) {
	const rate = 24000
	frames := 0
	for len(data) > 0 {
		if len(data) < 4 || data[0] != 0xff || data[1]&0xfe != 0xf2 || data[3]&3 == 2 {
			return 0, errors.New("invalid edge MP3")
		}
		if data[2]&0xfc != 0x64 { // 48 kb/s, 24 kHz; ignore padding and private bits.
			return 0, errors.New("unsupported edge MP3 format")
		}
		size := 72000*48/rate + int(data[2]>>1&1)
		if size > len(data) {
			return 0, errors.New("truncated edge MP3")
		}
		data = data[size:]
		frames++
	}
	if frames < 2 {
		return 0, errors.New("empty edge MP3")
	}
	return float64(frames*576) / float64(rate), nil
}

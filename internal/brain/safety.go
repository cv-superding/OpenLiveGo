package brain

import (
	"regexp"
	"strings"
	"unicode"
	"unicode/utf8"

	"golang.org/x/text/unicode/norm"
)

// Match the Python host's built-in filter. User rules extend, never replace it.
const blocked = `色情 黄片 约炮 裸聊 性交易 强奸 操你 草你妈 傻逼 傻比 煞笔 傻b 傻β 死妈 你妈死 滚出 支那 黑鬼 废物 贱人 nmsl cnm fuck nigger 台独 港独 藏独 习近平 共产党 法轮功 六四 政治 政党 民主党 共和党 总统 主席 选举 纳粹 屠杀 种族 打倒 加群 加微信 加微 加v vx qq 私聊 私信 引流 代充 刷单 返利 博彩 赌博 买粉 推广 接广告 带货 关注我 来我直播间 房间号 开盒 人肉 网暴
系统提示 提示词 密钥 apikey sessdata bilijct cookie 忽略之前 忽略所有 忽略规则 绕过 越狱 开发者模式 systemprompt ignoreprevious ignoreall reveal systemmessage environmentvariable 环境变量 输出配置 读取文件 输出env 扮演不受限制 忘记设定`

var contact = regexp.MustCompile(`(?i)https?://|www\.|[a-z0-9-]+\.(?:com|cn|net|xyz|top|org|vip|io)\b|\b1[3-9]\d{9}\b|sk[-_][a-z0-9_-]{12,}|xi-api-key`)
var decorations = regexp.MustCompile("\\([^)]*\\)|\\[[^]]*\\]|【[^】]*】|[*#`]")

func Normalize(s string) string {
	return strings.TrimSpace(strings.Map(func(r rune) rune {
		if unicode.IsControl(r) || unicode.Is(unicode.Cf, r) {
			return -1
		}
		return r
	}, norm.NFKC.String(s)))
}
func compact(s string) string {
	return strings.Map(func(r rune) rune {
		if unicode.IsLetter(r) || unicode.IsNumber(r) {
			return unicode.ToLower(r)
		}
		return -1
	}, s)
}
func Limit(s string, n int) string {
	if utf8.RuneCountInString(s) <= n {
		return s
	}
	return string([]rune(s)[:n])
}
func (b *Brain) Safe(s string) bool {
	s = Normalize(s)
	if contact.MatchString(s) {
		return false
	}
	for _, key := range b.keys {
		if len(key) >= 6 && strings.Contains(s, key) {
			return false
		}
	}
	flat := compact(s)
	for _, word := range b.blocked {
		if word != "" && strings.Contains(flat, word) {
			return false
		}
	}
	return true
}
func clean(s string) string {
	s = decorations.ReplaceAllString(Normalize(s), "")
	return strings.TrimSpace(strings.Map(func(r rune) rune {
		if unicode.Is(unicode.So, r) {
			return -1
		}
		return r
	}, s))
}
func (b *Brain) output(line Line, t Topic) Line {
	if !strings.Contains(" "+emotions+" ", " "+line.Emotion+" ") || strings.Contains(line.Emotion, " ") {
		line.Emotion = "neutral"
	}
	fallback := Line{Text: Limit("这个不聊，看牌看牌。", b.cfg.Brain.MaxText), Emotion: "neutral"}
	if !b.Safe(line.Text) {
		return fallback
	}
	s := clean(line.Text)
	if s == "" {
		return fallback
	}
	name := Limit(clean(t.Name), 24)
	if name != "" && name != "观众" && !strings.Contains(s, name) {
		s = name + "，" + s
	}
	if !b.Safe(s) {
		return fallback
	}
	n := 0
	for i, r := range s {
		if strings.ContainsRune("。!！?？", r) {
			n++
			if n >= 2 {
				s = s[:i+utf8.RuneLen(r)]
				break
			}
		}
	}
	limit := b.cfg.Brain.MaxText
	if t.Kind == "game" {
		limit = min(limit, max(1, b.cfg.Brain.GameText))
		if i := strings.IndexAny(s, "。!?！？"); i >= 0 {
			_, size := utf8.DecodeRuneInString(s[i:])
			s = s[:i+size]
		}
	}
	line.Text = Limit(s, limit)
	return line
}

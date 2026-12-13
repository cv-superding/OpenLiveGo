package speech

import (
	"bytes"
	"encoding/json"
	"math"
	"strings"
	"unicode"
	"unicode/utf8"
)

const (
	maxCharacters = 4096
	maxVisemes    = 600
)

type timing struct {
	char       rune
	start, end float64
}

// Only the offline test tone gets synthetic timing. Online, absent or malformed
// alignments leave the optional timeline empty rather than guessing timings.
func syntheticVisemes(text string) []Viseme {
	var rows []timing
	for _, c := range text {
		rows = append(rows, timing{char: c})
		if len(rows) == maxCharacters {
			break
		}
	}
	if len(rows) == 0 {
		return []Viseme{{0, "N"}}
	}
	n := float64(len(rows))
	for i := range rows {
		rows[i].start, rows[i].end = float64(i)/n, float64(i+1)/n
	}
	return timeline(rows)
}

func alignedVisemes(original, normalized json.RawMessage, duration float64) []Viseme {
	rows, cjk := parseAlignment(original, duration)
	// Prefer original CJK over a normalized stream of romanized letters.
	if !cjk {
		if alt, _ := parseAlignment(normalized, duration); len(alt) != 0 {
			rows = alt
		}
	}
	if len(rows) == 0 {
		return []Viseme{}
	}
	return timeline(rows)
}

func parseAlignment(raw json.RawMessage, duration float64) ([]timing, bool) {
	var a struct {
		Chars  json.RawMessage `json:"characters"`
		Starts json.RawMessage `json:"character_start_times_seconds"`
		Ends   json.RawMessage `json:"character_end_times_seconds"`
	}
	if len(raw) == 0 || json.Unmarshal(raw, &a) != nil {
		return nil, false
	}
	chars := readArray[string](a.Chars)
	starts, ends := readArray[float64](a.Starts), readArray[float64](a.Ends)
	if len(chars) == 0 || len(chars) != len(starts) || len(chars) != len(ends) {
		return nil, false
	}
	rows := make([]timing, len(chars))
	var cjk, usable bool
	for i, s := range chars {
		c, size := utf8.DecodeRuneInString(s)
		start, end := starts[i], ends[i]
		if size == 0 || size != len(s) || start < 0 || end < start || end > duration+.25 || (i > 0 && start < starts[i-1]) {
			return nil, false
		}
		rows[i] = timing{c, min(start, duration), min(end, duration)}
		usable = usable || rows[i].end > rows[i].start
		cjk = cjk || unicode.In(c, unicode.Han, unicode.Hiragana, unicode.Katakana, unicode.Hangul)
	}
	if !usable {
		return nil, false
	}
	return rows, cjk
}

// Bound array allocation even for a response full of tiny JSON numbers. Decode
// into pointers so JSON null cannot silently turn into a valid zero timestamp.
func readArray[T string | float64](raw json.RawMessage) []T {
	dec := json.NewDecoder(bytes.NewReader(raw))
	if first, err := dec.Token(); err != nil || first != json.Delim('[') {
		return nil
	}
	var values []T
	for dec.More() {
		var value *T
		if len(values) == maxCharacters || dec.Decode(&value) != nil || value == nil {
			return nil
		}
		values = append(values, *value)
	}
	return values
}

func timeline(rows []timing) []Viseme {
	events := []Viseme{{0, "N"}}
	add := func(t float64, shape string) {
		t = math.Round(t*1000) / 1000
		// Times are monotone. Last state wins within one millisecond.
		if len(events) > 0 && events[len(events)-1].T == t {
			events = events[:len(events)-1]
		}
		if len(events) == 0 || events[len(events)-1].V != shape {
			events = append(events, Viseme{t, shape})
		}
	}
	end := 0.0
	for _, row := range rows {
		if row.start-end > .12 {
			add(end, "N")
		}
		if row.end > row.start {
			add(row.start, mouthShape(row.char))
		}
		end = max(end, row.end)
	}
	add(end, "N")
	events = smooth(events)
	if len(events) > maxVisemes {
		events = events[:maxVisemes]
		if events[maxVisemes-2].V == "N" {
			return events[:maxVisemes-1]
		}
		events[maxVisemes-1].V = "N"
	}
	return events
}

// Merge sub-60ms openings into an adjacent open shape, never across a pause.
func smooth(events []Viseme) []Viseme {
	out := events[:0]
	for i, e := range events {
		prev := "N"
		if len(out) > 0 {
			prev = out[len(out)-1].V
			if prev == e.V {
				continue
			}
		}
		if e.V != "N" && i+1 < len(events) && events[i+1].T-e.T < .06-1e-9 {
			if prev != "N" {
				continue // hold the preceding open shape
			}
			if events[i+1].V != "N" {
				events[i+1].T = e.T
				continue
			}
			if len(out) > 0 {
				continue // already closed
			}
			e.V = "N"
		}
		out = append(out, e)
	}
	return out
}

func mouthShape(c rune) string {
	if c >= '0' && c <= '9' {
		return string("IIEAIUOIAO"[c-'0'])
	}
	if c >= 'A' && c <= 'Z' {
		c += 'a' - 'A'
	}
	if c >= 'a' && c <= 'z' {
		switch c {
		case 'a', 'e', 'i', 'o', 'u':
			return string(unicode.ToUpper(c))
		case 'b', 'm', 'p':
			return "N"
		case 'w', 'q':
			return "U"
		case 'y', 'j':
			return "I"
		default:
			return "E"
		}
	}
	// Approximate common Mandarin finals only. Without a pronunciation
	// dictionary, leave unknown characters closed rather than guessing pinyin.
	switch {
	case strings.ContainsRune("啊阿爱哎安按昂奥八吧爸把白百拜半办帮棒包宝保抱才猜菜草差长场唱超打大带待单但当到道家加下想小笑好号哈嗨还海喊看开快来啦辣老妈吗马满慢拿哪那南脑跑让上少杀三啥傻太他她它玩晚王万哇呀要样再在早站张找炸战", c):
		return "A"
	case strings.ContainsRune("一衣你您七四十是时事世试实吃只知直支值之子次字自此地第敌低弟力里离厉立理迷米气起其奇去取区局举女鱼雨语与于预见间点电前先天年面现今新心信进金紧近请轻清情听停挺明名平行赢醒鲸谢些写也别接界解节学月越约雪确决", c):
		return "I"
	case strings.ContainsRune("五我窝握国过果多躲做说错作落火无乌不步部服复出主注祝住入如路录速数书输武舞图兔酷哭回会队水最对推追准稳滚论", c):
		return "U"
	case strings.ContainsRune("二儿而额饿诶恩嗯人很真神什们门等能更冷成生声胜正风分粉本跟个各和喝可了乐呢这着么的得色热车哥飞肥没每美给黑嘿谁为喂", c):
		return "E"
	case strings.ContainsRune("哦喔噢波播破末摸六九有又友油右走手收口头后够都就救流留久牛求球欧中种重终众空红同通动送从冲龙用永勇兄熊", c):
		return "O"
	}
	return "N"
}

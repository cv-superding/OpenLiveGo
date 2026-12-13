package music

import (
	"fmt"
	"slices"
	"strings"
	"time"
)

func shortQuery(text string) string {
	r := []rune(text)
	return string(r[:min(40, len(r))])
}

func pickQuery(text string) string {
	for _, prefix := range []string{"点歌", "点播", "来首", "来一首", "放首"} {
		if body, ok := strings.CutPrefix(text, prefix); ok {
			return shortQuery(strings.Trim(body, " ：:，,。！!~、"))
		}
	}
	return ""
}

func (p *Player) announce(text, key string, priority, seconds int) {
	if p.Announce != nil {
		p.Announce(text, key, priority, time.Duration(seconds)*time.Second)
	}
}

func (p *Player) coolingDown(name string) bool {
	if p.userGap == 0 {
		return false
	}
	now := time.Now()
	if last, ok := p.users[name]; ok && now.Sub(last) < p.userGap {
		return true
	}
	p.users[name] = now
	if len(p.users) > 500 {
		for user, last := range p.users {
			if now.Sub(last) >= p.userGap {
				delete(p.users, user)
			}
		}
	}
	return false
}

// Accept reports whether the chat request was handled, including requests
// answered with a duplicate, limit, or no-match announcement.
func (p *Player) Accept(name, text string) bool {
	if !p.enabled {
		return false
	}
	text = strings.TrimSpace(text)
	if strings.HasPrefix(text, "取消点歌") || strings.HasPrefix(text, "退歌") {
		before := len(p.queue)
		p.queue = slices.DeleteFunc(p.queue, func(e entry) bool { return e.user == name })
		if len(p.queue) == before {
			return false
		}
		p.emit()
		p.announce(name+" 取消了自己的点歌。", "music-cancel:"+name, 40, 12)
		return true
	}
	query := pickQuery(text)
	if query == "" || p.coolingDown(name) {
		return false
	}
	p.refresh(false)
	if len(p.tracks) == 0 {
		p.announce("点歌台还没放歌，先让主播往 music 文件夹里放几首吧。", "music-empty", 35, 20)
		return true
	}
	pending := 0
	if p.current != nil && p.current.user == name {
		pending++
	}
	for _, e := range p.queue {
		if e.user == name {
			pending++
		}
	}
	if pending >= 2 {
		p.announce(name+" 已经点了 2 首，先听完再点吧。", "music-limit:"+name, 35, 15)
		return true
	}
	if len(p.queue) >= p.maxQueue {
		p.announce("点歌队列满了，等下一首放完再点。", "music-queue-full", 35, 15)
		return true
	}
	s, score := p.find(query)
	if s.id == "" {
		var titles []string
		for _, song := range p.tracks[:min(3, len(p.tracks))] {
			titles = append(titles, song.title)
		}
		p.announce("没找到「"+query+"」；曲库里比较接近的有："+strings.Join(titles, "、")+"。", "music-miss:"+name, 35, 15)
		return true
	}
	if (p.current != nil && p.current.id == s.id) || slices.ContainsFunc(p.queue, func(e entry) bool { return e.id == s.id }) {
		p.announce("《"+s.title+"》已经在点歌队列里了。", "music-dup:"+name, 35, 15)
		return true
	}
	p.enqueue(s, name)
	p.emit()
	p.activity(fmt.Sprintf("%s 点歌：%s（匹配度 %.0f%%）", name, s.title, score*100))
	if len(p.queue) == 0 {
		p.announce(name+" 点了《"+s.title+"》，马上放。", "music-play:"+name, 50, 20)
	} else {
		p.announce(fmt.Sprintf("%s 点了《%s》，排在第 %d 首。", name, s.title, len(p.queue)), "music-queue:"+name, 45, 20)
	}
	return true
}

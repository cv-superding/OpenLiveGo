package main

import (
	"math"
	"math/rand/v2"
)

const (
	baseSize = 570 // pet.py canvas height at 96 DPI
	minSize  = 128
	maxSize  = 1024
	fps      = 30
)

func pixels(size, dpi int) int {
	if dpi <= 0 {
		dpi = 96
	}
	return min(2048, (size*dpi+48)/96)
}

func resize(size, steps int) int {
	return max(minSize, min(maxSize, size+steps*48))
}

type action int

const (
	breath action = iota
	nod
	shake
	bounce
	sway
	spin
	pulse
	jitter
	float
	shy
	sleep
	angry
	happy
	surprise
	peek
)

var actions = [...]struct {
	label  string
	frames int
}{
	breath: {"呼吸", 0}, nod: {"点头", 45}, shake: {"摇头", 45},
	bounce: {"弹跳", 30}, sway: {"摇摆", 60}, spin: {"转圈", 60},
	pulse: {"脉冲", 40}, jitter: {"抖动", 30}, float: {"漂浮", 90},
	shy: {"害羞", 60}, sleep: {"睡着", 120}, angry: {"生气", 40},
	happy: {"开心", 50}, surprise: {"惊讶", 30}, peek: {"探头", 45},
}

type motion struct {
	kind        action
	frame, next int
}

func (m *motion) play(a action) {
	*m = motion{kind: a, next: 180 + rand.IntN(221)}
}

func (m *motion) react() { m.play(action(1 + rand.IntN(len(actions)-1))) }

func (m *motion) tick() {
	m.frame++
	if m.kind != breath {
		if m.frame >= actions[m.kind].frames {
			m.play(breath)
		}
		return
	}
	m.next--
	if m.next <= 0 {
		m.react()
	}
}

type pose struct {
	dx, dy, angle, sx, sy, opacity float64
}

func (m motion) pose() pose {
	f := float64(m.frame)
	p := pose{sx: 1, sy: 1, opacity: 1}
	switch m.kind {
	case breath:
		p.sx = 1 + .006*math.Sin(f*.05)
		p.sy = p.sx
	case nod:
		p.dy = 6 * math.Sin(f*.16)
	case shake:
		p.dx = 7 * math.Sin(f*.28)
	case bounce:
		h := math.Sin(math.Pi * f / 30)
		p.dy, p.sx, p.sy = -26*h, 1+.04*h, 1-.06*h
	case sway:
		p.angle = 2.5 * math.Pi / 180 * math.Sin(f*.09)
	case spin:
		p.angle = 2 * math.Pi * f / 60
	case pulse:
		p.sx = 1 + .06*math.Sin(f*.22)
		p.sy = p.sx
	case jitter:
		p.dx, p.dy = 5*rand.Float64()-2.5, 5*rand.Float64()-2.5
	case float:
		p.dy = 8 * math.Sin(f*.045)
	case shy:
		p.opacity, p.sy = .78, .98
	case sleep:
		p.sx, p.sy, p.angle, p.opacity = .92, .86, 4*math.Pi/180, .82
	case angry:
		p.dx, p.dy = 4*math.Sin(f*.6), -1.5
	case happy:
		p.dy = -16 * math.Abs(math.Sin(f*math.Pi/16))
	case surprise:
		h := max(0, 1-f/12)
		p.sx, p.sy, p.dy = 1+.12*h, 1+.12*h, -6*h
	case peek:
		p.sx, p.sy, p.dy = 1.04, 1.04, -14*min(1, f/12)
	}
	return p
}

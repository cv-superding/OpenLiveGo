package main

import (
	"bytes"
	"errors"
	"image"
	"image/color"
	"io/fs"
	"path/filepath"
	"testing"
)

func TestRenderTopDownPremultipliedBGRA(t *testing.T) {
	im := image.NewNRGBA(image.Rect(0, 0, 2, 2))
	im.SetNRGBA(0, 0, color.NRGBA{255, 0, 0, 128})
	im.SetNRGBA(1, 0, color.NRGBA{255, 255, 255, 0})
	im.SetNRGBA(1, 1, color.NRGBA{0, 64, 255, 255})
	src := newSprite(im)
	dst := bytes.Repeat([]byte{0xff}, 16)
	p := motion{}.pose()
	render(dst, 2, src, p)
	want := []byte{0, 0, 128, 128, 0, 0, 0, 0, 0, 0, 0, 0, 255, 64, 0, 255}
	if !bytes.Equal(dst, want) {
		t.Fatalf("BGRA = %v, want %v", dst, want)
	}
	p.opacity = 0.5
	render(dst, 2, src, p)
	if !bytes.Equal(dst[:4], []byte{0, 0, 64, 64}) {
		t.Fatalf("opacity must scale RGB as well as alpha: %v", dst[:4])
	}
}

func TestRenderFiltersAlphaAndClearsPreviousFrame(t *testing.T) {
	im := image.NewNRGBA(image.Rect(0, 0, 2, 1))
	im.SetNRGBA(0, 0, color.NRGBA{255, 0, 0, 255})
	im.SetNRGBA(1, 0, color.NRGBA{0, 255, 0, 0})
	src := newSprite(im)
	dst := make([]byte, 3*3*4)
	p := motion{}.pose()
	render(dst, 3, src, p)
	if !bytes.Equal(dst[16:20], []byte{0, 0, 128, 128}) {
		t.Fatalf("midpoint should have no green fringe: %v", dst[16:20])
	}
	p.dx = 570 // one full canvas to the right at any size
	render(dst, 3, src, p)
	if !bytes.Equal(dst, make([]byte, len(dst))) {
		t.Fatalf("off-canvas frame should be clear, got %v", dst)
	}
}

func TestSpinKeepsSpriteOnCanvas(t *testing.T) {
	im := image.NewRGBA(image.Rect(0, 0, 3, 3))
	im.SetRGBA(1, 0, color.RGBA{255, 255, 255, 255})
	dst := make([]byte, 3*3*4)
	render(dst, 3, newSprite(im), motion{kind: spin, frame: 15}.pose())
	if dst[4*(1*3+2)+3] != 255 {
		t.Fatal("quarter-turn should move top center to middle right")
	}
}

func TestSpriteFromRoot(t *testing.T) {
	if _, err := loadSprite("no-such-pet-root"); !errors.Is(err, fs.ErrNotExist) {
		t.Fatalf("missing sprite: %v", err)
	}
	src, err := loadSprite(filepath.Join("..", ".."))
	if err != nil {
		t.Fatal(err)
	}
	dst := make([]byte, 128*128*4)
	render(dst, 128, src, motion{}.pose())
	if dst[3] != 0 || dst[4*(64*128+64)+3] == 0 {
		t.Fatal("expected transparent corner and visible pet")
	}
}

func TestIdleAndReactionTiming(t *testing.T) {
	var m motion
	m.play(breath)
	if m.next < 180 || m.next > 400 {
		t.Fatalf("idle delay = %d frames", m.next)
	}
	m.tick()
	if m.pose().sy == 1 {
		t.Fatal("idle pose is static")
	}
	m.next = 1
	m.tick()
	if m.kind == breath || m.frame != 0 {
		t.Fatalf("no spontaneous reaction: %+v", m)
	}
	m.play(bounce)
	for range 15 {
		m.tick()
	}
	if m.pose().dy >= 0 {
		t.Fatal("bounce should lift the pet")
	}
	for range 15 {
		m.tick()
	}
	if m.kind != breath || m.frame != 0 {
		t.Fatalf("did not return to breathing: %+v", m)
	}
}

func TestSizeAndDPI(t *testing.T) {
	for _, tc := range []struct{ size, dpi, want int }{
		{570, 96, 570}, {570, 144, 855}, {571, 120, 714},
		{570, 0, 570}, {1024, 384, 2048},
	} {
		if got := pixels(tc.size, tc.dpi); got != tc.want {
			t.Errorf("pixels(%d, %d) = %d, want %d", tc.size, tc.dpi, got, tc.want)
		}
	}
	if resize(140, -1) != 128 || resize(1000, 1) != 1024 || resize(570, 1) <= 570 {
		t.Fatal("resizing should stay within logical size limits")
	}
}

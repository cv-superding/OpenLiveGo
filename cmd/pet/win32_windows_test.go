//go:build windows

package main

import "testing"

func TestSignedMouseData(t *testing.T) {
	if x, y := coords(0xfffefffb); x != -5 || y != -2 {
		t.Fatalf("negative monitor coordinates decoded as (%d, %d)", x, y)
	}
	if wheelDelta(0xff880001) != -120 || wheelDelta(0x00780000) != 120 {
		t.Fatal("lost mouse wheel direction")
	}
}

// Exercise the actual GDI allocations without creating a window or showing UI.
func TestOffscreenSurface(t *testing.T) {
	s, err := newSurface(17)
	if err != nil {
		t.Fatal(err)
	}
	defer s.close()
	if len(s.bits) != 17*17*4 {
		t.Fatalf("DIB size = %d", len(s.bits))
	}
	s.bits[len(s.bits)-1] = 0xff
	s.close()
	if s.bits != nil || s.dc != 0 {
		t.Fatal("surface still references released GDI objects")
	}
}

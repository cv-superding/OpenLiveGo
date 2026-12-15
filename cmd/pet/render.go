package main

import (
	"fmt"
	"image"
	"image/draw"
	"image/png"
	"math"
	"os"
	"path/filepath"
)

const spritePath = "assets/chibi/chibi_base.png"

func loadSprite(root string) (*image.RGBA, error) {
	name := filepath.Join(root, spritePath)
	f, err := os.Open(name)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	im, err := png.Decode(f)
	if err != nil {
		return nil, fmt.Errorf("decode %s: %w", name, err)
	}
	return newSprite(im), nil
}

// Premultiply once, before filtering. A transparent one-pixel border lets the
// bilinear sampler read all four neighbors even at the edge of the PNG.
func newSprite(im image.Image) *image.RGBA {
	b := im.Bounds()
	src := image.NewRGBA(image.Rect(0, 0, b.Dx()+2, b.Dy()+2))
	draw.Draw(src, src.Rect.Inset(1), im, b.Min, draw.Src)
	return src
}

// render writes directly into a reusable top-down, premultiplied BGRA DIB.
func render(dst []byte, n int, src *image.RGBA, p pose) {
	clear(dst)
	w, h := src.Rect.Dx()-2, src.Rect.Dy()-2
	scale := float64(n) / float64(max(w, h))
	// Scale from the feet, but rotate around the center so a spin stays visible.
	cx := float64(n)/2 + p.dx*float64(n)/baseSize
	cy := float64(n)/2 + p.dy*float64(n)/baseSize + (1-p.sy)*float64(h)*scale/2
	sin, cos := math.Sincos(p.angle)
	sx, sy := 1/(scale*p.sx), 1/(scale*p.sy)
	alpha := uint32(p.opacity*256 + .5)

	for y := range n {
		// Inverse map pixel centers; advance one affine step per column.
		x0, y0 := .5-cx, float64(y)+.5-cy
		u := float64(w+1)/2 + (cos*x0+sin*y0)*sx
		v := float64(h+1)/2 + (cos*y0-sin*x0)*sy
		for x := 0; x < n; x, u, v = x+1, u+cos*sx, v-sin*sy {
			if u < .5 || v < .5 || u >= float64(w)+.5 || v >= float64(h)+.5 {
				continue
			}
			i := int(v)*src.Stride + int(u)*4
			a, b := src.Pix[i:i+8], src.Pix[i+src.Stride:i+src.Stride+8]
			if a[3]|a[7]|b[3]|b[7] == 0 {
				continue
			}
			fx, fy := uint32((u-float64(int(u)))*256), uint32((v-float64(int(v)))*256)
			out := (y*n + x) * 4
			for k, c := range [4]int{2, 1, 0, 3} {
				top := uint32(a[c])*(256-fx) + uint32(a[c+4])*fx
				bottom := uint32(b[c])*(256-fx) + uint32(b[c+4])*fx
				// Two 8-bit weights and opacity, rounded back to a byte.
				dst[out+k] = byte(((top*(256-fy)+bottom*fy)*alpha + 1<<23) >> 24)
			}
		}
	}
}

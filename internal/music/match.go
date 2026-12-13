package music

import (
	"strings"
	"unicode"
	"unicode/utf8"
)

func normalize(s string) string {
	return strings.Map(func(r rune) rune {
		if unicode.IsLetter(r) || unicode.IsNumber(r) {
			return unicode.ToLower(r)
		}
		return -1
	}, s)
}

// SequenceMatcher counts the longest contiguous match, then matches the
// pieces on either side. Keep the earliest occurrence on equal lengths.
func matchingRunes(a, b []rune) int {
	var ai, bi, size int
	for i := 0; i+size < len(a); i++ {
		for j := 0; j+size < len(b); j++ {
			k := 0
			for i+k < len(a) && j+k < len(b) && a[i+k] == b[j+k] {
				k++
			}
			if k > size {
				ai, bi, size = i, j, k
			}
		}
	}
	if size == 0 {
		return 0
	}
	return size + matchingRunes(a[:ai], b[:bi]) + matchingRunes(a[ai+size:], b[bi+size:])
}

func similarity(q, name string) float64 {
	if name == "" {
		return 0
	}
	if q == name {
		return 1
	}
	m, n := utf8.RuneCountInString(q), utf8.RuneCountInString(name)
	if strings.Contains(name, q) {
		return .92 - .2*float64(n-m)/float64(n)
	}
	if strings.Contains(q, name) {
		return .82
	}
	if 2*float64(min(m, n)) < .55*float64(m+n) {
		return 0
	}
	return 2 * float64(matchingRunes([]rune(q), []rune(name))) / float64(m+n)
}

func (p *Player) find(query string) (track, float64) {
	q := normalize(query)
	var best track
	var score float64
	if q == "" {
		return best, 0
	}
	for _, s := range p.tracks {
		// Normalizing the full stem also produces artist+title.
		value := similarity(q, normalize(s.name))
		if s.artist != "" {
			value = max(value, similarity(q, normalize(s.title)), similarity(q, normalize(s.artist)))
		}
		if value > score && value >= .55 {
			best, score = s, value
			if score == 1 {
				break
			}
		}
	}
	return best, score
}

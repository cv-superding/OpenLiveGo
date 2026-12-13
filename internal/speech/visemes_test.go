package speech

import (
	"encoding/json"
	"slices"
	"strings"
	"testing"
)

func alignment(text string, starts, ends any) map[string]any {
	return map[string]any{
		"characters":                    strings.Split(text, ""),
		"character_start_times_seconds": starts,
		"character_end_times_seconds":   ends,
	}
}

func alignedAudio(t *testing.T, original, normalized any, frameCount int) []Viseme {
	t.Helper()
	body, err := json.Marshal(map[string]any{
		"audio_base64": frames(frameCount), "alignment": original, "normalized_alignment": normalized,
	})
	if err != nil {
		t.Fatal(err)
	}
	a, err := Synthesize(t.Context(), jsonClient(string(body)), fixtureEnv(), "do not invent timings", false, 60)
	if err != nil {
		t.Fatal(err)
	}
	return a.Visemes
}

func TestOfflineMouthShapes(t *testing.T) {
	for text, want := range map[string][]Viseme{
		"": {{0, "N"}}, "你好": {{0, "I"}, {.5, "A"}, {1, "N"}},
		"开播了！":     {{0, "A"}, {.25, "O"}, {.5, "E"}, {.75, "N"}},
		"我的队友":     {{0, "U"}, {.25, "E"}, {.5, "U"}, {.75, "O"}, {1, "N"}},
		"家天女乌国欧恩。": {{0, "A"}, {.125, "I"}, {.375, "U"}, {.625, "O"}, {.75, "E"}, {.875, "N"}},
		"28":       {{0, "E"}, {.5, "A"}, {1, "N"}},
		"aBmPjqZ!": {{0, "A"}, {.125, "N"}, {.5, "I"}, {.625, "U"}, {.75, "E"}, {.875, "N"}},
		"かな!":      {{0, "N"}},
	} {
		a, err := Synthesize(t.Context(), nil, nil, text, true, 1)
		if err != nil || !slices.Equal(a.Visemes, want) {
			t.Errorf("%q: %v, %v; want %v", text, a.Visemes, err, want)
		}
	}
}

func TestAlignmentSelection(t *testing.T) {
	original := alignment("a", []float64{0}, []float64{.1})
	cjk := alignment("小鲸鱼", []float64{0, .1, .2}, []float64{.1, .2, .3})
	normal := alignment("o", []float64{0}, []float64{.2})
	for _, tc := range []struct {
		name                 string
		original, normalized any
		want                 []Viseme
	}{
		{"original CJK", cjk, normal, []Viseme{{0, "A"}, {.1, "I"}, {.3, "N"}}},
		{"normalized", original, normal, []Viseme{{0, "O"}, {.2, "N"}}},
		{"invalid normalized", original, true, []Viseme{{0, "A"}, {.1, "N"}}},
		{"invalid original", "bad", normal, []Viseme{{0, "O"}, {.2, "N"}}},
		{"no usable alignment", nil, 123, nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if got := alignedAudio(t, tc.original, tc.normalized, 40); !slices.Equal(got, tc.want) {
				t.Errorf("got %v; want %v", got, tc.want)
			}
		})
	}
}

func TestInvalidTimingDoesNotDiscardAudioOrInventVisemes(t *testing.T) {
	long := make([]float64, 4097)
	long[0] = .1
	multi := alignment("a", []float64{0}, []float64{.3})
	multi["characters"] = []string{"ab"}
	for name, bad := range map[string]any{
		"wide character":    multi,
		"mismatched arrays": alignment("aa", []float64{0}, []float64{.2}),
		"zero length":       alignment("a", []float64{.1}, []float64{.1}),
		"negative":          alignment("a", []float64{-.1}, []float64{.3}),
		"null":              alignment("a", []any{nil}, []float64{.3}),
		"bool":              alignment("a", []bool{false}, []float64{.3}),
		"overflow":          alignment("a", []float64{0}, []json.Number{"1e999"}),
		"decreasing":        alignment("ae", []float64{.2, .1}, []float64{.4, .3}),
		"backwards":         alignment("ae", []float64{0, .4}, []float64{.2, .3}),
		"too late":          alignment("a", []float64{0}, []float64{1.3}),
		"too many":          alignment(strings.Repeat("a", 4097), make([]float64, 4097), long),
	} {
		if got := alignedAudio(t, bad, nil, 40); len(got) != 0 {
			t.Errorf("accepted %s: %v", name, got)
		}
	}
}

func TestTimeline(t *testing.T) {
	for _, tc := range []struct {
		name, text   string
		starts, ends []float64
		want         []Viseme
	}{
		{"gaps", "aaei", []float64{0, .1, .5, .6}, []float64{.1, .2, .6, .7}, []Viseme{{0, "A"}, {.2, "N"}, {.5, "E"}, {.6, "I"}, {.7, "N"}}},
		{"rounding", "a,e", []float64{.1504, .2544, .3014}, []float64{.2544, .3014, .4054}, []Viseme{{0, "N"}, {.15, "A"}, {.254, "N"}, {.301, "E"}, {.405, "N"}}},
		{"collision", "ae", []float64{0, .0002}, []float64{.0002, .1}, []Viseme{{0, "E"}, {.1, "N"}}},
		{"short openings", "aei,o", []float64{0, .035, .07, .105, .12}, []float64{.035, .07, .105, .12, .22}, []Viseme{{0, "E"}, {.105, "N"}, {.12, "O"}, {.22, "N"}}},
		{"isolated", "a", []float64{.2}, []float64{.23}, []Viseme{{0, "N"}}},
		{"clamp", "a", []float64{0}, []float64{1.2}, []Viseme{{0, "A"}, {1.045, "N"}}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			got := alignedAudio(t, alignment(tc.text, tc.starts, tc.ends), nil, 40)
			if !slices.Equal(got, tc.want) {
				t.Errorf("got %v; want %v", got, tc.want)
			}
		})
	}
}

func TestTimelineClosesAtTruncation(t *testing.T) {
	starts, ends := make([]float64, 700), make([]float64, 700)
	for i := range starts {
		starts[i], ends[i] = float64(i)*.07, float64(i+1)*.07
	}
	got := alignedAudio(t, alignment(strings.Repeat("ae", 350), starts, ends), nil, 1900)
	if len(got) != 600 || got[599] != (Viseme{41.93, "N"}) {
		t.Fatalf("missing neutral cutoff, got %d events", len(got))
	}
}

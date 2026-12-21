package game

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"math"
	"regexp"
	"slices"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"
)

const maxContextBytes = 4 << 10
const contextFreshness = 15_000
const maxCheckpointAge = 7 * 24 * 60 * 60 * 1000
const maxEventAge = 8_000

const VisitedNodesSemanticsRecordedNodesNotFloor = "recorded_nodes_not_floor"
const CheckpointSemanticsOnlyNotCurrent = "checkpoint_only_not_current"

var gamePhases = map[string]bool{
	"Combat": true, "Map": true, "Reward": true, "Event": true,
	"Shop": true, "Rest": true, "CardSelect": true, "GameOver": true, "unknown": true,
}

var eventKinds = map[string]bool{
	"action_attempt": true, "run_result": true, "phase_change": true,
}

var gameCharacters = map[string]bool{
	"IRONCLAD": true, "SILENT": true, "REGENT": true,
	"NECROBINDER": true, "DEFECT": true, "FOOL": true,
}

var unsafeContextText = regexp.MustCompile(`(?i)(?:https?://|ftp://|www\.|[a-z]:\\|\\\\[^\\]+\\|/(?:home|users|var|etc|tmp|root|mnt)/|(?:api[_-]?key|access[_-]?token|password|passwd|secret|authorization)\s*[:=]|sk-[a-z0-9_-]{12,}|<\s*script|javascript:|data:text/html|\b(?:eval|exec)\s*\()`)

// Context is an untrusted, read-only game snapshot for one model request.
// Its content is deliberately excluded from the public game projection.
type Context struct {
	Status                string        `json:"status"`
	Source                string        `json:"source"`
	ObservedAtMS          int64         `json:"observed_at_ms"`
	ExpiresAtMS           int64         `json:"expires_at_ms"`
	ProjectedAtMS         int64         `json:"projected_at_ms"`
	Character             string        `json:"character"`
	Act                   *int          `json:"act"`
	Phase                 string        `json:"phase"`
	VisitedNodes          *int          `json:"visited_nodes"`
	VisitedNodesSemantics string        `json:"visited_nodes_semantics"`
	Checkpoint            Checkpoint    `json:"checkpoint"`
	Decision              *Decision     `json:"decision"`
	Events                []RecentEvent `json:"events"`
	Floor                 Unknown       `json:"floor"`
	Turn                  Unknown       `json:"turn"`
	Encounter             Unknown       `json:"encounter"`
	Hand                  Unknown       `json:"hand"`
	EnemyIntent           Unknown       `json:"enemy_intent"`
}

type Checkpoint struct {
	CheckpointAtMS *int64 `json:"checkpoint_at_ms"`
	AgeMS          *int64 `json:"age_ms"`
	HP             *int64 `json:"hp"`
	MaxHP          *int64 `json:"max_hp"`
	Gold           *int64 `json:"gold"`
	Semantics      string `json:"semantics"`
}

type Decision struct {
	ID             string   `json:"id"`
	AtMS           int64    `json:"at_ms"`
	AgeMS          int64    `json:"age_ms"`
	Phase          string   `json:"phase"`
	Recommended    *string  `json:"recommended"`
	RecordedChoice *string  `json:"recorded_choice"`
	WinProbability *float64 `json:"win_probability"`
}

type RecentEvent struct {
	ID    string `json:"id"`
	AtMS  int64  `json:"at_ms"`
	AgeMS int64  `json:"age_ms"`
	Kind  string `json:"kind"`
	Text  string `json:"text"`
}

type Unknown struct{}

func (Unknown) MarshalJSON() ([]byte, error) { return []byte("null"), nil }
func (*Unknown) UnmarshalJSON(raw []byte) error {
	if !isNull(raw) {
		return errors.New("unsupported game context field denied")
	}
	return nil
}

// ParseContext strictly decodes and validates one game context object.
func ParseContext(raw []byte, now time.Time) (*Context, error) {
	if len(raw) == 0 || len(raw) > maxContextBytes || !utf8.Valid(raw) || !validJSONWithoutDuplicateKeys(raw) {
		return nil, errors.New("game context size or JSON denied")
	}
	value, err := decodeExact[Context](raw, []string{
		"status", "source", "observed_at_ms", "expires_at_ms", "projected_at_ms", "character", "act", "phase",
		"visited_nodes", "visited_nodes_semantics", "checkpoint", "decision", "events",
		"floor", "turn", "encounter", "hand", "enemy_intent",
	}, "act", "visited_nodes", "decision", "floor", "turn", "encounter", "hand", "enemy_intent")
	if err != nil {
		return nil, errors.New("game context invalid")
	}
	var fields map[string]json.RawMessage
	_ = json.Unmarshal(raw, &fields)
	value.Checkpoint, err = decodeExact[Checkpoint](fields["checkpoint"], []string{"checkpoint_at_ms", "age_ms", "hp", "max_hp", "gold", "semantics"}, "checkpoint_at_ms", "age_ms", "hp", "max_hp", "gold")
	if err != nil {
		return nil, errors.New("game checkpoint invalid")
	}
	if !isNull(fields["decision"]) {
		decision, err := decodeExact[Decision](fields["decision"], []string{"id", "at_ms", "age_ms", "phase", "recommended", "recorded_choice", "win_probability"}, "recommended", "recorded_choice", "win_probability")
		if err != nil {
			return nil, errors.New("game decision invalid")
		}
		value.Decision = &decision
	}
	var eventValues []json.RawMessage
	if err := json.Unmarshal(fields["events"], &eventValues); err != nil || eventValues == nil {
		return nil, errors.New("game events invalid")
	}
	value.Events = make([]RecentEvent, len(eventValues))
	for i, eventRaw := range eventValues {
		value.Events[i], err = decodeExact[RecentEvent](eventRaw, []string{"id", "at_ms", "age_ms", "kind", "text"})
		if err != nil {
			return nil, errors.New("game event invalid")
		}
	}
	if err := value.Validate(now); err != nil {
		return nil, err
	}
	return &value, nil
}

// Validate enforces the context schema, size limits, safe text and freshness.
func (c Context) Validate(now time.Time) error {
	nowMS := now.UnixMilli()
	if c.Status != "running" && c.Status != "demo" || c.Source != "live" && c.Source != "demo" ||
		(c.Status == "demo") != (c.Source == "demo") {
		return errors.New("game context source or status denied")
	}
	if c.ObservedAtMS > c.ProjectedAtMS || c.ProjectedAtMS > nowMS || c.ObservedAtMS > nowMS || c.ExpiresAtMS <= nowMS || c.ExpiresAtMS-c.ObservedAtMS != contextFreshness {
		return errors.New("game context stale or expired")
	}
	if !gameCharacters[c.Character] || c.Act != nil && (*c.Act < 1 || *c.Act > 100) || !gamePhases[c.Phase] ||
		c.VisitedNodes != nil && (*c.VisitedNodes < 0 || *c.VisitedNodes > 10_000) ||
		c.VisitedNodesSemantics != VisitedNodesSemanticsRecordedNodesNotFloor {
		return errors.New("game context projection denied")
	}
	if err := c.Checkpoint.validate(c.ProjectedAtMS, now); err != nil {
		return err
	}
	if c.Decision != nil {
		if err := c.Decision.validate(c.ProjectedAtMS, now); err != nil {
			return err
		}
	}
	if len(c.Events) > 4 {
		return errors.New("game context event count denied")
	}
	for i := range c.Events {
		if err := c.Events[i].validate(c.ProjectedAtMS, now); err != nil {
			return err
		}
	}
	encoded, err := json.Marshal(c)
	if err != nil || len(encoded) > maxContextBytes {
		return errors.New("game context size denied")
	}
	return nil
}

func (c Checkpoint) validate(observedAtMS int64, now time.Time) error {
	if c.Semantics != CheckpointSemanticsOnlyNotCurrent {
		return errors.New("checkpoint semantics denied")
	}
	values := []*int64{c.AgeMS, c.HP, c.MaxHP, c.Gold}
	if c.CheckpointAtMS == nil {
		for _, value := range values {
			if value != nil {
				return errors.New("checkpoint without timestamp denied")
			}
		}
		return nil
	}
	age := observedAtMS - *c.CheckpointAtMS
	if age < 0 || age > maxCheckpointAge || c.AgeMS == nil || *c.AgeMS != age || now.UnixMilli()-*c.CheckpointAtMS > maxCheckpointAge || *c.CheckpointAtMS > now.UnixMilli() {
		return errors.New("checkpoint age denied")
	}
	if c.HP != nil && (*c.HP < 0 || *c.HP > 10_000) || c.MaxHP != nil && (*c.MaxHP < 1 || *c.MaxHP > 10_000) || c.Gold != nil && (*c.Gold < 0 || *c.Gold > 1_000_000) {
		return errors.New("checkpoint value denied")
	}
	if c.HP != nil && c.MaxHP != nil && *c.HP > *c.MaxHP {
		return errors.New("checkpoint health denied")
	}
	return nil
}

func (d Decision) validate(observedAtMS int64, now time.Time) error {
	if !safeOpaqueID(d.ID) || !gamePhases[d.Phase] || d.AtMS > now.UnixMilli() || d.AgeMS < 0 || d.AgeMS != observedAtMS-d.AtMS || d.AgeMS > maxCheckpointAge || now.UnixMilli()-d.AtMS > maxCheckpointAge {
		return errors.New("game decision denied")
	}
	for _, value := range []*string{d.Recommended, d.RecordedChoice} {
		if value != nil && !safeText(*value, 480, false) {
			return errors.New("game decision text denied")
		}
	}
	if d.WinProbability != nil && (math.IsNaN(*d.WinProbability) || math.IsInf(*d.WinProbability, 0) || *d.WinProbability < 0 || *d.WinProbability > 1) {
		return errors.New("game decision probability denied")
	}
	return nil
}

func (e RecentEvent) validate(observedAtMS int64, now time.Time) error {
	if !safeOpaqueID(e.ID) || !eventKinds[e.Kind] || !safeText(e.Text, 480, true) || e.AtMS > now.UnixMilli() ||
		e.AgeMS < 0 || e.AgeMS != observedAtMS-e.AtMS || now.UnixMilli()-e.AtMS > maxEventAge {
		return errors.New("game event denied")
	}
	return nil
}

// Demo reports whether this snapshot is synthetic.
func (c Context) Demo() bool { return c.Status == "demo" && c.Source == "demo" }

// SafeText returns content values so the host's moderation policy can inspect
// them without treating the JSON schema and bookkeeping as viewer text.
func (c Context) SafeText() string {
	parts := []string{c.Status, c.Source, c.Character, c.Phase}
	if c.Decision != nil {
		parts = append(parts, c.Decision.ID, c.Decision.Phase)
		if c.Decision.Recommended != nil {
			parts = append(parts, *c.Decision.Recommended)
		}
		if c.Decision.RecordedChoice != nil {
			parts = append(parts, *c.Decision.RecordedChoice)
		}
	}
	for _, event := range c.Events {
		parts = append(parts, event.ID, event.Kind, event.Text)
	}
	return strings.Join(parts, " ")
}

func safeOpaqueID(value string) bool {
	if !safeText(value, 96, true) {
		return false
	}
	for i, r := range value {
		alphaNumeric := r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' || r >= '0' && r <= '9'
		if i == 0 && !alphaNumeric || i > 0 && !alphaNumeric && r != '.' && r != '_' && r != ':' && r != '-' {
			return false
		}
	}
	return true
}

func safeText(value string, maxBytes int, required bool) bool {
	if value == "" {
		return !required
	}
	if !utf8.ValidString(value) || strings.TrimSpace(value) != value || len(value) > maxBytes || unsafeContextText.MatchString(value) {
		return false
	}
	for _, r := range value {
		if unicode.IsControl(r) || unicode.Is(unicode.Cf, r) {
			return false
		}
	}
	return true
}

func isNull(raw json.RawMessage) bool { return bytes.Equal(bytes.TrimSpace(raw), []byte("null")) }

func decodeExact[T any](raw []byte, required []string, nullable ...string) (T, error) {
	var zero T
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(raw, &fields); err != nil || fields == nil || len(fields) != len(required) {
		return zero, errors.New("object fields denied")
	}
	for _, name := range required {
		field, ok := fields[name]
		if !ok {
			return zero, errors.New("required field missing")
		}
		if isNull(field) && !slices.Contains(nullable, name) {
			return zero, errors.New("null required value")
		}
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	var result T
	if err := dec.Decode(&result); err != nil {
		return zero, err
	}
	var extra any
	if err := dec.Decode(&extra); !errors.Is(err, io.EOF) {
		return zero, errors.New("trailing data")
	}
	return result, nil
}

func validJSONWithoutDuplicateKeys(raw []byte) bool {
	dec := json.NewDecoder(bytes.NewReader(raw))
	if scanJSONValue(dec) != nil {
		return false
	}
	var extra any
	return errors.Is(dec.Decode(&extra), io.EOF)
}

func scanJSONValue(dec *json.Decoder) error {
	token, err := dec.Token()
	if err != nil {
		return err
	}
	delim, ok := token.(json.Delim)
	if !ok {
		return nil
	}
	switch delim {
	case '{':
		seen := map[string]bool{}
		for dec.More() {
			keyToken, err := dec.Token()
			if err != nil {
				return err
			}
			key, ok := keyToken.(string)
			if !ok || seen[key] {
				return errors.New("duplicate object key")
			}
			seen[key] = true
			if err := scanJSONValue(dec); err != nil {
				return err
			}
		}
		_, err := dec.Token()
		return err
	case '[':
		for dec.More() {
			if err := scanJSONValue(dec); err != nil {
				return err
			}
		}
		_, err := dec.Token()
		return err
	default:
		return errors.New("invalid JSON delimiter")
	}
}

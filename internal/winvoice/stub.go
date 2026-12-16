//go:build !windows

package winvoice

import (
	"context"
	"errors"
	"fmt"

	"github.com/cv-superding/OpenLiveGo/internal/speech"
)

func synthesize(context.Context, string, float64) (speech.Audio, error) {
	return speech.Audio{}, fmt.Errorf("winvoice: Windows SAPI required: %w", errors.ErrUnsupported)
}

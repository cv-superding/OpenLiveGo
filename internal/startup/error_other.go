//go:build !windows

package startup

import (
	"fmt"
	"os"
)

func ReportError(title string, err error) {
	fmt.Fprintln(os.Stderr, title+":", err)
}

// Command winicon builds one Windows resource object for both OpenLive programs.
// Run from the project root with: go run -C tools/winicon .
package main

import (
	"bytes"
	"errors"
	"log"
	"os"
	"runtime"

	"github.com/tc-hib/winres"
)

func main() {
	if err := generate(); err != nil {
		log.Fatal("OpenLive icon: ", err)
	}
}

func generate() error {
	file, err := os.Open("../../app-icon.ico")
	if err != nil {
		return err
	}
	defer file.Close()
	icon, err := winres.LoadICO(file)
	if err != nil {
		return err
	}
	var resources winres.ResourceSet
	if err := resources.SetIcon(winres.ID(1), icon); err != nil {
		return err
	}
	if resources.Count() < 2 { // One group plus at least one image.
		return errors.New("app-icon.ico contains no images")
	}
	var obj bytes.Buffer
	if err := resources.WriteObject(&obj, winres.Arch(runtime.GOARCH)); err != nil {
		return err
	}
	return os.WriteFile("../../internal/startup/appicon_windows_"+runtime.GOARCH+".syso", obj.Bytes(), 0644)
}

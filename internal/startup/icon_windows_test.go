//go:build windows

package startup

import (
	"bytes"
	"encoding/binary"
	"os"
	"path/filepath"
	"testing"

	"golang.org/x/sys/windows"
)

// Opt in after tools/windows/Build-Go.bat --with-pet: a source checkout need not contain any EXEs.
func TestBuiltIcons(t *testing.T) {
	if os.Getenv("OPENLIVE_TEST_BUILD") != "1" {
		t.Skip("set OPENLIVE_TEST_BUILD=1 after tools/windows/Build-Go.bat --with-pet")
	}
	root, err := filepath.Abs("../..")
	if err != nil {
		t.Fatal(err)
	}
	ico, err := os.ReadFile(filepath.Join(root, "app-icon.ico"))
	if err != nil {
		t.Fatal(err)
	}
	le := binary.LittleEndian
	if len(ico) < 6 || le.Uint16(ico[2:]) != 1 || le.Uint16(ico[4:]) == 0 {
		t.Fatal("invalid app-icon.ico header")
	}
	count := int(le.Uint16(ico[4:]))
	if len(ico) < 6+16*count {
		t.Fatal("incomplete app-icon.ico directory")
	}
	for _, name := range []string{"OpenLiveGo.exe", filepath.Join("build", "legacy", "desktop-pet", "OpenLiveGo-pet.exe")} {
		t.Run(name, func(t *testing.T) {
			module, err := windows.LoadLibraryEx(filepath.Join(root, name), 0, windows.LOAD_LIBRARY_AS_DATAFILE)
			if err != nil {
				t.Fatal(err)
			}
			defer windows.FreeLibrary(module)
			resource := func(typ windows.ResourceID, id uint16) []byte {
				t.Helper()
				info, err := windows.FindResource(module, windows.ResourceID(id), typ)
				if err != nil {
					t.Fatalf("missing Windows resource type %d id %d: %v", typ, id, err)
				}
				data, err := windows.LoadResourceData(module, info)
				if err != nil {
					t.Fatal(err)
				}
				return data
			}
			group := resource(windows.RT_GROUP_ICON, 1)
			if len(group) != 6+14*count || !bytes.Equal(group[:6], ico[:6]) {
				t.Fatal("icon group does not match app-icon.ico")
			}
			for i := range count {
				entry := ico[6+i*16:]
				dir := group[6+i*14:]
				image := resource(windows.RT_ICON, le.Uint16(dir[12:]))
				start, size := int(le.Uint32(entry[12:])), int(le.Uint32(entry[8:]))
				if !bytes.Equal(dir[:12], entry[:12]) || !bytes.Equal(image, ico[start:start+size]) {
					t.Fatalf("icon image %d differs from app-icon.ico", i)
				}
			}
			t.Logf("matched all %d icon sizes", count)
		})
	}
}

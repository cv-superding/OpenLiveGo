package desktop

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestPreferencesPersonaMissingAndConfiguredCard(t *testing.T) {
	root, dir := prefProject(t)
	v := prefCall(t, root, "get_persona", true)
	if v["exists"] != false || v["text"] != "" || !strings.HasSuffix(filepath.ToSlash(v["path"].(string)), "memory/角色卡.md") {
		t.Fatal("missing card should be editable")
	}
	if files, err := os.ReadDir(dir); err != nil || len(files) != 0 {
		t.Fatal("read created a file or directory")
	}
	prefCall(t, root, "save_persona", true, "默认卡")
	if prefBytes(t, dir, "memory/角色卡.md") != "默认卡" {
		t.Fatal("default card not saved")
	}
	prefPut(t, dir, "config.yaml", "other: PRIVATE\npersona: {card: memory/自定义.md}\n")
	prefPut(t, dir, "memory/自定义.md", "\ufeff初始卡\r\n")
	v = prefCall(t, root, "get_persona", true)
	if v["exists"] != true || v["text"] != "初始卡\n" || !strings.HasSuffix(v["path"].(string), "自定义.md") {
		t.Fatal("did not use configured card or normalize text for textarea")
	}
	for _, value := range []any{"  \n", strings.Repeat("卡", 40001), map[string]string{"path": "other.md", "text": "write"}} {
		prefCall(t, root, "save_persona", false, value)
	}
	if prefBytes(t, dir, "memory/自定义.md") != "\ufeff初始卡\r\n" {
		t.Fatal("rejected save modified the card")
	}
	prefCall(t, root, "save_persona", true, "新卡\n第二行")
	if prefCall(t, root, "get_persona", true)["text"] != "新卡\n第二行" || prefBytes(t, dir, "memory/角色卡.md") != "默认卡" {
		t.Fatal("persona edit affected another card")
	}
	if files, err := os.ReadDir(filepath.Join(dir, "memory")); err != nil || len(files) != 2 {
		t.Fatal("card save left extra files")
	}
}

func TestPreferencesPersonaRefusesUntrustedPaths(t *testing.T) {
	root, dir := prefProject(t)
	prefPut(t, root, "outside.md", "PRIVATE")
	prefPut(t, dir, ".env", "OTHER_OPT=PRIVATE")
	prefCall(t, root, "get_persona", false, "../outside.md")
	for _, name := range []string{"../outside.md", `..\outside.md`, `C:\outside.md`, "/outside.md", "memory/../outside.md", ".env", "memory/users.json", "memory/file.md:hidden.md", ".git/notes.md"} {
		prefPut(t, dir, "config.yaml", "persona: {card: '"+name+"'}\n")
		prefCall(t, root, "get_persona", false)
		prefCall(t, root, "save_persona", false, "new")
	}
	prefPut(t, dir, "config.yaml", "persona: [PRIVATE")
	prefCall(t, root, "save_persona", false, "new")
	if prefBytes(t, root, "outside.md") != "PRIVATE" || prefBytes(t, dir, ".env") != "OTHER_OPT=PRIVATE" {
		t.Fatal("non-card data was modified")
	}
}

func TestPreferencesPersonaRefusesLinkedCardOrParent(t *testing.T) {
	root, dir := prefProject(t)
	prefPut(t, dir, ".env", "OTHER_OPT=PRIVATE")
	if err := os.Symlink(".env", filepath.Join(dir, "card.md")); err != nil {
		t.Skip("symlinks unavailable")
	}
	prefPut(t, dir, "config.yaml", "persona: {card: card.md}")
	prefCall(t, root, "get_persona", false)
	prefCall(t, root, "save_persona", false, "new")
	if err := os.Symlink(root, filepath.Join(dir, "memory")); err != nil {
		t.Skip("directory symlinks unavailable")
	}
	prefPut(t, dir, "config.yaml", "{}")
	prefCall(t, root, "get_persona", false)
	prefCall(t, root, "save_persona", false, "new")
}

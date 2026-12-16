package live

import (
	"context"
	"errors"
	"net/http"
	"os"
	"os/exec"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
)

// The tag this Go port was based on, not a published version of the port.
const baseTag = "v1.7.8"

var stableTag = regexp.MustCompile(`^v(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})$`)

func components(tag string) []int {
	m := stableTag.FindStringSubmatch(tag)
	if m == nil {
		return nil
	}
	v := make([]int, 3)
	for i, part := range m[1:] {
		v[i], _ = strconv.Atoi(part)
	}
	return v
}

// Only use the signed-in CLI for the fixed repository. No login prompts,
// installation, token handling, user-specified targets or downloads.
func githubRelease(ctx context.Context) (string, error) {
	cmd := exec.CommandContext(ctx, "gh", "release", "view", "--repo", "github.com/cv-superding/OpenLiveGo", "--json", "tagName", "--jq", ".tagName")
	cmd.Env = append(os.Environ(), "GH_PROMPT_DISABLED=1", "GH_NO_UPDATE_NOTIFIER=1", "GH_NO_EXTENSION_UPDATE_NOTIFIER=1")
	cmd.WaitDelay = time.Second
	raw, err := cmd.Output()
	if err != nil {
		return "", errors.New("GitHub CLI 查询失败")
	}
	return strings.TrimSpace(string(raw)), nil
}

func (s *Server) updateCheck(w http.ResponseWriter, r *http.Request) {
	if s.releaseTag == nil {
		reject(w, 403, "未允许联网检查版本")
		return
	}
	var request struct{ Confirm bool }
	if !decodeJSON(w, r, &request) {
		return
	}
	if !request.Confirm {
		reject(w, 400, "请确认查询 GitHub 发布信息")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 12*time.Second)
	defer cancel()
	tag, err := s.releaseTag(ctx)
	latest := components(tag)
	if err != nil || latest == nil {
		reject(w, 502, "没有取得有效发布版本。请检查 gh 登录、私有仓库访问权限和网络。")
		return
	}
	respond(w, 200, object{"ok": true, "baseTag": baseTag, "latest": tag, "newer": slices.Compare(latest, components(baseTag)) > 0})
}

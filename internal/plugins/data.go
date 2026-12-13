package plugins

import (
	"encoding/json"
	"errors"
	"math"
	"regexp"
	"strconv"
	"strings"
)

var color = regexp.MustCompile(`^#[0-9a-fA-F]{6}$`)

func validateData(kind string, data object) error {
	if data["schema"] != json.Number("1") {
		return errors.New("数据插件需要 schema=1")
	}
	data["schema"] = 1
	if kind == "startup" {
		mode, _ := data["hostMode"].(string)
		obs, ok1 := data["openObs"].(bool)
		preview, ok2 := data["openPreview"].(bool)
		if len(data) != 4 || !ok1 || !ok2 || !(mode == "preview" || mode == "live" || mode == "none" && (obs || preview)) {
			return errors.New("启动预设无效")
		}
		return nil
	}
	tokens, _ := data["tokens"].(object)
	if len(data) != 2 || len(tokens) != 24 {
		return errors.New("需要 24 个主题色")
	}
	const names = `bg sidebar surface sunk sunk-2 line line-soft line-strong text text-2 text-3
		accent accent-hover accent-soft accent-line ok ok-soft ok-line warn warn-soft warn-line bad bad-soft bad-line`
	for _, k := range strings.Fields(names) {
		v, _ := tokens[k].(string)
		if !color.MatchString(v) {
			return errors.New("主题色无效：" + k)
		}
		tokens[k] = strings.ToLower(v)
	}
	for _, fg := range []string{"text", "text-2", "text-3"} {
		for _, bg := range []string{"bg", "sidebar", "surface", "sunk", "sunk-2"} {
			a, b := luminance(tokens[fg].(string)), luminance(tokens[bg].(string))
			if (max(a, b)+0.05)/(min(a, b)+0.05) < 4.5 {
				return errors.New("主题文字对比度不足")
			}
		}
	}
	return nil
}

func luminance(hex string) float64 {
	channel := func(i int) float64 {
		v, _ := strconv.ParseUint(hex[i:i+2], 16, 8)
		x := float64(v) / 255
		if x <= 0.04045 {
			return x / 12.92
		}
		return math.Pow((x+0.055)/1.055, 2.4)
	}
	return 0.2126*channel(1) + 0.7152*channel(3) + 0.0722*channel(5)
}

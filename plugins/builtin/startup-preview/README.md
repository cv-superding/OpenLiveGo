# 离线预览

启动离线预览主播并打开预览页，不打开OBS。

- ID：`startup-preview`；版本 `1.0.0`；`type=startup`；`apiVersion=1`。
- 纯 JSON 数据预设，无 Python 入口、依赖、权限声明、命令、游戏启动或 URL 动作。
- 只在支持数据插件的新版启动器中由用户选择并执行；安装、校验、更新或构建不会执行预设。
- 正式主播模式仍需通过正常配置和环境检查；打开 OBS/预览仍经过启动器标准流程，不跳过已有检查，不代替推流确认。

```json
{
  "schema": 1,
  "openObs": false,
  "openPreview": true,
  "hostMode": "preview"
}
```

`hostMode=preview` 为离线预览，`hostMode=live` 为正式主播模式；`openObs/openPreview` 决定是否打开 OBS 和画面预览。数据格式见市场根目录 `DATA_PLUGIN_SCHEMA.md`。许可见本目录 `LICENSE`（MIT）。

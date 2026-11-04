# DaFeiYu-Live 插件

插件市场在桌面启动器侧边栏的「插件市场」。内置插件在 `plugins/builtin/`，
用户安装后的副本在 `plugins/installed/`（不进 git），启用状态在 `plugins/state.json`。

## 插件清单

`plugin.json`：

```json
{
  "id": "my-plugin",
  "name": "我的插件",
  "version": "1.0.0",
  "author": "你的名字",
  "description": "一句话说明",
  "type": "python",
  "entry": "plugin.py",
  "tags": ["互动"],
  "homepage": "https://example.com",
  "repository": "https://github.com/you/your-plugin",
  "license": "MIT",
  "readmeFile": "README.md"
}
```

`repository` / `homepage` 会显示在插件详情里并可直接跳转浏览器；`readmeFile` 默认 `README.md`。

`type`：

- `python`：`entry` 指向 Python 文件，由主播程序加载钩子。
- `persona`：`file` 指向 Markdown，启用后追加到角色卡提示词。
- `game`：`entry` 指向 Python 文件，入口暴露 `create_game(ctx)`，由核心按 `games.json` 的 `kind` 加载游戏适配器；`game` 段声明 `kind`、名称、默认地址和能力。

## Python 钩子

钩子可以同步或 async，`ctx` 始终是最后一个参数：

```python
def on_tick(now, ctx): ...
def on_danmaku(item, ctx): ...
def on_stream_start(source, ctx): ...
def on_stream_end(source, ctx): ...
def on_game_event(kind, data, ctx): ...
def on_speech(text, ctx): ...
```

常用 `ctx` 能力：

- `ctx.offer(text, kind='plugin', priority=55, key=None, ttl=None, reply_uid='', reply_names=(), reply_text='')`
  给调度器排一条台词话题，让主播模型用当前人设说出来。
- `ctx.log(text)` 写日志（不会打印观众隐私之外的原始配置）。
- `ctx.status` / `ctx.memory` 读取当前状态和记忆。

插件抛异常或异步钩子超过 3 秒只会跳过该插件，不影响直播主流程。

## 游戏插件

游戏插件使用 `type: "game"`，并在 `plugin.json` 额外写：

```json
{
  "type": "game",
  "entry": "plugin.py",
  "game": {
    "kind": "my-game",
    "name": "我的游戏",
    "defaultBaseUrl": "http://127.0.0.1:9000",
    "capabilities": ["mod"]
  }
}
```

`plugin.py` 暴露 `create_game(ctx)`，返回 `host.game_api.GameAdapter` 子类。核心会调用 `create_topics()` 和 `create_reader(topics)`；有 `mod` 能力时，控制台的 Mod 工具会转发到适配器。

官方游戏插件源码见 [DaFeiYu-Live-Plugin-market](https://github.com/cv-superding/DaFeiYu-Live-Plugin-market)。

## 远程插件源

「插件市场」可以加载一个 JSON 清单（必须是 https，或本机 http）：

```json
{
  "plugins": [
    {
      "id": "my-remote-plugin",
      "name": "远程插件",
      "version": "1.0.0",
      "author": "作者",
      "description": "说明",
      "type": "python",
      "download": "https://example.com/my-plugin.zip",
      "sha256": "可选：zip 的 sha256",
      "tags": ["互动"]
    }
  ]
}
```

zip 根目录（或唯一一级子目录）里要有 `plugin.json`。安装时会校验清单、拒绝路径穿越；
`sha256` 填了就会校验。插件以本机权限运行，没有沙箱，只安装你信任的来源。
安装/启停/卸载后重启主播程序生效。

## 安全

- 插件代码和主播程序同权限运行，能读本机文件；不要安装来源不明的插件。
- 插件不会自动拿到 `.env`；但代码本身可以主动读取，因此信任是前提。
- 安装副本、启用状态和远程源缓存在 `plugins/installed/`、`plugins/state.json`、
  `plugins/remote_catalog.json`，均已加入 `.gitignore`。

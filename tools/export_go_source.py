"""Export the reviewed Go distribution from Git HEAD. Requires Git and Pillow with WebP."""

import argparse
import hashlib
import io
import json
import subprocess
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from PIL import Image, ImageDraw


# Keep the selection explicit. Adding a file to the repository never publishes it.
GO_FILES = {
    'cmd/openlive': 'console_other console_windows main main_test',
    'cmd/pet': 'main_other main_windows motion pet_test render win32_windows win32_windows_test',
    'internal/brain': 'brain brain_test safety',
    'internal/config': 'config config_test desktop_layout desktop_layout_test settings settings_test',
    'internal/desktop': 'assets assets_test avatar avatar_test dynamic_game_test extensions extensions_test games games_test '
                        'launcher launcher_test layout layout_test persona persona_test preferences preferences_test '
                        'plugin_market plugin_market_test relay relay_test webview_windows window_other window_windows',
    'internal/game': 'context context_test game game_test',
    'internal/live': 'context_test dynamic_plugins dynamic_plugins_test game game_diagnostics '
                     'game_diagnostics_test game_test http live_test media_test '
                     'memory memory_test narrate narrate_test plugin_control plugin_games plugin_games_test '
                     'plugins plugins_test queue queue_test runtime_status_test server settings settings_test '
                     'socket source_test update worker',
    'internal/media': 'agnes download files generate generate_test media media_test poll_test',
    'internal/memory': 'disk disk_test store store_test',
    'internal/music': 'library library_test match overlay overlay_test player player_test requests',
    'internal/obs': 'collection collection_test',
    'internal/platform': 'bridge bridge_test',
    'internal/plugins': 'archive_test capabilities capabilities_test catalog catalog_test control control_test '
                        'data dynamic_test game_registry_test health health_test hooks hooks_test '
                        'lock_unix lock_windows manager manager_test market market_persistence_test '
                        'market_runtime_test market_test metadata package state validation_test wasm_validation_test',
    'internal/pluginruntime': 'abi runtime_test',
    'internal/relay': 'child_other child_windows package relay relay_test',
    'internal/speech': 'edge edge_online_test edge_test elevenlabs mp3 speech speech_test visemes visemes_test',
    'sdk/plugin': 'abi_native abi_wasm plugin',
    'internal/startup': 'error_other error_windows icon_windows_test root root_test',
    'internal/winvoice': 'sapi_windows sapi_windows_test stub winvoice winvoice_test',
}
OVERLAY = 'dafeiyu-vtuber/overlay/'
AVATAR = OVERLAY + 'avatar/'
SAMPLE = 'packs/bubble/'
LICENSED_PLUGINS = (
    'break-reminder', 'chat-milestones', 'stream-welcome',
    'startup-live-preview', 'startup-preview', 'startup-radio',
    'theme-dark', 'theme-default', 'theme-forest', 'theme-high-contrast',
)
# Only use catalog identity and compatibility fields from these manifests.
GO_DESCRIPTIONS = {
    'hourly-chime': '彩排期间，每个整点报时并提醒观众休息。',
    'keyword-checkin': '识别打卡、签到、报到和来了，按昵称回应并限制重复播报。',
    'game-ats': '通过本机 HTTP JSON 读取 ATS 车速、暂停和燃油提醒，支持离线示例。',
    'game-ets2': '通过本机 HTTP JSON 读取 ETS2 车速、暂停和燃油提醒，支持离线示例。',
    'game-minecraft': '通过本机 HTTP JSON 读取在线人数和人数上限，支持离线示例。需要独立的 HTTP 数据源。',
    'persona-deepsea': '深夜电台：用轻声短句陪听众聊天，给直播留出安静的间隙。',
    'persona-tsundere': '傲娇加强：收到夸奖时用俏皮的反问回应，然后认真道谢。',
}


def source_paths():
    paths = set('''
        LICENSE go.mod go.sum tools/windows/Build-Go.bat legacy/desktop-pet/Pet-Go.bat
        tools/winicon/main.go tools/winicon/go.mod tools/winicon/go.sum
        launcher_ui/index.html launcher_ui/app.css launcher_ui/desktop.css launcher_ui/app.js launcher_ui/embed.go
        internal/desktop/bridge.js internal/desktop/launcher.test.mjs internal/live/uitest/subtitle.test.mjs
        internal/live/ui/index.html internal/live/ui/console.css internal/live/ui/console.js
        internal/live/ui/studio.css internal/live/ui/studio.js
        internal/speech/edge_bridge.py
        dafeiyu-vtuber/LICENSE dafeiyu-vtuber/third_party/Open-LLM-VTuber/LICENSE
        dafeiyu-vtuber/third_party/sts2-coach/LICENSE plugins/go/livego/plugin.json plugins/go/livego/README.md
        licenses/wazero-LICENSE docs/GO.md docs/GO_PLUGINS.md plugins/README.md
        internal/pluginruntime/testdata/guest/main.go internal/live/testdata/plugin/main.go
    '''.split())
    for directory, names in GO_FILES.items():
        paths.update(f'{directory}/{name}.go' for name in names.split())
    for page in ('avatar-placeholder', 'avatar', 'danmaku', 'music', 'preview', 'stage', 'status', 'subtitle'):
        stem = 'player' if page == 'avatar-placeholder' else page
        paths.update(OVERLAY + page + '/' + name for name in ('index.html', stem + '.css', stem + '.js'))
    paths.update(OVERLAY + name for name in (
        'shared/base.css', 'shared/layout.js', 'shared/socket.js',
        'avatar/renderer-layers.js', 'avatar/renderer-rig.js', 'avatar/renderer-video.js',
    ))
    for plugin in (*LICENSED_PLUGINS, *GO_DESCRIPTIONS):
        base = f'plugins/builtin/{plugin}/'
        paths.add(base + 'plugin.json')
        paths.add(base + 'LICENSE')
        kind = plugin.split('-')[0]
        if plugin in LICENSED_PLUGINS and kind in ('theme', 'startup'):
            paths.add(base + kind + '.json')
    return paths


def read_sources(repo: Path):
    def git(*args, data=None):
        return subprocess.check_output(['git', '--no-replace-objects', *args], cwd=repo, input=data)

    revision = git('rev-parse', '--verify', 'HEAD^{commit}').strip().decode('ascii')
    allowed = source_paths()
    blobs = {}
    for entry in git('ls-tree', '-r', '-z', revision).split(b'\0'):
        if not entry:
            continue
        header, raw_path = entry.split(b'\t', 1)
        path = raw_path.decode('utf-8', 'surrogateescape')
        if path in allowed:
            mode, kind, oid = header.split()
            if kind != b'blob' or mode not in (b'100644', b'100755'):
                raise ValueError(f'Expected a regular file: {path}')
            blobs[path] = oid

    response = io.BytesIO(git('cat-file', '--batch', data=b''.join(oid + b'\n' for oid in blobs.values())))
    files = {}
    for path, oid in blobs.items():
        found, kind, size = response.readline().split()
        content = response.read(int(size))
        if found != oid or kind != b'blob' or response.read(1) != b'\n':
            raise ValueError(f'Unexpected Git object for {path}')
        files[path] = content
    return revision, files


def json_bytes(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + '\n').encode()


def add_plugins(files, icon):
    for plugin in (*LICENSED_PLUGINS, *GO_DESCRIPTIONS):
        base = f'plugins/builtin/{plugin}/'
        manifest = json.loads(files[base + 'plugin.json'])
        if manifest['id'] != plugin:
            raise ValueError(f'Unexpected plugin ID: {plugin}')
        kind = manifest['type']
        if plugin in GO_DESCRIPTIONS:
            manifest = {k: manifest[k] for k in ('id', 'name', 'version', 'apiVersion', 'author', 'type')}
            manifest['description'] = GO_DESCRIPTIONS[plugin]
            manifest['license'] = 'MIT'
            if kind == 'python':
                manifest['permissions'] = ['speak']
            elif kind == 'persona':
                manifest['file'] = 'persona.md'
                files[base + 'persona.md'] = (manifest['description'] + '\n').encode()
            elif kind == 'game':
                game = plugin.removeprefix('game-')
                port = 25565 if game == 'minecraft' else 25555
                manifest['game'] = {'kind': game, 'name': manifest['name'], 'capabilities': [],
                                    'defaultBaseUrl': f'http://127.0.0.1:{port}'}
                if game == 'minecraft':
                    files[base + 'fixtures/status.json'] = json_bytes({'demo': True, 'players': {'online': 3, 'max': 20}})
                else:
                    files[base + 'fixtures/telemetry.json'] = json_bytes({
                        'demo': True, 'game': {'connected': True, 'gameName': game.upper()}, 'truck': {'speed': 64},
                    })
        if kind in ('python', 'game'):
            manifest['entry'] = 'plugin.py'
            files[base + 'plugin.py'] = b'# Metadata stub only. OpenLive implements this plugin in Go.\n'
        if kind == 'startup':
            preset = json.loads(files[base + 'startup.json'])
            action = '打开形象预览' if preset['openPreview'] else '仅运行服务'
            manifest['description'] = f'命令行添加 -preset 后{action}。OBS 需手动启动，联网模式需单独指定。'
        manifest.update(icon='icon.png', readmeFile='README.md')
        files[base + 'plugin.json'] = json_bytes(manifest)
        files[base + 'icon.png'] = icon
        files[base + 'README.md'] = (f"# {manifest['name']}\n\n{manifest['description']}\n\n"
                                     '在插件市场安装后单独启用。Go 版不执行插件包内的 Python 脚本。\n').encode()


def encode(image, fmt='PNG', **options):
    buffer = io.BytesIO()
    image.save(buffer, format=fmt, **options)
    return buffer.getvalue()


def windows_icon(image):
    sizes = [(n, n) for n in (16, 24, 32, 48, 64, 96, 128, 256)]
    ico = encode(image, 'ICO', sizes=sizes)
    count = int.from_bytes(ico[4:6], 'little')
    end = 6 + 16 * count
    # Match winres's largest-first order for 32-bit images. Offsets still point
    # to the same image data after reordering the directory entries.
    entries = [ico[pos:pos + 16] for pos in range(6, end, 16)]
    entries.sort(key=lambda entry: entry[0] or 256, reverse=True)
    return ico[:6] + b''.join(entries) + ico[end:]


def draw_fish():
    # Draw at double resolution. The rig swaps full-canvas transparent layers.
    planes = {name: Image.new('RGBA', (1024, 1024)) for name in (
        'base', 'eyes-open', 'eyes-closed', 'mouth-closed', 'mouth-half', 'mouth-open',
    )}
    ink, turquoise, light, coral = '#103d59', '#21b9bf', '#91eee0', '#ff9173'
    base = ImageDraw.Draw(planes['base'])
    for box in [(125, 154, 211, 240), (229, 82, 273, 126)]:
        base.ellipse(box, '#ddffff', '#269fae', 10)
        base.arc(tuple(n + d for n, d in zip(box, (14, 14, -14, -14))), 194, 263, 'white', 7)
    # Tail, dorsal fin, body, rim and cream belly.
    for box in [(726, 320, 972, 567), (735, 510, 968, 746), (386, 155, 620, 405)]:
        base.ellipse(box, ink)
    for box in [(746, 340, 952, 547), (755, 530, 948, 726), (404, 175, 600, 385)]:
        base.ellipse(box, turquoise)
    base.ellipse((78, 202, 869, 894), ink)
    base.ellipse((99, 223, 848, 873), turquoise)
    base.ellipse((102, 224, 825, 813), light)
    base.ellipse((118, 351, 776, 867), '#fff7e2')
    base.arc((139, 270, 677, 767), 216, 261, '#efffff', 23)
    for x in (216, 633):
        base.ellipse((x - 52, 585, x + 52, 635), '#ffb29d')
    base.ellipse((681, 646, 851, 790), turquoise, ink, 17)
    base.arc((710, 666, 825, 770), 202, 274, light, 14)
    for x in (296, 547):
        eyes = ImageDraw.Draw(planes['eyes-open'])
        eyes.ellipse((x - 43, 460, x + 43, 574), ink)
        eyes.ellipse((x - 22, 477, x + 7, 506), 'white')
        eyes.ellipse((x + 5, 533, x + 22, 550), light)
        ImageDraw.Draw(planes['eyes-closed']).arc((x - 43, 508, x + 43, 574), 188, 352, ink, 16)
    ImageDraw.Draw(planes['mouth-closed']).arc((368, 553, 475, 637), 14, 166, ink, 15)
    for state, height in [('half', 59), ('open', 102)]:
        mouth = ImageDraw.Draw(planes['mouth-' + state])
        mouth.ellipse((371, 577, 472, 577 + height), ink)
        mouth.ellipse((397, 566 + height // 2, 448, 565 + height), coral)
    return {name: plane.resize((512, 512), Image.Resampling.LANCZOS) for name, plane in planes.items()}


def add_art(files):
    planes = draw_fish()
    for name, plane in planes.items():
        files[AVATAR + SAMPLE + name + '.png'] = encode(plane)
    fish = planes['base'].copy()
    fish.alpha_composite(planes['eyes-open'])
    fish.alpha_composite(planes['mouth-closed'])
    files['assets/chibi/chibi_base.png'] = encode(fish)
    files['launcher_ui/studio-portrait.webp'] = encode(fish, 'WEBP', lossless=True)
    files['app-icon.png'] = encode(fish)
    files['app-icon.ico'] = windows_icon(fish)
    files['launcher_ui/mark.png'] = encode(fish.resize((128, 128), Image.Resampling.LANCZOS))
    files[OVERLAY + 'shared/whale.svg'] = b'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <path fill="#21b9bf" stroke="#103d59" stroke-width="3" d="M43 32Q67 4 59 32Q67 60 43 32Z"/>
  <ellipse cx="28" cy="32" rx="23" ry="20" fill="#91eee0" stroke="#103d59" stroke-width="3"/>
  <circle cx="18" cy="29" r="3" fill="#103d59"/><circle cx="34" cy="29" r="3" fill="#103d59"/>
  <path d="M22 36Q26 42 30 36" fill="none" stroke="#103d59" stroke-width="3" stroke-linecap="round"/>
</svg>
'''
    files[AVATAR + SAMPLE + 'pack.json'] = json_bytes({
        'name': '泡泡鱼 · OpenLiveGo', 'commercialUse': True, 'credit': 'OpenLive contributors (MIT)',
        'canvas': {'width': 512, 'height': 512, 'charHeight': 406, 'anchorX': 256, 'anchorY': 447},
        'layers': {'base': 'base.png', 'eyes': {'open': 'eyes-open.png', 'closed': 'eyes-closed.png'},
                   'mouth': {state: f'mouth-{state}.png' for state in ('closed', 'half', 'open')}},
        'emotions': {}, 'actions': {},
    })
    files[AVATAR + 'avatar.json'] = json_bytes({
        'renderer': 'layers', 'pack': SAMPLE + 'pack.json',
        'display': {'charHeight': 308, 'anchorX': 1698, 'anchorY': 1012, 'flip': False, 'credit': False},
    })
    script = files[AVATAR + 'avatar.js']
    for old, new in [(b"renderer: 'video'", b"renderer: 'layers'"),
                     (b'packs/dsh-whale/pack.json', (SAMPLE + 'pack.json').encode())]:
        if script.count(old) != 1:
            raise ValueError('Review the avatar.js defaults before exporting')
        script = script.replace(old, new)
    files[AVATAR + 'avatar.js'] = script


README = r'''# OpenLiveGo · 大肥鱼直播助手

<img src="assets/chibi/chibi_base.png" width="144" align="right" alt="泡泡鱼桌宠">

用独立的 Windows 启动器彩排中文 AI 虚拟主播，接入本机弹幕和游戏数据，或为 OBS 导出场景。
离线彩排无需模型密钥或直播间号。发送一条测试弹幕，就能看到「泡泡鱼」眨眼、随语音变换口型，并在画面上显示回复字幕。

[项目主页](https://github.com/cv-superding/OpenLiveGo) · [LiveGo 本机中转](plugins/go/livego/README.md) · [MIT 许可证](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md)

本包只提供 Go 版，构建和离线彩排无需 Python。
可选的 `-tts edge` 需要联网、Python 3.10+ 和 `edge-tts`，会将台词发送给微软在线语音服务。可用 `EDGE_TTS_PYTHON` 指定解释器的绝对路径，详见 [Go 使用说明](docs/GO.md)。

## 在 Windows 上启动

1. 解压完整目录，安装 Go 1.25 或更高版本。首次构建需要能获取 Go 依赖或已有模块缓存。启动器需要 Microsoft Edge WebView2 运行时。
2. 双击 `tools\windows\Build-Go.bat`，默认只在项目根目录生成 `OpenLiveGo.exe`，再双击它启动直播程序。点击「本地预览」启动离线主播，打开形象预览后可在控制台发送测试弹幕。关闭窗口会停止它启动的服务。

请保留 EXE 外的形象、配置和插件目录。历史桌宠仅供开发兼容，不是直播所需组件。确需使用时，运行 `tools\windows\Build-Go.bat --with-pet`，再用 `legacy\desktop-pet\Pet-Go.bat` 启动；桌宠 EXE 位于 `build\legacy\desktop-pet\OpenLiveGo-pet.exe`。本 Go 源码包不包含 Python 桌宠入口。

使用 PowerShell 可以单独测试网页控制室和本地音频。按 Ctrl+C 停止服务。

```powershell
.\OpenLiveGo.exe -offline -tts tone -open -port 8766
```

## 直播和插件

- 「OBS 预设」可导出场景 JSON。备份现有场景后，在 OBS 中手动导入并检查声音、游戏窗口和画布。真实推流由你在 OBS 中启动。
- Windows x64 桌面版可在插件市场安装并启用 [LiveGo 本机中转](plugins/go/livego/README.md)，再进入「OBS 预设」单独下载和启动中转。
- 其余 17 个内置插件也可在网页控制室管理，独立插件市场仓库采用 MIT 许可证。八个 `plugin.py` 只保留目录兼容所需的注释。互动和游戏逻辑由 Go 实现。游戏可用 `demo` 或带端口的本机 HTTP JSON 地址。
- 输入房间号不会直接登录平台。可用 `-stdin` 输入 JSON 行，或通过 `-platform` 和 `-bridge` 连接本机的标准化事件源。用 `-help` 查看参数。
- 桌面预览无需模型密钥。在线模型彩排可在「游戏」页单独确认「启动 AI 联动模式」，或在命令行显式使用 `-dry-run`，可能产生模型/语音费用；不会自动开始场次、连接平台或推流。游戏页步骤见 [Go 使用说明](docs/GO.md)。请勿提交 `.env`、`launcher_settings.json`、本机数据和个人素材。

## 自检

```powershell
go test -count=1 ./...
go vet ./...
# 可选，使用 Node.js 24
node --test internal/desktop/launcher.test.mjs internal/live/uitest/subtitle.test.mjs
```

自有代码、文档和新绘示例素材采用 [MIT 许可证](LICENSE)。请保留[第三方版权声明](THIRD_PARTY_NOTICES.md)。
'''

NOTICES = '''# OpenLiveGo 源码包的授权范围

本包的自有代码、文档、泡泡鱼图层、桌宠、图标和启动器示例图按根目录 [MIT 许可证](LICENSE) 提供。分发时请保留适用的版权和许可原文。

- 大肥鱼主播及叠层代码沿用 [FAYER-0610 的 MIT 许可](dafeiyu-vtuber/LICENSE)。其许可原文提及的两套非商用形象和 Python 依赖均未收录。
- 可选的 Edge 在线语音仅内嵌[桥接脚本](internal/speech/edge_bridge.py)，不随包分发 Python 解释器或 `edge-tts`。
- 保留上游语音适配来源的 MIT 声明，包括 [Open-LLM-VTuber](dafeiyu-vtuber/third_party/Open-LLM-VTuber/LICENSE) 和 [sts2-coach](dafeiyu-vtuber/third_party/sts2-coach/LICENSE)。
- 17 个内置插件清单均声明 MIT 并附独立 `LICENSE`。互动包和数据包保留 DaFeiYu-Live contributors 的版权声明；游戏适配器、报时、打卡和两个人设包由 cv-superding and OpenLiveGo contributors 声明。说明、人设示例和游戏数据为本包新编；未收录原 Python 插件、抖音采集组件或第三方游戏服务。
- [LiveGo 0.0.20](https://github.com/gwuhaolin/livego/releases/tag/0.0.20) © 2017 吴浩麟，采用独立 MIT 许可。包内只提供 OpenLive 适配器。上游程序和许可随可选下载的官方压缩包提供。
- 内嵌 WASI 运行时 wazero：Copyright 2020-2023 wazero authors，采用 Apache-2.0 许可；完整许可文本随包附于 [licenses/wazero-LICENSE](licenses/wazero-LICENSE)。
- Go 依赖见 [主模块](go.mod) 和 [图标工具](tools/winicon/go.mod)。本包不附带这些依赖的源码、Windows、WebView2、OBS 或编译产物。重分发二进制时请核对实际链接或附带组件的许可及声明要求。
'''

IGNORE = b'''/build/
*.exe
*.syso
*.zip
*.log
.env*
/launcher_settings.json*
/dafeiyu-vtuber/runtime/
/dafeiyu-vtuber/memory/
/dafeiyu-vtuber/music/
/dafeiyu-vtuber/overlay/media/
'''


def export(root: Path, output: Path):
    revision, files = read_sources(root)
    missing = source_paths() - files.keys()
    if missing:
        raise ValueError('Missing required sources: ' + ', '.join(sorted(missing)))
    files['README.md'] = README.encode()
    files['THIRD_PARTY_NOTICES.md'] = NOTICES.encode()
    files['.gitignore'] = IGNORE
    files['dafeiyu-vtuber/config.yaml'] = '''server:
  host: 127.0.0.1
  port: 8765
persona:
  name: 大肥鱼
  card: memory/角色卡.md
overlay:
  canvas: {width: 1920, height: 1080}
'''.encode()
    add_art(files)
    add_plugins(files, files['launcher_ui/mark.png'])

    # ZipInfo defaults to the DOS epoch. Fix the host type and mode as well.
    buffer = io.BytesIO()
    with ZipFile(buffer, 'w') as archive:
        for path, data in sorted(files.items()):
            if path.endswith('.bat'):
                data = data.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
            entry = ZipInfo('OpenLiveGo/' + path)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('xb') as dest:
        dest.write(buffer.getbuffer())
    return revision, hashlib.sha256(buffer.getbuffer()).hexdigest()


if __name__ == '__main__':
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', nargs='?', type=Path, default=root / 'build/OpenLiveGo-source.zip')
    args = parser.parse_args()
    try:
        revision, digest = export(root, args.output)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    print(f'{args.output}  (source commit {revision})\nSHA256 {digest}')

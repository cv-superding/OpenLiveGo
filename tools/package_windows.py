"""Build the reviewed Git HEAD snapshot into one offline Windows user ZIP. No downloads."""

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import export_go_source as exporter

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_NAME = 'OpenLiveGo-windows-amd64.zip'
BRAND_ASSETS = ('app-icon.ico', 'app-icon.png', 'launcher_ui/mark.png',
                'launcher_ui/studio-portrait.webp')
STUB_IDS = ('break-reminder', 'chat-milestones', 'stream-welcome', 'hourly-chime',
            'keyword-checkin', 'game-ats', 'game-ets2', 'game-minecraft')
STUB = b'# Metadata stub only. OpenLive implements this plugin in Go.\n'
# This is deliberately project/version specific, not a general dependency scanner.
LICENSES = {
    'github.com/coder/websocket@v1.8.15': {'LICENSE.txt': 'coder-websocket-LICENSE.txt'},
    'github.com/go-ole/go-ole@v1.3.0': {'LICENSE': 'go-ole-LICENSE'},
    'github.com/tetratelabs/wazero@v1.12.0': {'LICENSE': 'wazero-LICENSE', 'NOTICE': 'wazero-NOTICE'},
    'github.com/wailsapp/go-webview2@v1.0.22': {
        'LICENSE': 'go-webview2-LICENSE', 'webviewloader/LICENSE': 'go-webview2-webviewloader-LICENSE'},
    'golang.org/x/sys@v0.44.0': {'LICENSE': 'x-sys-LICENSE'},
    'golang.org/x/text@v0.22.0': {'LICENSE': 'x-text-LICENSE'},
    'gopkg.in/yaml.v3@v3.0.1': {'LICENSE': 'yaml.v3-LICENSE', 'NOTICE': 'yaml.v3-NOTICE'},
}
LOCKS = {
    'go.mod': 'c1f7eb8d8e4732a6750ea39cd1f4b89989d8308d0c9838d49a400294aa7e0da7',
    'go.sum': '3ed64a8b18ba812f94c39f07cf43399e123be3a333f2d0bc5ae870d3dc696b23',
    'tools/winicon/go.mod': '56e91fd9d64e28f2c01ef43b2577f822eb4803b84001086d62904dff90922bc2',
    'tools/winicon/go.sum': '11d0c9be901c18bf2b8a70e77312e8f4880a2f9a6baa7f0fb632f67712e3c4c8',
}
GUIDE = '''OpenLiveGo — Windows amd64

请完整解压 OpenLiveGo 文件夹，再双击根目录的 OpenLiveGo.exe。
不要只复制 EXE；保留 config.yaml、overlay、plugins、图标和许可文件的目录结构。
这是独立 WebView2 桌面窗口，需要本机已安装 Microsoft Edge WebView2 Runtime。
本包不附带或自动安装该运行时；若缺少，请通过微软官方渠道另行安装。
默认使用本地离线预览，不连接平台、不启动 OBS/游戏/主播、不请求付费服务。
基础运行不需要 Go 或 Python。预览和 OBS 浏览器源由本机服务提供。
Edge 联网语音是可选功能，需要另装 Python 3.10+ 和 edge-tts，并主动选择启用。
8 个 plugin.py 仅为目录校验所需的单行元数据桩，Go 主程序不执行它们。
游戏插件的 3 个 JSON fixtures 是“游戏样例”运行数据，不是开发测试。
本包不包含桌宠程序、Python 宿主、LiveGo/OBS 程序或用户配置。
个人设置、密钥、生成媒体及运行数据仅在使用后于本机产生，请勿随意转发。
窗口品牌与 EXE 图标保留来源提交原图；overlay 形象仍为独立净化示例，素材授权不能混同。
SOURCE.json 记录 Git 提交、恢复品牌前的净化基线归档摘要、原品牌素材摘要、构建目标及发行文件摘要。
授权范围及第三方许可见 THIRD_PARTY_NOTICES.md 与 licenses/，并非整包统一 MIT。
'''


def validate_paths(names):
    seen = set()
    for name in names:
        path = PurePosixPath(name)
        if (not path.parts or path.is_absolute() or path.as_posix() != name or
                any(p in ('.', '..') or p.endswith(('.', ' ')) or
                    re.search(r'[\x00-\x1f<>:"\\|?*]', p) or
                    re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])', p.split('.')[0])
                    for p in path.parts)):
            raise ValueError(f'Unsafe archive path: {name!r}')
        folded = name.casefold()
        if folded in seen:
            raise ValueError(f'Duplicate archive path: {name}')
        seen.add(folded)
    for name in seen:
        if any(str(p) in seen for p in PurePosixPath(name).parents if str(p) != '.'):
            raise ValueError(f'File/directory archive collision: {name}')


def read_export(archive):
    with ZipFile(archive) as source:
        entries = source.infolist()
        if any(not i.filename.startswith('OpenLiveGo/') or i.is_dir() or
               (i.external_attr >> 16) & 0o170000 not in (0, 0o100000) for i in entries):
            raise ValueError('Unexpected source archive root or non-regular file')
        names = [i.filename.removeprefix('OpenLiveGo/') for i in entries]
        validate_paths(names)
        return {name: source.read(entry) for name, entry in zip(names, entries)}


def read_branding(root, revision):
    # Restore only these blobs from the exporter's pinned commit, never the worktree or a later HEAD.
    if not re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?', revision):
        raise ValueError('Branding requires a full Git commit ID')
    def git(*args):
        return subprocess.check_output(['git', '--no-replace-objects', *args], cwd=root)
    tree = git('ls-tree', '-r', '-z', revision, '--', *BRAND_ASSETS)
    entries = {name.decode('utf-8'): header.split()[:2]
               for header, name in (entry.split(b'\t', 1) for entry in tree.split(b'\0') if entry)}
    if set(entries) != set(BRAND_ASSETS) or any(value != [b'100644', b'blob'] for value in entries.values()):
        raise ValueError('Missing or non-regular Git branding assets')
    return {name: git('cat-file', 'blob', revision + ':' + name) for name in BRAND_ASSETS}


def materialize(root, files):
    validate_paths(files)
    root.mkdir()  # Never merge into an existing directory, including symlinks/junctions.
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as destination:
            destination.write(content)


def select_runtime(sources):
    stubs = {f'plugins/builtin/{p}/plugin.py' for p in STUB_IDS}
    if {p for p in sources if p.lower().endswith('.py')} != stubs | {'internal/speech/edge_bridge.py'}:
        raise ValueError('Unreviewed Python files in source export')
    paths = {'app-icon.ico', 'app-icon.png', 'launcher_ui/mark.png', 'LICENSE',
             'dafeiyu-vtuber/LICENSE', 'dafeiyu-vtuber/config.yaml', 'licenses/wazero-LICENSE',
             'plugins/go/livego/plugin.json', 'plugins/go/livego/README.md',
             'dafeiyu-vtuber/third_party/Open-LLM-VTuber/LICENSE',
             'dafeiyu-vtuber/third_party/sts2-coach/LICENSE'}
    paths.update(p for p in exporter.source_paths() if p.startswith(exporter.OVERLAY))
    paths.update(exporter.OVERLAY + p for p in ('shared/whale.svg', 'avatar/avatar.json'))
    paths.add(exporter.AVATAR + exporter.SAMPLE + 'pack.json')
    paths.update(exporter.AVATAR + exporter.SAMPLE + p + '.png'
                 for p in ('base', 'eyes-open', 'eyes-closed', 'mouth-closed', 'mouth-half', 'mouth-open'))
    for plugin in sorted(set(exporter.LICENSED_PLUGINS) | exporter.GO_DESCRIPTIONS.keys()):
        base = f'plugins/builtin/{plugin}/'
        paths.update(base + p for p in ('plugin.json', 'LICENSE', 'icon.png', 'README.md'))
        if plugin in STUB_IDS:
            paths.add(base + 'plugin.py')
        elif plugin.startswith('theme-'):
            paths.add(base + 'theme.json')
        elif plugin.startswith('persona-'):
            paths.add(base + 'persona.md')
        else:
            paths.add(base + 'startup.json')
    paths.update(f'plugins/builtin/game-{p}/fixtures/{f}.json'
                 for p, f in (('ats', 'telemetry'), ('ets2', 'telemetry'), ('minecraft', 'status')))
    if missing := paths - sources.keys():
        raise ValueError(f'Missing runtime resources: {sorted(missing)}')
    files = {p: sources[p] for p in sorted(paths)}
    validate_paths(files)
    if any(files[p] != STUB for p in stubs):
        raise ValueError('Python metadata stub is not the exact reviewed one-line comment')
    for path in (p for p in files if p.endswith('/plugin.json')):
        manifest = json.loads(files[path])
        base = str(PurePosixPath(path).parent) + '/'
        if (base + 'plugin.py' in stubs) != (manifest.get('entry') == 'plugin.py'):
            raise ValueError(f'Invalid metadata stub entry: {path}')
        for field in ('entry', 'file', 'icon', 'readmeFile'):
            if field in manifest:
                name = manifest[field]
                if not isinstance(name, str) or '/' in name or '\\' in name or base + name not in files:
                    raise ValueError(f'Missing/unsafe catalog {field}: {path}')
    return files


def validate_locks(files):
    if any(hashlib.sha256(files.get(p, b'')).hexdigest() != digest for p, digest in LOCKS.items()):
        raise ValueError('Module locks changed: review binary dependency licenses before packaging')


def no_links(path):
    for part in (path, *path.parents):
        if part.is_symlink() or (hasattr(part, 'is_junction') and part.is_junction()):
            raise ValueError(f'Symlink/junction path is not allowed: {part}')


def load_licenses(cache, goroot):
    result = {}
    inputs = [(goroot / 'LICENSE', 'Go-LICENSE')]
    inputs.extend((cache / module / source, target)
                  for module, entries in LICENSES.items() for source, target in entries.items())
    for folder, target in ((goroot, 'Go'), (cache / 'golang.org/x/sys@v0.44.0', 'x-sys'),
                           (cache / 'golang.org/x/text@v0.22.0', 'x-text')):
        if (folder / 'PATENTS').exists():
            inputs.append((folder / 'PATENTS', target + '-PATENTS'))
    for path, target in inputs:
        no_links(path)
        if not path.is_file() or not (content := path.read_bytes()).strip():
            raise ValueError(f'Missing/empty binary license or NOTICE: {path}')
        result['licenses/' + target] = content  # Preserve original bytes, including NOTICE.
    return result


def build_windows(source, executable):
    # Do not inherit private modfiles, workspaces, tags, ldflags, toolchain downloads or overlays.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('GO', 'CGO'))}
    env.update(GOOS='windows', GOARCH='amd64', GOAMD64='v1', CGO_ENABLED='0', GOTOOLCHAIN='local',
               GOWORK='off', GOENV='off', GOFLAGS='', GOPROXY='off', GOSUMDB='off', GOVCS='*:off',
               GOPRIVATE='', GONOPROXY='none', GONOSUMDB='none',
               GOCACHE=str(source.parent / 'gocache'), GOTMPDIR=str(source.parent / 'gotmp'))
    Path(env['GOTMPDIR']).mkdir()
    go = shutil.which('go')
    if not go:
        raise ValueError('An installed Go toolchain and cached dependencies are required; no downloads')
    def run(*args):
        return subprocess.run([go, *args], cwd=source, env=env, check=True, stdout=subprocess.PIPE).stdout
    info = json.loads(run('env', '-json', 'GOMODCACHE', 'GOROOT', 'GOVERSION', 'GOHOSTOS', 'GOHOSTARCH'))
    if (info['GOHOSTOS'], info['GOHOSTARCH']) != ('windows', 'amd64'):
        raise ValueError('Run this fixed Windows amd64 builder on Windows amd64')
    env['GOMODCACHE'] = info['GOMODCACHE']
    run('mod', 'verify')
    run('-C', 'tools/winicon', 'mod', 'verify')
    modules = set(run('list', '-mod=readonly', '-deps', '-f',
                      '{{if and .Module (not .Module.Main)}}{{.Module.Path}}@{{.Module.Version}}{{end}}',
                      './cmd/openlive').decode().split())
    if modules != LICENSES.keys():
        raise ValueError(f'Unreviewed linked modules: {sorted(modules)}')
    licenses = load_licenses(Path(info['GOMODCACHE']), Path(info['GOROOT']))
    run('run', '-C', 'tools/winicon', '-mod=readonly', '.')
    if not (source / 'internal/startup/appicon_windows_amd64.syso').is_file():
        raise ValueError('winicon did not produce the Windows amd64 icon resource')
    run('build', '-mod=readonly', '-trimpath', '-buildvcs=false', '-ldflags=-H windowsgui',
        '-o', str(executable), './cmd/openlive')
    return info['GOVERSION'], licenses


def validate_executable(data):
    # A small format guard, not a loader; the EXE is always built here, never supplied by CLI.
    try:
        pe = struct.unpack_from('<I', data, 0x3c)[0]
        optional = pe + 24
        valid = (data[:2] == b'MZ' and data[pe:pe + 4] == b'PE\0\0' and
                 struct.unpack_from('<H', data, pe + 4)[0] == 0x8664 and
                 struct.unpack_from('<H', data, optional)[0] == 0x20b and
                 struct.unpack_from('<H', data, optional + 68)[0] == 2)
    except struct.error:
        valid = False
    if not valid:
        raise ValueError('Build output is not a Windows amd64 GUI PE executable')


def notices(licenses):
    text = '''# OpenLiveGo Windows 二进制发行声明

本包含编译后的 OpenLiveGo.exe。项目自有代码使用根目录 LICENSE；这不是对整包的统一 MIT 授权。
上游主播代码及保留的适配声明见 dafeiyu-vtuber/LICENSE 和 dafeiyu-vtuber/third_party/。
内置插件自有代码各保留插件目录的 LICENSE。LiveGo 适配器按根 MIT 许可，不含 LiveGo 程序。
保留项目原图标及启动器图片，依原有素材授权，不由项目 MIT 重新授权；不能按根 MIT 将这些素材统一授权。
品牌原文件为 app-icon.ico、app-icon.png、launcher_ui/mark.png、launcher_ui/studio-portrait.webp，
逐字节取自 SOURCE.json 记录的同一 Git 提交，不重画、不从工作区复制。
原仓库素材声明明确：图标、立绘等不因在仓库或 EXE 中出现就获得再分发许可，需另行核实素材授权。
overlay 图层和插件图标仍使用净化导出器的项目自有 MIT 示例图形，与上述品牌原图分开。
不含原始桌宠资源、whale-maid/dsh-whale 角色美术包、Python 主播或 AGPL 平台采集器。

链接依赖及许可原文（NOTICE 为独立保留的上游声明，不由根 MIT 替代）：
- Go 标准库/运行时：BSD-3-Clause，见 licenses/Go-LICENSE。
- coder/websocket v1.8.15：ISC。
- go-ole v1.3.0：MIT。
- wazero v1.12.0：Apache-2.0，附 LICENSE 和 NOTICE。
- go-webview2 v1.0.22：根 MIT；webviewloader 子目录 ISC，两个原文分别保留。
- golang.org/x/sys v0.44.0、golang.org/x/text v0.22.0：BSD-3-Clause。
- yaml.v3 v3.0.1：MIT 与 Apache-2.0，附 LICENSE 和 NOTICE。

仅使用默认 Go WebView2 loader，不启用 native_webview2loader，不链接 go-winloader，
不捆绑微软 WebView2Loader.dll 或 WebView2 Runtime。已安装运行时适用微软独立条款。
Python/edge-tts、OBS、LiveGo 等可选外部程序不在包内，各有独立许可和服务条款。
所有原文逐文件列在下方；完整构建来源、工具链版本及文件摘要见 SOURCE.json。

'''
    return (text + ''.join(f'- [{p}]({p})\n' for p in sorted(licenses))).encode('utf-8')


def check_output(output):
    if output.suffix.lower() != '.zip' or any(p.lower() == '.git' or p == '..' for p in output.parts):
        raise ValueError('Choose a new .zip path outside .git')
    validate_paths([output.name])
    if os.path.lexists(output):
        raise FileExistsError(f'Refusing to overwrite existing path: {output}')
    no_links(output)


def package(root, output):
    output = output.absolute()
    check_output(output)
    with tempfile.TemporaryDirectory(prefix='openlive-windows-') as temporary:
        work = Path(temporary)
        revision, source_digest = exporter.export(root, work / 'source.zip')
        sources = read_export(work / 'source.zip')
        sources.update(read_branding(root, revision))
        validate_locks(sources)
        files = select_runtime(sources)
        source = work / 'source'
        materialize(source, sources)
        executable = work / 'OpenLiveGo.exe'
        version, licenses = build_windows(source, executable)
        data = executable.read_bytes()
        validate_executable(data)
        for name, content in licenses.items():
            if name in files and files[name] != content:
                raise ValueError(f'Cached license differs from reviewed HEAD: {name}')
            files[name] = content
        files.update({'OpenLiveGo.exe': data, 'START-HERE.txt': GUIDE.encode('utf-8'),
                      'THIRD_PARTY_NOTICES.md': notices(licenses)})
        files['SOURCE.json'] = exporter.json_bytes({
            'formatVersion': 1, 'sourceCommit': revision, 'sourceExportSHA256': source_digest,
            'sourceExportScope': 'sanitized-baseline-before-branding',
            'brandAssets': {p: hashlib.sha256(sources[p]).hexdigest() for p in BRAND_ASSETS},
            'target': 'windows/amd64', 'goVersion': version, 'cgoEnabled': False,
            'buildFlags': ['-mod=readonly', '-trimpath', '-buildvcs=false', '-ldflags=-H windowsgui'],
            'files': {p: hashlib.sha256(b).hexdigest() for p, b in sorted(files.items())},
        })
        validate_paths(files)
        archive = work / ARCHIVE_NAME
        with ZipFile(archive, 'x', ZIP_DEFLATED, compresslevel=9) as destination:
            for name, content in sorted(files.items()):
                entry = ZipInfo('OpenLiveGo/' + name, (1980, 1, 1, 0, 0, 0))
                entry.compress_type = ZIP_DEFLATED
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                destination.writestr(entry, content, compresslevel=9)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        check_output(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        created = False
        try:
            with output.open('xb') as destination:
                created = True
                with archive.open('rb') as built:
                    shutil.copyfileobj(built, destination)
        except BaseException:
            if created:
                output.unlink()
            raise
    return revision, digest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'build' / ARCHIVE_NAME,
                        help='new ZIP path; existing files/directories are never overwritten')
    args = parser.parse_args(argv)
    try:
        revision, digest = package(ROOT, args.output)
    except (OSError, ValueError, BadZipFile, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Packaging stopped: {error}\n')
    print(f'{args.output}\nSource HEAD: {revision}\nSHA-256: {digest}')


if __name__ == '__main__':
    main()

"""生成大肥鱼的 OBS 场景集合、配置文件和启动脚本（OBS 要先关掉）。

游戏画面延迟：OBS 自带的“渲染延迟”最多 0.5 秒，所以绕一圈——
“游戏原画”场景只放游戏采集，虚拟摄像机输出这个场景；正式场景再把虚拟摄像机当视频采集设备接回来，
挂“视频延迟（异步）”滤镜。游戏声音单独用应用音频采集，同步偏移同样的秒数。她的声音和字幕不延迟。
秒数取 config.yaml 的 overlay.game_delay_seconds，改了重新跑一次本脚本。

游戏采集和游戏声音绑定的窗口取 overlay.game_window（launcher_settings.json 的 obs.gameWindow 优先），
格式是 OBS 的 "标题:类名:exe"；没配就留空，生成后在 OBS 里给这两个源各选一次窗口。

    python scripts/make_obs.py [--obs-dir %APPDATA%\\obs-studio] [--obs-exe ...\\obs64.exe]

不改已有的场景集合和配置文件；同名的旧文件先备份成 .bak-时间。
"""
import argparse
import configparser
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
NAME = 'DaFeiYu'  # 配置文件和场景集合名；用英文是因为中文命令行参数传给 OBS 会乱码
STAGE = '大肥鱼直播'
RAW = '游戏原画'
CANVAS = '6c69626f-6273-4c00-9d88-c5136d61696e'  # OBS 主画布固定的 uuid
OBS_EXES = [r'C:\Program Files\obs-studio\bin\64bit\obs64.exe',
            r'C:\Program Files (x86)\Steam\steamapps\common\OBS Studio\bin\64bit\obs64.exe']


def atomic_write_text(path, text, encoding='utf-8'):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding=encoding, newline='',
                                         dir=path.parent, prefix=f'.{path.name}.', delete=False) as output:
            temp = Path(output.name)
            output.write(text)
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generation_fingerprint(obs_dir, exe, settings_path=None, root=None):
    """只记录摘要，不把配置或密钥复制到生成记录；启动器无需依赖 PyYAML。"""
    root = Path(root or ROOT)
    settings_path = Path(settings_path or root.parent / 'launcher_settings.json')
    settings = json.loads(settings_path.read_text(encoding='utf-8')) if settings_path.exists() else {}
    inputs = {
        'version': 1, 'root': str(root.resolve()), 'obsDir': str(Path(obs_dir).resolve()),
        'obsExe': str(Path(exe).resolve()),
        'config': file_hash(root / 'config.yaml'),
        'generator': file_hash(root / 'scripts' / 'make_obs.py'),
        'obs': settings.get('obs'),
        'port': (settings.get('server') or {}).get('port'),
    }
    raw = json.dumps(inputs, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def semantic_hash(value):
    # OBS 会改写缩进、键序和浮点格式；这些不是预设变化。
    def normalize(item):
        if isinstance(item, dict):
            return {key: normalize(value) for key, value in item.items()}
        if isinstance(item, list):
            return [normalize(value) for value in item]
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            return float(item)
        return item
    raw = json.dumps(normalize(value), ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def managed_source(src):
    """只比较生成器管理的源/布局，容忍 OBS 添加元数据或改写 UUID。"""
    kind = src['id']
    keys = {
        'game_capture': ('capture_mode', 'window', 'priority', 'capture_cursor', 'capture_audio'),
        'wasapi_process_output_capture': ('window', 'priority'),
        'browser_source': ('is_local_file', 'local_file', 'width', 'height', 'reroute_audio', 'shutdown', 'restart_when_active'),
        'dshow_input': ('video_device_id', 'res_type', 'active', 'deactivate_when_not_showing'),
        'async_delay_filter': ('delay_ms',),
    }
    settings = src.get('settings') or {}
    managed = {key: settings.get(key) for key in keys.get(kind, ())}
    if kind == 'scene':
        fields = ('name', 'visible', 'pos', 'scale', 'rot', 'align', 'bounds_type', 'bounds_align',
                  'bounds', 'crop_left', 'crop_top', 'crop_right', 'crop_bottom')
        managed['items'] = [{key: item.get(key) for key in fields} for item in settings['items']]
    return {'name': src['name'], 'id': kind, 'settings': managed,
            'sync': src.get('sync', 0), 'mixers': src.get('mixers', 0),
            'filters': [managed_source(f) for f in src.get('filters', [])]}


def artifact_hashes(obs_dir, root=None):
    """校验必需结构和本地浏览器页面，再返回完整产物摘要。"""
    root = Path(root or ROOT)
    scene_path = Path(obs_dir) / 'basic' / 'scenes' / f'{NAME}.json'
    profile_path = Path(obs_dir) / 'basic' / 'profiles' / NAME / 'basic.ini'
    data = json.loads(scene_path.read_text(encoding='utf-8'))
    sources = data.get('sources') or []
    if (data.get('name') != NAME
            or not any(s.get('id') == 'scene' and s.get('name') == STAGE for s in sources)):
        raise ValueError('场景集合不完整')
    names = {s['name'] for s in sources}
    by_uuid = {s.get('uuid'): s['name'] for s in sources}
    if len(names) != len(sources):
        raise ValueError('场景源名称重复')
    for src in sources:
        if src.get('id') == 'scene':
            for entry in src['settings']['items']:
                if (entry.get('name') not in names or (entry.get('source_uuid')
                        and by_uuid.get(entry['source_uuid']) != entry['name'])):
                    raise ValueError('场景源链接不匹配')
    ini = configparser.ConfigParser(interpolation=None)
    ini.read_string(profile_path.read_text(encoding='utf-8-sig'))
    if ini.get('General', 'Name') != NAME:
        raise ValueError('配置文件名称不匹配')
    width, height = ini.getint('Video', 'BaseCX'), ini.getint('Video', 'BaseCY')
    if (width < 320 or height < 320 or ini.getint('Video', 'OutputCX') != width
            or ini.getint('Video', 'OutputCY') != height):
        raise ValueError('配置文件画布不完整')
    profile_keys = ('BaseCX', 'BaseCY', 'OutputCX', 'OutputCY', 'FPSType', 'FPSCommon')
    virtual = data.get('virtual-camera') or {}
    hashes = {
        str(scene_path.resolve()): semantic_hash({
            'sources': sorted((managed_source(s) for s in sources), key=lambda s: s['name']),
            'virtual-camera': ({key: virtual.get(key) for key in ('type2', 'scene')}
                               if any(s.get('id') == 'dshow_input' for s in sources) else None),
        }),
        str(profile_path.resolve()): semantic_hash({key: ini.get('Video', key) for key in profile_keys}),
    }
    paths = [root / 'obs.bat']
    for src in sources:
        if src.get('id') != 'browser_source':
            continue
        settings = src['settings']
        path = Path(settings['local_file'])
        if (not settings.get('is_local_file') or path.resolve().parent != (root / 'runtime' / 'obs').resolve()
                or settings.get('width') != width or settings.get('height') != height):
            raise ValueError('浏览器源页面或画布不匹配')
        paths.append(path)
    hashes.update({str(path.resolve()): file_hash(path) for path in paths})
    return hashes


def scene_status(obs_dir, exe, settings_path=None, root=None):
    """生成、环境检查和打开 OBS 使用同一就绪契约。任何损坏都按未就绪处理。"""
    root = Path(root or ROOT)
    try:
        record = json.loads((root / 'runtime' / 'obs' / 'manifest.json').read_text(encoding='utf-8'))
        if record.get('version') != 1 or not isinstance(record.get('startVirtualCam'), bool):
            raise ValueError('生成记录版本或结构不匹配')
        if record.get('fingerprint') != generation_fingerprint(obs_dir, exe, settings_path, root):
            return {'sceneReady': False, 'sceneReason': '配置已变化，需要重新生成 OBS 场景'}
        if record.get('artifacts') != artifact_hashes(obs_dir, root):
            return {'sceneReady': False, 'sceneReason': 'OBS 产物已修改或不完整，需要重新生成'}
        return {'sceneReady': True, 'sceneReason': '', 'startVirtualCam': bool(record.get('startVirtualCam'))}
    except Exception as exc:
        return {'sceneReady': False, 'sceneReason': f'OBS 场景未就绪：{type(exc).__name__}: {exc}'}


def source(kind, name, settings, **extra):
    return {'name': name, 'uuid': str(uuid.uuid4()), 'id': kind, 'versioned_id': kind, 'settings': settings,
            'mixers': 255, 'sync': 0, 'flags': 0, 'volume': 1.0, 'balance': 0.5, 'enabled': True, 'muted': False,
            'hotkeys': {}, 'monitoring_type': 0, 'private_settings': {}, **extra}


def item(src, n, x=0, y=0, box=None):
    # box=(宽, 高)：等比缩放塞进这个框（OBS 的“缩放到内部”）；不给就原尺寸。
    return {'name': src['name'], 'source_uuid': src['uuid'], 'visible': True, 'locked': False, 'rot': 0.0,
            'align': 5, 'bounds_type': 2 if box else 0, 'bounds_align': 0, 'bounds_crop': False,
            'crop_left': 0, 'crop_top': 0, 'crop_right': 0, 'crop_bottom': 0, 'id': n, 'group_item_backup': False,
            'pos': {'x': float(x), 'y': float(y)}, 'scale': {'x': 1.0, 'y': 1.0},
            'bounds': {'x': float(box[0]), 'y': float(box[1])} if box else {'x': 0.0, 'y': 0.0},
            'scale_filter': 'disable', 'blend_method': 'default', 'blend_type': 'normal',
            'show_transition': {'duration': 0}, 'hide_transition': {'duration': 0}, 'private_settings': {}}


def scene(name, sources):
    items = [item(s, n, **place) for n, (s, place) in enumerate(sources, 1)]
    return source('scene', name, {'id_counter': len(items), 'custom_size': False, 'items': items},
                  mixers=0, canvas_uuid=CANVAS)


# OBS 先开、主播程序后开时，浏览器源第一次加载失败就再也不重试。所以每个源先打开一个本地等待页：
# 每 2 秒探一下主播程序，连上了再跳到真正的页面。页面加载以后主播程序重启，页面自己会重连。
# 等待时显示一行提示而不是全透明，避免 OBS 看起来像"黑屏坏了"。
WAIT_PAGE = """<!doctype html><meta charset="utf-8"><title>等主播程序</title>
<body style="margin:0;background:transparent;color:#8a93a3;font:14px/1.6 system-ui,'Microsoft YaHei',sans-serif;display:flex;align-items:center;justify-content:center;height:100vh">
<div style="text-align:center">
  <div style="font-size:16px;font-weight:600;color:#aeb6c4">等待主播程序启动…</div>
  <div>启动后自动显示画面 · http://127.0.0.1:{port}</div>
</div>
<script>
const host = 'http://127.0.0.1:{port}';
async function go() {{
  try {{ await fetch(host + '/health', {{mode: 'no-cors', cache: 'no-store'}}); location.replace(host + '/overlay/{page}/'); }}
  catch (e) {{ setTimeout(go, 2000); }}
}}
go();
</script>
"""


def windows_path(path):
    # 从 WSL 跑时 /mnt/e/... 要换成 E:\...，OBS 是 Windows 程序。
    parts = Path(path).resolve().parts
    if len(parts) > 2 and parts[1] == 'mnt' and len(parts[2]) == 1:
        return str(PureWindowsPath(f'{parts[2].upper()}:\\', *parts[3:]))
    return str(Path(path).resolve())


def browser(name, page, port, canvas, audio=False):
    wait = ROOT / 'runtime' / 'obs' / f'{page}.html'
    wait.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(wait, WAIT_PAGE.format(port=port, page=page))
    return source('browser_source', name, {'is_local_file': True, 'local_file': windows_path(wait),
                                           'width': canvas['width'], 'height': canvas['height'], 'fps_custom': False,
                                           'reroute_audio': audio, 'shutdown': False, 'restart_when_active': False},
                  mixers=255 if audio else 0, monitoring_type=2 if audio else 0)  # 她的声音：推流 + 本机监听


def configured_obs_exe(settings_path=None) -> str | None:
    """启动器可能把 OBS 装在非默认目录，优先用 launcher_settings.paths.obs。"""
    try:
        settings = json.loads(Path(settings_path or ROOT.parent / 'launcher_settings.json').read_text(encoding='utf-8'))
        raw = (settings.get('paths') or {}).get('obs')
    except (OSError, ValueError, TypeError):
        return None
    if not raw:
        return None
    path = Path(raw)
    if path.is_file():
        return str(path)
    exe = path / 'obs64.exe'
    return str(exe) if exe.is_file() else None


def apply_runtime_obs(cfg, settings_path=None):
    """启动器「OBS 预设」页把布局写到 launcher_settings.json，优先于 config.yaml。"""
    path = Path(settings_path or ROOT.parent / 'launcher_settings.json')
    try:
        settings = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        settings = {}
    server = settings.get('server') if isinstance(settings.get('server'), dict) else {}
    try:
        port = int(server.get('port') or 0)
        if 1024 <= port <= 65535:
            cfg['server']['port'] = port
    except (TypeError, ValueError):
        pass
    obs = settings.get('obs')
    if isinstance(obs, dict):
        for key in ('game', 'danmaku', 'canvas', 'components'):
            if isinstance(obs.get(key), dict):
                cfg['overlay'][key] = dict(obs[key])
        if isinstance(obs.get('gameWindow'), str):
            cfg['overlay']['game_window'] = obs['gameWindow']
        cfg['overlay']['game_delay_seconds'] = obs.get('delay', 0)
        cfg['overlay']['sources'] = obs.get('sources') or {}
        cfg['overlay']['preset'] = obs.get('preset') or 'custom'
    return cfg


def game_window(overlay):
    """OBS 的 window 字符串（"标题:类名:exe"）。没配就留空，生成后在 OBS 里给两个源各选一次窗口。"""
    raw = overlay.get('game_window')
    return raw.strip() if isinstance(raw, str) else ''


def canvas_size(value):
    raw = value if isinstance(value, dict) else {}
    try:
        width = int(raw.get('width') or 1920)
        height = int(raw.get('height') or 1080)
    except (TypeError, ValueError):
        width, height = 1920, 1080
    return {'width': max(320, min(3840, width)), 'height': max(320, min(3840, height))}


def collection(cfg):
    overlay = cfg['overlay']
    game, delay = overlay['game'], float(overlay.get('game_delay_seconds') or 0)
    canvas = canvas_size(overlay.get('canvas'))
    flags = overlay.get('sources') or {}
    window = game_window(overlay)
    def on(name):
        return bool(flags.get(name, True))
    capture = source('game_capture', '游戏采集', {'capture_mode': 'window', 'window': window, 'priority': 2,
                                                'capture_cursor': False, 'capture_audio': False}, mixers=0)
    sound = source('wasapi_process_output_capture', '游戏声音', {'window': window, 'priority': 2},
                   sync=int(delay * 1e9))
    port = cfg['server']['port']
    pages = []
    if on('stage'):
        pages.append(browser('舞台背景', 'stage', port, canvas))
    if on('status'):
        pages.append(browser('状态卡', 'status', port, canvas))
    if on('danmaku'):
        pages.append(browser('弹幕', 'danmaku', port, canvas))
    if on('subtitle'):
        pages.append(browser('字幕', 'subtitle', port, canvas))
    if on('avatar'):
        pages.append(browser('形象（她的声音）', 'avatar', port, canvas, audio=True))
    if on('music'):
        pages.append(browser('点歌台', 'music', port, canvas, audio=True))
    frame = {'x': game['left'], 'y': game['top'], 'box': (game['width'], game['height'])}
    extra, sources = {}, [capture]
    if delay:
        # 要延迟：游戏采集放进“游戏原画”，虚拟摄像机输出它，正式场景接回来再挂异步延迟滤镜。
        raw = scene(RAW, [(capture, {'box': (canvas['width'], canvas['height'])})])
        delayed = source('dshow_input', '游戏画面（延迟）', {'video_device_id': 'OBS Virtual Camera:', 'res_type': 0,
                                                        'active': True, 'deactivate_when_not_showing': False}, mixers=0,
                         filters=[source('async_delay_filter', '视频延迟（异步）', {'delay_ms': int(delay * 1000)}, mixers=0)])
        sources += [raw, delayed]
        shown = delayed
        extra = {'virtual-camera': {'type2': 1, 'scene': RAW}}  # 1 = 输出指定场景
    else:
        shown = capture  # 不延迟（先说后打）：游戏采集直接放进画框
    main = scene(STAGE, [(shown, frame), (sound, {})] + [(p, {}) for p in pages])
    order = [{'name': STAGE}] + ([{'name': RAW}] if delay else [])
    return {'name': NAME, 'sources': [*sources, sound, *pages, main], 'groups': [],
            'scene_order': order, 'current_scene': STAGE, 'current_program_scene': STAGE,
            'current_transition': '淡入淡出', 'transition_duration': 300, 'transitions': [],
            **extra, 'modules': {}}


def backup(path):
    if path.exists():
        shutil.copy2(path, path.with_name(f'{path.name}.bak-{datetime.now():%Y%m%d-%H%M%S}'))


def profile(obs_dir, canvas):
    """新建（或更新）同名配置文件：画布和输出跟着预设走（横屏/竖屏），其余照抄最近用的配置。"""
    folder = obs_dir / 'basic' / 'profiles' / NAME
    ini = configparser.ConfigParser(interpolation=None)
    ini.optionxform = str
    fresh = not folder.exists()
    if fresh:
        others = sorted((p for p in folder.parent.glob('*/basic.ini')), key=lambda p: p.stat().st_mtime)
        folder.mkdir(parents=True)
        if others:
            for f in others[-1].parent.iterdir():
                if f.name in ('basic.ini', 'streamEncoder.json', 'recordEncoder.json'):
                    shutil.copy2(f, folder / f.name)
    path = folder / 'basic.ini'
    if path.exists():
        if not fresh:
            backup(path)
        try:
            ini.read(path, encoding='utf-8-sig')
        except configparser.Error:
            # 损坏文件已备份；不要让它阻止重新生成必需配置。
            ini.clear()
            ini.defaults().clear()
    width, height = str(canvas['width']), str(canvas['height'])
    for section, values in {'General': {'Name': NAME},
                            'Video': {'BaseCX': width, 'BaseCY': height, 'OutputCX': width, 'OutputCY': height,
                                      'FPSType': '0', 'FPSCommon': '60'}}.items():
        if not ini.has_section(section):
            ini.add_section(section)
        for key, value in values.items():
            ini[section][key] = value
    output = io.StringIO(newline='\r\n')
    ini.write(output, space_around_delimiters=False)
    atomic_write_text(path, output.getvalue(), encoding='utf-8-sig')
    return path


def launcher(exe, delay):
    text = ('@echo off\r\nchcp 65001 >nul\r\n'
            'rem 用大肥鱼的配置和场景打开 OBS；画面要延迟时顺便开虚拟摄像机（延迟靠它）。\r\n'
            f'cd /d "{PureWindowsPath(exe).parent}"\r\n'
            f'start "" obs64.exe --profile "{NAME}" --collection "{NAME}"{" --startvirtualcam" if delay else ""}\r\n')
    atomic_write_text(ROOT / 'obs.bat', text)


def main():
    import yaml  # 启动器只导入就绪校验函数，不要求它自身安装 PyYAML。

    parser = argparse.ArgumentParser()
    appdata = os.environ.get('APPDATA')
    parser.add_argument('--obs-dir', default=str(Path(appdata) / 'obs-studio') if appdata else None)
    parser.add_argument('--obs-exe')
    parser.add_argument('--settings', default=str(ROOT.parent / 'launcher_settings.json'))
    args = parser.parse_args()
    if not args.obs_dir:
        parser.error('APPDATA 未设置，请用 --obs-dir 指定 OBS 配置目录')
    args.obs_exe = (args.obs_exe or configured_obs_exe(args.settings)
                    or next((p for p in OBS_EXES if Path(p).exists()), OBS_EXES[0]))
    obs_dir = Path(args.obs_dir)
    fingerprint = generation_fingerprint(obs_dir, args.obs_exe, args.settings)
    cfg = yaml.safe_load((ROOT / 'config.yaml').read_text(encoding='utf-8'))
    cfg = apply_runtime_obs(cfg, args.settings)
    scenes = obs_dir / 'basic' / 'scenes' / f'{NAME}.json'
    scenes.parent.mkdir(parents=True, exist_ok=True)
    backup(scenes)
    atomic_write_text(scenes, json.dumps(collection(cfg), ensure_ascii=False, indent=1))
    canvas = canvas_size(cfg['overlay'].get('canvas'))
    ini = profile(obs_dir, canvas)
    delay = float(cfg['overlay'].get('game_delay_seconds') or 0)
    launcher(args.obs_exe, delay)
    artifacts = artifact_hashes(obs_dir)
    if fingerprint != generation_fingerprint(obs_dir, args.obs_exe, args.settings):
        raise ValueError('生成期间配置已变化，请重新生成')
    record = {'version': 1, 'fingerprint': fingerprint, 'artifacts': artifacts,
              'startVirtualCam': bool(delay)}
    atomic_write_text(ROOT / 'runtime' / 'obs' / 'manifest.json',
                      json.dumps(record, ensure_ascii=False, indent=2))
    print(f'场景集合：{scenes}\n配置文件：{ini}\n启动脚本：{ROOT / "obs.bat"}\n'
          f'画布 {canvas.get("width")}×{canvas.get("height")}，'
          f'游戏画面和游戏声音延迟 {delay or 0} 秒')
    if not game_window(cfg['overlay']):
        print('游戏采集窗口未配置：请在 OBS 里给"游戏采集"和"游戏声音"各选一次窗口，'
              '或在 config.yaml 的 overlay.game_window 填 "标题:类名:exe"。')


if __name__ == '__main__':
    main()

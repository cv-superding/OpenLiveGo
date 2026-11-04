"""外部程序的定位：游戏 / OBS / 抖音直播伴侣。

三级探测，从最可靠到最宽容：
  1. 用户上次手动选过的路径（配置文件）
  2. 注册表卸载项里的 InstallLocation / DisplayIcon（最准，装哪都找得到）
  3. 打包常见的安装路径
  4. 正在运行的进程的 exe 路径（已经开着的一定找得到）

找不到不算错——返回 None，由界面提示用户手动选或者去下载。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

def _base_dir() -> Path:
    """项目根目录。

    打包后 __file__ 指向 PyInstaller 的临时解压目录 _MEIPASS，
    拿它当基准去找「同级的 Slay the Spire 2」必然找不到——
    exe 用户看到的就是「游戏 没找到」，而走注册表的 OBS / 直播伴侣却正常。
    所以 frozen 时必须用 exe 自身所在目录。
    """
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE = _base_dir()
CONFIG_PATH = BASE / 'launcher_settings.json'

# 只取输出的子进程不要弹黑窗（打包成 --windowed 后尤其明显）
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0

# 每个目标：识别用的 exe 名（可多个），以及已知的常见目录
TARGETS = {
    'game': {
        'label': '游戏',
        'exe': ('SlayTheSpire2.exe',),
        'marker': ('data_sts2_windows_x86_64',),   # 没有 exe 时看这个目录
        'subdirs': ('',),
        'known': [
            BASE / 'Slay the Spire 2',
            Path(r'C:\Program Files (x86)\Steam\steamapps\common\Slay the Spire 2'),
            Path(r'C:\Program Files\Steam\steamapps\common\Slay the Spire 2'),
            Path(r'D:\Steam\steamapps\common\Slay the Spire 2'),
            Path(r'E:\Steam\steamapps\common\Slay the Spire 2'),
        ],
        'process': 'SlayTheSpire2.exe',
        'registry': ('Slay the Spire 2',),
        'download': 'https://store.steampowered.com/app/2868840/',
    },
    'obs': {
        'label': 'OBS Studio',
        'exe': ('obs64.exe',),
        'marker': (),
        'subdirs': ('bin/64bit', ''),
        'known': [
            Path(r'C:\Program Files\obs-studio\bin\64bit'),
            Path(r'C:\Program Files (x86)\obs-studio\bin\64bit'),
            Path(r'F:\steam\steamapps\common\OBS Studio\bin\64bit'),
            Path(r'D:\Steam\steamapps\common\OBS Studio\bin\64bit'),
        ],
        'process': 'obs64.exe',
        'registry': ('OBS Studio',),
        'download': 'https://obsproject.com/download',
    },
    'companion': {
        'label': '抖音直播伴侣',
        'exe': ('直播伴侣 Launcher.exe', '直播伴侣.exe'),
        'marker': (),
        'subdirs': ('',),
        'known': [
            Path(r'C:\Program Files\DouyinMoyu'),
            Path(r'C:\Program Files (x86)\DouyinMoyu'),
            Path(r'F:\AdobeAll\douyin-zhibo\webcast_mate'),
        ],
        'process': None,   # 进程名不固定，交给注册表
        'registry': ('直播伴侣', '直播伴侣'),
        'download': 'https://stream.douyin.com/',
    },
}

UNINSTALL_KEYS = [
    (r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', 'HKLM'),
    (r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall', 'HKLM'),
    (r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', 'HKCU'),
]


# ---------- 配置 ----------

def load_config() -> dict:
    try:
        with open(CONFIG_PATH, encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(data: dict) -> None:
    try:
        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


# ---------- 探测 ----------

def _has_target(directory: Path, spec: dict) -> Path | None:
    """目录里（含约定子目录）有没有目标 exe，返回可执行文件所在目录。"""
    for sub in spec['subdirs']:
        cand = directory / sub if sub else directory
        if not cand.is_dir():
            continue
        for exe in spec['exe']:
            if (cand / exe).is_file():
                return cand
        for marker in spec['marker']:
            if (cand / marker).exists():
                return cand
    return None


def _from_registry(spec: dict) -> Path | None:
    try:
        import winreg
    except ImportError:
        return None

    for sub, hive in UNINSTALL_KEYS:
        root = winreg.HKEY_LOCAL_MACHINE if hive == 'HKLM' else winreg.HKEY_CURRENT_USER
        try:
            key = winreg.OpenKey(root, sub)
        except OSError:
            continue
        try:
            count = winreg.QueryInfoKey(key)[0]
        except OSError:
            continue
        for i in range(count):
            try:
                name = winreg.EnumKey(key, i)
                sk = winreg.OpenKey(key, name)
            except OSError:
                continue
            try:
                try:
                    display = winreg.QueryValueEx(sk, 'DisplayName')[0] or ''
                except OSError:
                    display = ''
                if not any(k in display for k in spec['registry']):
                    continue
                for field in ('InstallLocation', 'DisplayIcon'):
                    try:
                        raw = winreg.QueryValueEx(sk, field)[0] or ''
                    except OSError:
                        continue
                    if not raw:
                        continue
                    raw = raw.strip('"').split(',')[0]
                    p = Path(raw)
                    start = p if p.is_dir() else p.parent
                    # 注册表可能只给到安装根目录，往下找一两层
                    for depth in (start, *start.parents[:0]):
                        hit = _has_target(depth, spec)
                        if hit:
                            return hit
                    # 兜底：在根目录下找一层子目录
                    try:
                        for child in start.iterdir():
                            if child.is_dir():
                                hit = _has_target(child.parent / child.name, spec)
                                if hit:
                                    return hit
                    except OSError:
                        pass
            finally:
                try:
                    winreg.CloseKey(sk)
                except OSError:
                    pass
        try:
            winreg.CloseKey(key)
        except OSError:
            pass
    return None


def _from_process(name: str | None) -> Path | None:
    """已经在跑的程序一定能拿到真实路径。"""
    if not name:
        return None
    try:
        out = subprocess.run(['wmic', 'process', 'where', f"name='{name}'", 'get', 'ExecutablePath'],
                             capture_output=True, timeout=8, creationflags=NO_WINDOW)
        text = (out.stdout or b'').decode('gbk', errors='replace')
        for line in text.splitlines():
            line = line.strip()
            if line.lower().endswith('.exe') and Path(line).is_file():
                return Path(line).parent
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def detect(kind: str, config: dict | None = None) -> dict:
    spec = TARGETS[kind]
    cfg = config if config is not None else load_config()
    saved = (cfg.get('paths') or {}).get(kind)

    # 1) 用户选过的
    if saved:
        p = Path(saved)
        hit = _has_target(p, spec)
        if hit:
            return {'path': str(hit), 'source': 'saved', 'ok': True}
        # 存过但已经失效（卸载/移动），继续往下探测

    # 2) 注册表
    hit = _from_registry(spec)
    if hit:
        return {'path': str(hit), 'source': 'registry', 'ok': True}

    # 3) 常见路径
    for cand in spec['known']:
        hit = _has_target(cand if cand.is_dir() else cand.parent, spec)
        if hit:
            return {'path': str(hit), 'source': 'known', 'ok': True}

    # 4) 运行中的进程
    hit = _from_process(spec['process'])
    if hit:
        return {'path': str(hit), 'source': 'running', 'ok': True}

    return {'path': None, 'source': None, 'ok': False}


def detect_all() -> dict:
    cfg = load_config()
    return {
        'items': {kind: {**detect(kind, cfg), 'label': TARGETS[kind]['label'],
                         'download': TARGETS[kind]['download']} for kind in TARGETS},
        'paths': cfg.get('paths') or {},
    }


def remember(kind: str, directory: str) -> dict:
    """记下用户选的目录；返回校验结果，选错了要能立刻告诉他。"""
    if kind not in TARGETS:
        return {'ok': False, 'message': '未知项目'}
    spec = TARGETS[kind]
    p = Path(directory)
    hit = _has_target(p, spec)
    if not hit:
        names = ' / '.join(spec['exe']) or spec['marker'][0]
        return {'ok': False, 'message': f'这个目录里没找到 {names}，换一个试试'}

    cfg = load_config()
    paths = cfg.setdefault('paths', {})
    paths[kind] = str(hit)
    save_config(cfg)
    return {'ok': True, 'path': str(hit), 'message': '已记住'}

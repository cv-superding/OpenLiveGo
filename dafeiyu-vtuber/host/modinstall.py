"""游戏 Mod 的检测与安装。

范围刻意收得很窄：只碰 `<游戏目录>/mods/` 这一层，只复制编译产物里的固定几个文件。
不递归删除、不动游戏本体、不改存档。

安全前提（每次调用都重新确认）：
- 游戏进程在跑就拒绝覆盖（Windows 会锁 DLL，硬覆盖会留下半截文件）
- 覆盖前把旧文件复制成 `.bak`，失败可回退
- 目标路径必须落在 mods/ 目录内，防止配置被篡改成任意路径
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # dafeiyu-vtuber
PROJECT = ROOT.parent                                   # STS2-AI

# 编译产物（改 C# 后重新构建，只换这个 dll）
BUILD_DIR = PROJECT / 'STS2-Agent-dafeiyu' / 'STS2AIAgent' / 'bin' / 'Release' / 'net9.0'
BUILD_DLL = BUILD_DIR / 'STS2AIAgent.dll'

# 首次安装时需要的静态文件：dll 之外还有 Godot 资源包和 Mod 清单，
# 缺了它们游戏不认这个 Mod。它们不在编译产物里，从当前 mods 目录原样保留。
STATIC_FILES = ('STS2AIAgent.pck', 'mod_id.json')

GAME_CANDIDATES = [
    PROJECT / 'Slay the Spire 2',
    Path(r'C:\Program Files (x86)\Steam\steamapps\common\Slay the Spire 2'),
    Path(r'C:\Program Files\Steam\steamapps\common\Slay the Spire 2'),
    Path(r'D:\Steam\steamapps\common\Slay the Spire 2'),
    Path(r'E:\Steam\steamapps\common\Slay the Spire 2'),
]

GAME_PROCESS = 'SlayTheSpire2'


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def configured_game_dir() -> Path | None:
    try:
        data = json.loads((PROJECT / 'launcher_settings.json').read_text(encoding='utf-8'))
        raw = (data.get('paths') or {}).get('game')
        return Path(raw) if raw else None
    except (OSError, ValueError, TypeError):
        return None


def find_game_dir() -> Path | None:
    saved = configured_game_dir()
    if saved and ((saved / 'SlayTheSpire2.exe').is_file() or (saved / 'data_sts2_windows_x86_64').is_dir()):
        return saved
    for cand in GAME_CANDIDATES:
        if (cand / 'SlayTheSpire2.exe').is_file() or (cand / 'data_sts2_windows_x86_64').is_dir():
            return cand
    return None


def game_running() -> bool:
    # tasklist 的输出是系统代码页（中文 Windows 上是 GBK），不能按 UTF-8 解码：
    # 解码失败会让 stdout 变成空串，于是「有游戏在跑」被误判成「没在跑」，
    # 接着就会去覆盖被占用的 DLL。所以显式指定编码并把异常兜住。
    try:
        out = subprocess.run(['tasklist', '/FI', f'IMAGENAME eq {GAME_PROCESS}.exe'],
                             capture_output=True, timeout=8)
        text = (out.stdout or b'').decode('gbk', errors='replace')
        return GAME_PROCESS.lower() in text.lower()
    except (OSError, subprocess.SubprocessError):
        # 查不出来时按「可能在跑」处理，宁可拒绝也不要写坏文件
        return True


def status() -> dict:
    game = find_game_dir()
    info = {'game_dir': str(game) if game else None,
            'mods_dir': str(game / 'mods') if game else None,
            'build_ready': BUILD_DLL.is_file(),
            'build_path': str(BUILD_DLL),
            'installed': False, 'up_to_date': False,
            'installed_version': None, 'build_version': None,
            'missing_static': [], 'running': game_running()}

    if BUILD_DLL.is_file():
        info['build_version'] = BUILD_DLL.stat().st_mtime_ns

    if not game:
        return info

    mods = game / 'mods'
    target = mods / 'STS2AIAgent.dll'
    if target.is_file():
        info['installed'] = True
        info['installed_version'] = target.stat().st_mtime_ns
        if BUILD_DLL.is_file():
            info['up_to_date'] = sha256(target) == sha256(BUILD_DLL)
    info['missing_static'] = [n for n in STATIC_FILES if not (mods / n).is_file()]
    return info


def install() -> dict:
    """把编译产物复制进 mods。返回 {ok, action, message, ...}，不抛异常。"""
    game = find_game_dir()
    if not game:
        return {'ok': False, 'action': 'none', 'message': '没找到游戏目录，请确认游戏装在候选路径之一'}
    if not BUILD_DLL.is_file():
        return {'ok': False, 'action': 'none', 'message': '没有编译产物，先在 STS2-Agent-dafeiyu 里构建'}
    if game_running():
        return {'ok': False, 'action': 'none', 'message': '游戏正在运行，先完全退出再安装（DLL 被占用时会写坏）'}

    mods = (game / 'mods').resolve()
    if not mods.is_relative_to(game.resolve()):
        return {'ok': False, 'action': 'none', 'message': 'mods 目录不在游戏目录内，拒绝写入'}

    target = mods / 'STS2AIAgent.dll'
    if target.is_file() and sha256(target) == sha256(BUILD_DLL):
        return {'ok': True, 'action': 'current', 'message': '已经是最新版本，无需操作'}

    mods.mkdir(parents=True, exist_ok=True)

    backed_up = None
    if target.is_file():
        backup = mods / 'STS2AIAgent.dll.bak'
        try:
            shutil.copy2(target, backup)
            backed_up = str(backup)
        except OSError as exc:
            return {'ok': False, 'action': 'none', 'message': f'备份旧 DLL 失败，已中止：{exc}'}

    try:
        shutil.copy2(BUILD_DLL, target)
    except OSError as exc:
        return {'ok': False, 'action': 'none', 'message': f'复制失败：{exc}'}

    still_missing = [n for n in STATIC_FILES if not (mods / n).is_file()]
    detail = '已更新 Mod' if backed_up else '已安装 Mod'
    if still_missing:
        detail += f'；但缺少 {", ".join(still_missing)}，游戏可能不认这个 Mod'
    return {'ok': True, 'action': 'installed', 'message': detail,
            'backup': backed_up, 'missing_static': still_missing,
            'sha256': sha256(target)[:16]}

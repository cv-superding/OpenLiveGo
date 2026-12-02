"""STS2 Mod 检测/安装：宿主显式传路径，只更新 mods 内的 DLL。

不猜插件所在目录，不下载资源，不启动游戏；覆盖前备份，游戏运行或
进程检测失败时拒绝写入。PCK/清单必须已由用户安装完整。
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

GAME_PROCESS = 'SlayTheSpire2'
STATIC_FILES = ('STS2AIAgent.pck', 'mod_manifest.json')


@dataclass(frozen=True)
class HostPaths:
    host_root: Path | None = None
    settings_path: Path | None = None


_default_paths = HostPaths()


def resolve_paths(*, host_root=None, settings_path=None) -> HostPaths:
    """显式路径优先；旧入口仅采用 configure 或已加载的 launcher_paths。"""
    if host_root is not None or settings_path is not None:
        if host_root is None or settings_path is None:
            return HostPaths()
        root, settings = Path(host_root), Path(settings_path)
        if not root.is_absolute() or not settings.is_absolute():
            return HostPaths()
        return HostPaths(root.resolve(), settings.resolve())
    if _default_paths.host_root is not None:
        return _default_paths
    launcher = sys.modules.get('launcher_paths')
    if launcher is not None:
        root = getattr(launcher, 'BASE', None)
        settings = getattr(launcher, 'CONFIG_PATH', None)
        if root is not None and settings is not None:
            return resolve_paths(host_root=root, settings_path=settings)
    return HostPaths()


def configure(*, host_root, settings_path) -> HostPaths:
    """启动器动态加载后的无参入口配置；游戏适配器应逐次传 paths。"""
    global _default_paths
    paths = resolve_paths(host_root=host_root, settings_path=settings_path)
    if paths.host_root is None or paths.settings_path is None:
        raise ValueError('host_root 和 settings_path 必须都是绝对路径')
    _default_paths = paths
    return paths


def _paths(paths):
    return paths if paths is not None else resolve_paths()


def _build_dll(paths):
    if paths.host_root is None:
        return None
    return paths.host_root / 'STS2-Agent-dafeiyu/STS2AIAgent/bin/Release/net9.0/STS2AIAgent.dll'


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def configured_game_dir(*, paths=None) -> Path | None:
    paths = _paths(paths)
    if paths.settings_path is None:
        return None
    try:
        data = json.loads(paths.settings_path.read_text(encoding='utf-8'))
        entries = data.get('paths') if isinstance(data, dict) else None
        raw = entries.get('game') if isinstance(entries, dict) else None
        if not isinstance(raw, str) or not raw.strip():
            return None
        game = Path(raw)
        # 旧配置若保存相对目录，基准是明确的宿主根，不是插件/CWD。
        if not game.is_absolute():
            if paths.host_root is None:
                return None
            game = paths.host_root / game
        return game.resolve()
    except (OSError, ValueError, TypeError):
        return None


def find_game_dir(*, paths=None) -> Path | None:
    paths = _paths(paths)
    if paths.host_root is None or paths.settings_path is None:
        return None
    saved = configured_game_dir(paths=paths)
    # 手选路径存在时不悄悄回退到另一份游戏。
    candidates = [saved] if saved else [paths.host_root / 'Slay the Spire 2']
    for candidate in candidates:
        if (candidate / 'SlayTheSpire2.exe').is_file() or (candidate / 'data_sts2_windows_x86_64').is_dir():
            return candidate
    return None


def game_running() -> bool:
    try:
        out = subprocess.run(['tasklist', '/FI', f'IMAGENAME eq {GAME_PROCESS}.exe'],
                             capture_output=True, timeout=8,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if out.returncode != 0:
            return True
        text = (out.stdout or b'').decode('gbk', errors='replace')
        return GAME_PROCESS.lower() in text.lower()
    except (OSError, subprocess.SubprocessError):
        return True


def _missing_static(mods):
    missing = []
    if not (mods / 'STS2AIAgent.pck').is_file():
        missing.append('STS2AIAgent.pck')
    # 兼容旧版 Mod 清单文件名，绝不生成假的占位清单。
    if not any((mods / name).is_file() for name in ('mod_manifest.json', 'mod_id.json')):
        missing.append('mod_manifest.json')
    return missing


def _check_boundary(game):
    mods = (game / 'mods').resolve()
    if mods == game.resolve() or not mods.is_relative_to(game.resolve()):
        raise ValueError('mods 目录不在游戏目录内，拒绝写入')
    # DLL/备份/临时文件的符号链接也不能逃出 mods，不能只检查父目录。
    for name in ('STS2AIAgent.dll', 'STS2AIAgent.dll.bak', 'STS2AIAgent.dll.tmp'):
        target = mods / name
        if target.is_symlink() or not target.resolve().is_relative_to(mods):
            raise ValueError(f'{name} 路径越过 mods 边界，拒绝写入')
    return mods


def status(*, paths=None) -> dict:
    paths = _paths(paths)
    build = _build_dll(paths)
    info = {'game_dir': None, 'mods_dir': None,
            'build_ready': bool(build and build.is_file()),
            'build_path': str(build) if build else None,
            'installed': False, 'up_to_date': False,
            'installed_version': None, 'build_version': None,
            'missing_static': [], 'missing_files': [], 'running': game_running()}
    if paths.host_root is None or paths.settings_path is None:
        info['message'] = '未配置宿主路径：需要 host_root 和 settings_path'
        return info
    if not info['build_ready']:
        info['missing_files'].append(str(build))
    else:
        info['build_version'] = build.stat().st_mtime_ns
    game = find_game_dir(paths=paths)
    if game is None:
        info['message'] = f'未找到游戏目录，请检查 {paths.settings_path} 的 paths.game'
        return info
    info.update(game_dir=str(game), mods_dir=str(game / 'mods'))
    try:
        mods = _check_boundary(game)
        target = mods / 'STS2AIAgent.dll'
        info['missing_static'] = _missing_static(mods)
        info['missing_files'].extend(str(mods / name) for name in info['missing_static'])
        if not target.is_file():
            info['missing_files'].append(str(target))
        else:
            info['installed_version'] = target.stat().st_mtime_ns
            info['installed'] = not info['missing_static']
            info['up_to_date'] = bool(info['installed'] and info['build_ready'] and sha256(target) == sha256(build))
    except (OSError, ValueError) as exc:
        info['message'] = str(exc)
    return info


def install(*, paths=None) -> dict:
    """完整资源检查后更新 DLL；任何缺失/失败均返回 ok=False。"""
    paths = _paths(paths)
    if paths.host_root is None or paths.settings_path is None:
        return {'ok': False, 'action': 'none', 'message': '未配置宿主路径：需要 host_root 和 settings_path'}
    game = find_game_dir(paths=paths)
    if game is None:
        return {'ok': False, 'action': 'none', 'message': f'未找到游戏目录，请检查 {paths.settings_path} 的 paths.game'}
    build = _build_dll(paths)
    try:
        mods = _check_boundary(game)
        missing_static = _missing_static(mods)
        missing = ([str(build)] if not build.is_file() else [])
        missing.extend(str(mods / name) for name in missing_static)
        if missing:
            return {'ok': False, 'action': 'none', 'message': '缺少 Mod 资源：' + ', '.join(missing),
                    'missing_static': missing_static, 'missing_files': missing}
        if game_running():
            return {'ok': False, 'action': 'none', 'message': '游戏正在运行或进程检测失败，先完全退出再安装'}
        target = mods / 'STS2AIAgent.dll'
        if target.is_file() and sha256(target) == sha256(build):
            return {'ok': True, 'action': 'current', 'message': '已经是最新版本，无需操作'}
        mods.mkdir(parents=True, exist_ok=True)
        backed_up = None
        if target.is_file():
            backup = mods / 'STS2AIAgent.dll.bak'
            shutil.copy2(target, backup)
            backed_up = str(backup)
        # 复制/校验完成才替换原 DLL；失败不会留下半截目标文件。
        tmp = mods / 'STS2AIAgent.dll.tmp'
        try:
            shutil.copy2(build, tmp)
            if sha256(tmp) != sha256(build):
                raise OSError('DLL 复制校验失败')
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
        return {'ok': True, 'action': 'installed', 'message': '已更新 Mod' if backed_up else '已安装 Mod',
                'backup': backed_up, 'missing_static': [], 'sha256': sha256(target)[:16]}
    except (OSError, ValueError) as exc:
        return {'ok': False, 'action': 'none', 'message': f'安装失败：{exc}'}

"""STS2 Mod 工具：install 保持仅更新 DLL，full_install 显式安装构建三件套。

不猜插件所在目录，不下载资源，不启动游戏；覆盖前备份，游戏运行或
进程检测失败时拒绝写入。旧 install 仍要求 PCK/清单已安装完整。
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile

GAME_PROCESS = 'SlayTheSpire2'
STATIC_FILES = ('STS2AIAgent.pck', 'mod_manifest.json')
_FULL_FILES = ('STS2AIAgent.dll', 'STS2AIAgent.pck', 'mod_id.json')
_PCK_MAGIC = b'GDPC'
_PCK_MAX_FILES = 4096
_PCK_MAX_ENTRY = 16 * 1024 * 1024
_PCK_MAX_PATH = 4096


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


def _full_boundary(root, path):
    """Full installs reject links/junctions at every managed path component."""
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f'路径越过安装边界：{path}')
    current = root
    for part in path.relative_to(root).parts:
        current = current / part
        if current.is_symlink() or getattr(current, 'is_junction', lambda: False)():
            raise ValueError(f'链接越过安装边界：{current}')


def _full_json(path, label='清单'):
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as exc:
        raise ValueError(f'{label}无法读取：{path}：{exc}') from exc
    if (not isinstance(data, dict) or data.get('id') != 'STS2AIAgent'
            or not isinstance(data.get('version'), str)
            or not re.fullmatch(r'\d+\.\d+\.\d+(?:-[\w.]+)?', data['version'])):
        raise ValueError(f'{label}的 STS2AIAgent id/version 无效：{path}')
    return data


def _pck_manifest(path):
    """Read bounded native Godot V2/V3 indexes; never execute or extract a pack.

    Layout: godotengine/godot 4.5 core/io/{file_access_pack,pck_packer}.cpp.
    Encrypted/sparse/removal packs are not outputs of this project's builder.
    """
    with path.open('rb') as stream:
        size = path.stat().st_size
        def read(count):
            value = stream.read(count)
            if len(value) != count:
                raise ValueError('PCK 头或目录被截断')
            return value
        def number(fmt):
            return struct.unpack(fmt, read(struct.calcsize(fmt)))[0]

        if read(4) != _PCK_MAGIC:
            raise ValueError('PCK 文件头不是 GDPC')
        version, major, minor, patch, flags = struct.unpack('<5I', read(20))
        if version not in (2, 3) or major != 4 or flags & ~2 or (version == 3 and not flags & 2):
            raise ValueError('PCK 格式/引擎版本或相对偏移/加密标志不受支持')
        base = number('<Q')
        header_end = 96 if version == 2 else 104
        directory = 96 if version == 2 else number('<Q')
        if not header_end <= base < size or not header_end <= directory <= size - 4:
            raise ValueError('PCK 数据或目录偏移越界')
        # Both have 16 reserved words; only V3 puts its index after data.
        read(64)
        stream.seek(directory)
        count = number('<I')
        if not 1 <= count <= _PCK_MAX_FILES:
            raise ValueError('PCK 目录条目数无效')
        entries = []
        seen = set()
        for _ in range(count):
            length = number('<I')
            if not 1 <= length <= _PCK_MAX_PATH:
                raise ValueError('PCK 目录路径长度无效')
            try:
                name = read(length).rstrip(b'\0').decode('utf-8')
            except UnicodeError as exc:
                raise ValueError('PCK 路径编码无效') from exc
            name = name.removeprefix('res://')
            offset, entry_size = struct.unpack('<QQ', read(16))
            digest, entry_flags = read(16), number('<I')
            start = base + offset
            if (not name or name in seen or '\0' in name or '\\' in name or name.startswith('/')
                    or any(part in ('', '.', '..') for part in name.split('/'))
                    or entry_flags or entry_size > _PCK_MAX_ENTRY
                    or start < base or start + entry_size > size):
                raise ValueError('PCK 目录条目无效或越界')
            seen.add(name)
            entries.append((name, start, entry_size, digest))
        directory_end = stream.tell()
        manifests = []
        spans = []
        for name, start, entry_size, digest in entries:
            end = start + entry_size
            if start < header_end or (start < directory_end and end > directory):
                raise ValueError('PCK 数据与头/目录重叠')
            if any(start < old_end and end > old_start for old_start, old_end in spans):
                raise ValueError('PCK 数据条目重叠')
            spans.append((start, end))
            stream.seek(start)
            payload = read(entry_size)
            if hashlib.md5(payload).digest() != digest:
                raise ValueError(f'PCK 内容校验失败：{name}')
            if name == 'mod_manifest.json':
                try:
                    manifests.append(json.loads(payload.decode('utf-8-sig')))
                except (UnicodeError, ValueError) as exc:
                    raise ValueError('PCK 内部清单 JSON 无效') from exc
        if len(manifests) != 1 or not isinstance(manifests[0], dict):
            raise ValueError('PCK 缺少唯一的 res://mod_manifest.json 清单')
        return manifests[0]


def _full_package(paths):
    root = paths.host_root
    agent = root / 'STS2-Agent-dafeiyu'
    package = agent / 'build/mods/STS2AIAgent'
    build = _build_dll(paths)
    source_manifest = agent / 'STS2AIAgent/mod_manifest.json'
    source_id = agent / 'STS2AIAgent/mod_id.json'
    required = [package / name for name in _FULL_FILES] + [build, source_manifest, source_id]
    for path in required:
        _full_boundary(root, path)
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        return package, None, None, missing
    hashes = {name: sha256(package / name) for name in _FULL_FILES}
    manifest = _full_json(source_manifest)
    mod_id = _full_json(package / 'mod_id.json')
    if (mod_id != _full_json(source_id) or manifest.get('pck_name') != 'STS2AIAgent'
            or manifest['version'] != mod_id['version']
            or any(manifest.get(key) != value for key, value in mod_id.items())
            or _pck_manifest(package / 'STS2AIAgent.pck') != manifest):
        raise ValueError('完整包清单 id/version 或宿主构建清单不一致')
    if hashes['STS2AIAgent.dll'] != sha256(build):
        raise ValueError('完整包 DLL 与宿主 Release 构建不一致')
    if any(sha256(package / name) != digest for name, digest in hashes.items()):
        raise ValueError('完整包在清单校验期间变化，拒绝混合构建')
    return package, mod_id['version'], hashes, []


def _full_target_state(game, mods):
    """Validate all managed targets and capture hashes with explicit ownership."""
    _full_boundary(game, mods)
    targets = {name: mods / name for name in _FULL_FILES}
    for target in targets.values():
        _full_boundary(game, target)
        if target.exists() and not target.is_file():
            raise ValueError(f'目标不是普通文件：{target}')

    owner = targets['mod_id.json']
    if owner.exists():
        _full_json(owner, '已有 mod_id.json 归属')
    elif any(targets[name].exists() for name in ('STS2AIAgent.dll', 'STS2AIAgent.pck')):
        raise ValueError('已有 STS2AIAgent 资源缺少可确认归属的 mod_id.json')
    return {name: sha256(path) if path.is_file() else None for name, path in targets.items()}


def _full_cleanup(game, mods, path):
    """Delete a transaction directory only while it still resolves inside this game's mods.

    A failure path may run after `mods` was renamed and replaced with a junction elsewhere; rmtree
    follows it and would delete unrelated files outside the game. Re-check every component first and
    refuse rather than clean up something we can no longer prove is ours.
    """
    _full_boundary(game, mods)
    _full_boundary(game, path)
    root = mods.resolve()
    resolved = path.resolve()
    if resolved == root or not resolved.is_relative_to(root):
        raise ValueError(f'事务目录不在 mods 内，拒绝清理：{path}')
    shutil.rmtree(path)


def _full_game(paths):
    # Unlike legacy install, an unreadable/invalid saved configuration is not
    # equivalent to an absent configuration and must not select a fallback game.
    try:
        data = json.loads(paths.settings_path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        data = {}
    except (OSError, ValueError) as exc:
        raise ValueError(f'启动器配置无法读取：{paths.settings_path}：{exc}') from exc
    entries = data.get('paths', {}) if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        raise ValueError(f'启动器配置 paths 必须是对象：{paths.settings_path}')
    if 'game' in entries:
        value = entries['game']
        if not isinstance(value, str) or not value.strip() or '\0' in value:
            raise ValueError(f'启动器配置 paths.game 无效：{paths.settings_path}')
    game = find_game_dir(paths=paths)
    if game is None:
        raise ValueError(f'未找到游戏目录，请检查配置 {paths.settings_path} 的 paths.game')
    return game


def full_install(*, paths=None) -> dict:
    """Opt-in first install / companion-resource update from the host build only.

    Per-file replacements are atomic, not a crash-atomic multi-file operation.
    Caught commit failures roll back; failed recovery retains verified backups.
    """
    paths = _paths(paths)
    if paths.host_root is None or paths.settings_path is None:
        return {'ok': False, 'action': 'none', 'message': '未配置宿主路径：需要 host_root 和 settings_path'}
    work = None
    changed = []
    previous = {}
    created_mods = False
    try:
        game = _full_game(paths)
        mods = game / 'mods'
        _full_target_state(game, mods)
        package, version, hashes, missing = _full_package(paths)
        if missing:
            return {'ok': False, 'action': 'none', 'message': '缺少完整构建资源：' + ', '.join(missing),
                    'missing_files': missing}
        if game_running():
            raise ValueError('游戏正在运行或进程检测失败，先完全退出再安装')
        # The probe can take seconds, and a target can disappear or be replaced while it runs.
        # Re-run the whole ownership/orphan check rather than re-reading only an owner that may
        # now be gone: deleting mod_id.json mid-probe used to leave the DLL/PCK looking owned.
        previous = _full_target_state(game, mods)
        if previous == hashes:
            return {'ok': True, 'action': 'current', 'message': '完整 Mod 三件套已经一致，无需操作',
                    'version': version, 'backup': None, 'sha256': hashes}
        created_mods = not mods.exists()
        mods.mkdir(exist_ok=True)
        _full_boundary(game, mods)
        try:
            work = Path(tempfile.mkdtemp(prefix='.sts2-full-', dir=mods))
        except (OSError, ValueError):
            if created_mods:
                mods.rmdir()
            raise
        _full_boundary(game, work)
        stage, backup = work / 'stage', work / 'backup'
        _full_boundary(game, stage)
        _full_boundary(game, backup)
        stage.mkdir()
        backup.mkdir()
        for name in _FULL_FILES:
            source = package / name
            destination = stage / name
            _full_boundary(paths.host_root, source)
            _full_boundary(game, destination)
            shutil.copy2(source, destination)
            _full_boundary(paths.host_root, source)
            if sha256(source) != hashes[name] or sha256(destination) != hashes[name]:
                raise OSError(f'完整包暂存 SHA-256 校验失败：{name}')
        # Finish and verify every backup before touching the first destination.
        for name, digest in previous.items():
            if digest is not None:
                source, destination = mods / name, backup / name
                _full_boundary(game, source)
                _full_boundary(game, destination)
                shutil.copy2(source, destination)
                if sha256(destination) != digest:
                    raise OSError(f'完整包备份 SHA-256 校验失败：{name}')
        if game_running():
            raise ValueError('游戏在暂存期间启动或进程检测失败，拒绝替换')
        for name in _FULL_FILES:
            _full_boundary(game, mods / name)
            _full_boundary(mods, stage / name)
            actual = sha256(mods / name) if (mods / name).is_file() else None
            if actual != previous[name] or sha256(stage / name) != hashes[name]:
                raise ValueError(f'目标或暂存资源在安装期间变化，校验失败：{name}')
        for name in _FULL_FILES:
            _full_boundary(game, mods / name)
            os.replace(stage / name, mods / name)
            changed.append(name)
        if any(sha256(mods / name) != digest for name, digest in hashes.items()):
            raise OSError('完整包目标 SHA-256 校验失败')
        _full_cleanup(game, mods, stage)
        kept = str(backup) if any(value is not None for value in previous.values()) else None
        if kept is None:
            _full_cleanup(game, mods, work)
        return {'ok': True, 'action': 'full_installed', 'message': '已安装完整 Mod 三件套',
                'version': version, 'backup': kept, 'sha256': hashes}
    except (OSError, ValueError) as exc:
        recovery_errors = []
        for name in reversed(changed):
            try:
                _full_boundary(game, mods / name)
                if previous[name] is None:
                    (mods / name).unlink(missing_ok=True)
                else:
                    saved = work / 'backup' / name
                    _full_boundary(mods, saved)
                    if sha256(saved) != previous[name]:
                        raise OSError(f'恢复备份校验失败：{name}')
                    os.replace(saved, mods / name)
            except (OSError, ValueError) as restore_exc:
                recovery_errors.append(f'{name}：{restore_exc}')
        if work is not None and not recovery_errors:
            try:
                _full_cleanup(game, mods, work)
                if created_mods:
                    mods.rmdir()
            except (OSError, ValueError) as cleanup_exc:
                recovery_errors.append(str(cleanup_exc))
        result = {'ok': False, 'action': 'none', 'message': f'完整安装失败：{exc}'}
        if recovery_errors:
            result.update(rollback_failed=True, recovery_dir=str(work),
                          message=result['message'] + '；回滚/清理失败：' + '; '.join(recovery_errors))
        return result

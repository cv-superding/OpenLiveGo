"""插件市场：内置/远程插件清单、安装、启停、卸载。

插件放在项目根 plugins/：
  builtin/            随仓库提供的插件源码（只读目录）
  installed/          用户安装后的插件副本（不进 git）
  catalog.json        内置插件索引
  state.json          启用状态（不进 git）
  remote_catalog.json 用户拉取的远程插件索引（不进 git）

插件清单 plugin.json 的最小字段：
  {id, name, version, author, description, type, entry|file, tags}
type:
  python  -> entry 指向 .py，由 host/plugins.py 加载钩子
  persona -> file 指向 .md，启用后追加到角色卡提示词
  game    -> entry 指向 .py，暴露 create_game(ctx)，由核心加载游戏适配器

远程插件：remote_catalog.json 里的条目带 download（zip）和可选 sha256；
安装时会解压、校验清单、拒绝路径穿越。插件以本机权限运行，界面必须让
用户确认来源后再装。
"""
from __future__ import annotations

import hashlib
from functools import wraps
import threading
import json
import os
import re
import shutil
import stat
import tempfile
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path

from . import plugin_data, plugin_icons

PROJECT = Path(__file__).resolve().parents[2]
PLUGINS = PROJECT / 'plugins'
BUILTIN = PLUGINS / 'builtin'
INSTALLED = PLUGINS / 'installed'
CATALOG = PLUGINS / 'catalog.json'
REMOTE = PLUGINS / 'remote_catalog.json'
STATE = PLUGINS / 'state.json'
TYPES = ('python', 'persona', 'game', *plugin_data.DATA_TYPES)
ID_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,63}$')
MAX_CATALOG_BYTES = 2_000_000
MAX_PLUGIN_BYTES = 20_000_000
# 解压后累计上限：单个文件都不大、但成千上万个小文件也能撑爆磁盘（zip 炸弹）。
MAX_PLUGIN_TOTAL_BYTES = 60_000_000
MAX_BACKUP_VERSIONS = 5
PERMISSIONS = ('speak', 'memory', 'status')
PLUGIN_API_VERSION = 1
BROKEN_PLUGIN_ERROR = '插件清单损坏或入口文件缺失'
_LOCK = threading.RLock()


def _locked(function):
    @wraps(function)
    def synchronized(*args, **kwargs):
        with _LOCK:
            return function(*args, **kwargs)
    return synchronized


def compatibility(manifest: dict) -> dict:
    """Keep unsupported manifests visible, but never install or load them."""
    version = manifest.get('apiVersion', PLUGIN_API_VERSION)
    supported = type(version) is int and version == PLUGIN_API_VERSION
    return {'compatible': supported, 'compatibilityReason': '' if supported else
            f'不支持 apiVersion={version!r}；当前支持 {PLUGIN_API_VERSION}'}


def compatibility_reason(manifest: dict) -> str:
    return compatibility(manifest)['compatibilityReason']


def consumer(manifest: dict) -> str:
    return 'launcher' if manifest.get('type') in plugin_data.DATA_TYPES else 'host'


def _effect(manifest: dict) -> str:
    return '可在启动器中使用' if consumer(manifest) == 'launcher' else '重启主播程序后生效'


def _result(ok: bool, message: str, **extra) -> dict:
    restart = extra.get('type') not in plugin_data.DATA_TYPES
    return {'ok': ok, 'message': message, 'restartRequired': restart, **extra}


def _local_path() -> Path:
    # Derive from PLUGINS so isolated tests never touch the real configuration.
    return PLUGINS / 'local_catalog.json'


def _source_catalog() -> tuple[str, dict]:
    local = _read_json(_local_path(), {})
    if isinstance(local, dict) and local.get('source'):
        return 'local', local
    remote = _remote_catalog()
    return ('remote', remote) if remote.get('source') else ('builtin', {})


def _backup_root() -> Path:
    return PLUGINS / '.backup'


def _version_key(version: str) -> tuple:
    parts = re.findall(r'\d+', str(version or ''))
    return tuple(int(p) for p in parts[:4]) or (0,)


def _newer(candidate: str, current: str) -> bool:
    return _version_key(candidate) > _version_key(current)


def _safe_version(version: str) -> str:
    return re.sub(r'[^0-9A-Za-z._-]', '_', str(version or 'unknown'))[:40] or 'unknown'


def _read_json(path: Path, fallback):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data
    except (OSError, ValueError, UnicodeError, RecursionError):
        return fallback


@_locked
def _write_json(path: Path, data) -> bool:
    tmp = path.with_name(f'{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tmp.open('x', encoding='utf-8') as output:
            output.write(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
            output.flush()
            os.fsync(output.fileno())
        os.replace(tmp, path)
        return True
    except OSError:
        return False
    finally:
        tmp.unlink(missing_ok=True)


def _safe_id(plugin_id: str) -> str:
    plugin_id = str(plugin_id or '')
    if not ID_RE.match(plugin_id):
        raise ValueError('插件 ID 不合法')
    return plugin_id


def _safe_relative(base: Path, value: str) -> Path:
    path = (base / value).resolve()
    if not path.is_relative_to(base.resolve()):
        raise ValueError('插件文件路径越界')
    return path


def read_manifest(folder: Path) -> dict | None:
    folder = Path(folder)
    data = _read_json(folder / 'plugin.json', None)
    if not isinstance(data, dict):
        return None
    plugin_id = str(data.get('id') or '')
    if not ID_RE.match(plugin_id):
        return None
    kind = str(data.get('type') or '')
    if kind not in TYPES:
        return None
    if data.get('tags') is not None and not isinstance(data['tags'], list):
        return None
    manifest = {
        'id': plugin_id,
        'name': str(data.get('name') or plugin_id)[:80],
        'version': str(data.get('version') or '0.0.0')[:40],
        'author': str(data.get('author') or '未知作者')[:80],
        'description': str(data.get('description') or '')[:500],
        'type': kind,
        'apiVersion': data.get('apiVersion', PLUGIN_API_VERSION),
        'tags': [str(x)[:24] for x in (data.get('tags') or []) if isinstance(x, str)][:8],
        'homepage': str(data.get('homepage') or '')[:500],
        'repository': str(data.get('repository') or '')[:500],
        'license': str(data.get('license') or '')[:80],
        'readmeFile': str(data.get('readmeFile') or 'README.md')[:80],
        'entry': str(data.get('entry') or ''),
        'file': str(data.get('file') or ''),
        'game': data.get('game') if isinstance(data.get('game'), dict) else {},
    }
    # 只有显式声明 permissions 的插件才进能力门控；未声明的老插件按本机可信代码放行。
    if isinstance(data.get('permissions'), list):
        manifest['permissions'] = [str(x)[:24] for x in data['permissions'] if isinstance(x, str)][:16]
    # 插件额外 Python 依赖：基础环境不装这些，装/配插件环境时才增量补装。
    if isinstance(data.get('requirements'), list):
        manifest['requirements'] = [str(x)[:120] for x in data['requirements'] if isinstance(x, str)][:20]
    try:
        target = _safe_relative(folder, manifest['entry'] if kind in ('python', 'game') else manifest['file'])
        if not target.is_file():
            return None
        if kind in plugin_data.DATA_TYPES:
            plugin_data.read_payload(folder, data)
    except (ValueError, OSError):
        return None
    manifest['icon'] = plugin_icons.icon_name(data.get('icon'))
    manifest['icon_data'] = plugin_icons.read_icon(folder, manifest['icon'])
    return manifest


def _installed_revision(folder: Path) -> str:
    try:
        with _safe_relative(folder, '.install-generation').open('r', encoding='ascii') as source:
            return source.read(64)
    except (OSError, ValueError, UnicodeError):
        return ''


def _installed_record(folder: Path, enabled: bool) -> dict:
    """Filesystem presence is installation truth; a broken package is never loadable.

    Keep a non-executable manifest dictionary for older launcher consumers that
    call .get() unconditionally. Candidate metadata is never used to repair it.
    """
    manifest = read_manifest(folder)
    broken = not manifest or manifest['id'] != folder.name
    if broken:
        raw = _read_json(folder / 'plugin.json', {})
        raw = raw if isinstance(raw, dict) else {}
        revision = _installed_revision(folder)
        stored_type, separator, token = revision.partition(':')
        stored_type = (stored_type if separator and stored_type in TYPES
                       and re.fullmatch(r'[0-9a-f]{32}', token) else '')
        kind = raw.get('type') if isinstance(raw.get('type'), str) and raw['type'] in TYPES else stored_type
        metadata = {key: raw[key][:500] if isinstance(raw.get(key), str) else ''
                    for key in ('version', 'entry', 'file')}
        metadata.update(type=kind, apiVersion=raw.get('apiVersion', PLUGIN_API_VERSION) if raw else None)
        manifest = {'id': folder.name, 'name': folder.name, 'version': metadata['version'],
                    'type': kind, 'apiVersion': 0, 'entry': '', 'file': '',
                    'icon': '', 'icon_data': ''}
    else:
        metadata = manifest
    return {'id': folder.name, 'path': str(folder), 'manifest': manifest,
            'metadata': metadata, 'enabled': bool(enabled), 'broken': broken,
            'error': BROKEN_PLUGIN_ERROR if broken else ''}


def _state() -> dict:
    data = _read_json(STATE, {})
    if not isinstance(data, dict):
        return {}
    return {k: bool(v) for k, v in data.items() if ID_RE.match(str(k))}


def _in_installed(plugin_id: str) -> Path:
    target = (INSTALLED / _safe_id(plugin_id)).resolve()
    if not target.is_relative_to(INSTALLED.resolve()):
        raise ValueError('插件路径不合法')
    return target


def _catalog_file() -> list:
    data = _read_json(CATALOG, {})
    items = data.get('plugins') if isinstance(data, dict) else data
    return items if isinstance(items, list) else []


def _remote_catalog() -> dict:
    data = _read_json(REMOTE, {})
    return data if isinstance(data, dict) else {}


def _entry_from_builtin(item: dict) -> dict | None:
    plugin_id = str(item.get('id') or '')
    if not ID_RE.match(plugin_id):
        return None
    folder = BUILTIN / plugin_id
    manifest = read_manifest(folder)
    if not manifest:
        return None
    return {**manifest, 'source': 'builtin', 'builtin': True, 'folder': str(folder)}


def _entry_from_remote(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    plugin_id = str(item.get('id') or '')
    if not ID_RE.match(plugin_id):
        return None
    kind = str(item.get('type') or '')
    if kind not in TYPES:
        return None
    download = str(item.get('download') or '').strip()
    if not download.startswith(('https://', 'http://')):
        return None
    return {
        'id': plugin_id,
        'name': str(item.get('name') or plugin_id)[:80],
        'version': str(item.get('version') or '0.0.0')[:40],
        'author': str(item.get('author') or '未知作者')[:80],
        'description': str(item.get('description') or '')[:500],
        'type': kind,
        'apiVersion': item.get('apiVersion', PLUGIN_API_VERSION),
        'icon': plugin_icons.icon_name(item.get('icon')),
        'icon_data': (plugin_icons.validate_icon_data(item.get('icon_data'))
                      if plugin_icons.icon_name(item.get('icon')) else ''),
        'tags': [str(x)[:24] for x in (item.get('tags') or []) if isinstance(x, str)][:8],
        'homepage': str(item.get('homepage') or '')[:500],
        'repository': str(item.get('repository') or '')[:500],
        'license': str(item.get('license') or '')[:80],
        'readme': str(item.get('readme') or '')[:120000],
        'game': item.get('game') if isinstance(item.get('game'), dict) else {},
        'permissions': [str(x)[:24] for x in (item.get('permissions') or []) if isinstance(x, str)][:16],
        'requirements': [str(x)[:120] for x in (item.get('requirements') or []) if isinstance(x, str)][:20],
        'source': 'remote',
        'builtin': False,
        'download': download,
        'sha256': str(item.get('sha256') or '').strip().lower(),
    }


def _local_package(folder: Path, package: str) -> Path:
    name = str(package or '').replace('\\', '/')
    if (not name or name.startswith('/') or '..' in Path(name).parts
            or re.match(r'^[A-Za-z]:', name) or urllib.parse.urlsplit(name).scheme
            or ':' in name):
        raise ValueError('本地插件 package 必须是所选目录内的相对路径')
    path = _safe_relative(folder, name)
    if not path.is_file():
        raise ValueError('本地插件包不存在，请重新选择或刷新本地目录；不会回退网络下载')
    return path


def _entry_from_local(item: dict, folder: Path, validate: bool = False) -> dict | None:
    if not isinstance(item, dict):
        raise ValueError('本地插件条目必须是对象')
    # Share display field normalization, never turn a local path into a download URL.
    entry = _entry_from_remote({**item, 'download': 'https://local.invalid/unused'})
    if not entry:
        raise ValueError('本地插件清单 ID 或 type 不合法')
    digest = str(item.get('sha256') or '').strip().lower()
    if not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise ValueError('本地插件必须提供有效 sha256')
    package = str(item.get('package') or '')
    if validate:
        _local_package(folder, package)
    entry.pop('download', None)
    entry.update(source='local', package=package, sha256=digest)
    return entry


def _readme_text(folder: Path, filename: str = 'README.md') -> str:
    try:
        name = Path(str(filename or 'README.md')).name
        path = (folder / name).resolve()
        if not path.is_relative_to(folder.resolve()) or not path.is_file():
            return ''
        return path.read_text(encoding='utf-8-sig')[:120000]
    except (OSError, ValueError):
        return ''


@_locked
def catalog(include_remote: bool = True) -> dict:
    state = _state()
    merged = {}
    source_kind, source = _source_catalog()
    for item in _catalog_file():
        if not isinstance(item, dict):
            continue
        entry = _entry_from_builtin(item) if item.get('builtin') is True else _entry_from_remote(item)
        if entry:
            merged[entry['id']] = entry
    if include_remote:
        for item in source.get('items') or []:
            try:
                entry = (_entry_from_local(item, Path(source['source'])) if source_kind == 'local'
                         else _entry_from_remote(item))
            except (ValueError, OSError):
                continue
            if entry:
                merged[entry['id']] = entry
    actual = {item['id']: item for item in installed_plugins()}
    for plugin_id, installed in actual.items():
        if plugin_id not in merged:
            merged[plugin_id] = {**installed['manifest'], 'source': 'local', 'builtin': False,
                                 'installedOnly': True}
    items = []
    for plugin_id, candidate in merged.items():
        entry = dict(candidate)
        installed = actual.get(plugin_id)
        broken = bool(installed and installed.get('broken'))
        metadata = installed.get('metadata', installed['manifest']) if installed else {}
        manifest = installed['manifest'] if installed and not broken else None
        if installed:
            # Installed metadata stays authoritative; only the display icon can fall back.
            display_icon = installed['manifest']
            if manifest and not manifest.get('icon_data') and not compatibility_reason(manifest):
                raw = _read_json(Path(installed['path']) / 'plugin.json', None)
                # Only an absent declaration is legacy, not an explicitly invalid icon.
                if isinstance(raw, dict) and 'icon' not in raw:
                    builtin = read_manifest(BUILTIN / plugin_id)
                    if (builtin and builtin['id'] == plugin_id
                            and builtin['type'] == manifest['type']
                            and not compatibility_reason(builtin) and builtin.get('icon_data')):
                        display_icon = builtin
            entry.update(icon=display_icon.get('icon', ''),
                         icon_data=display_icon.get('icon_data', ''))
        entry.update(compatibility(entry))
        installed_compat = (compatibility(manifest) if manifest else
                            {'compatible': False, 'compatibilityReason': BROKEN_PLUGIN_ERROR if broken else ''})
        entry.update(consumer=consumer(installed['manifest'] if installed else entry),
                     installed=installed is not None, enabled=bool(installed and state.get(plugin_id)),
                     installedManifest=manifest, installedType=metadata.get('type', ''),
                     installedGame=manifest.get('game', {}) if manifest else {},
                     installedApiVersion=metadata.get('apiVersion') if installed else None,
                     installedCompatible=installed_compat['compatible'],
                     installedCompatibilityReason=installed_compat['compatibilityReason'],
                     installedVersion=metadata.get('version', ''),
                     installedBroken=broken, installedError=BROKEN_PLUGIN_ERROR if broken else '',
                     installedStatus='broken' if broken else 'installed' if installed else 'not-installed',
                     broken=broken, error=BROKEN_PLUGIN_ERROR if broken else '')
        entry['updateAvailable'] = bool(installed and not entry.get('installedOnly') and
                                        _newer(entry['version'], metadata.get('version', '')))
        # Candidate metadata stays candidate metadata; actual permissions live in installedManifest.
        entry.setdefault('permissions', [])
        entry.setdefault('requirements', [])
        entry['rollbackAvailable'] = bool(installed and _backup_versions(plugin_id))
        folder = Path(installed['path']) if installed else Path(entry['folder']) if entry.get('folder') else None
        if folder and not entry.get('readme'):
            entry['readme'] = _readme_text(folder, (manifest or entry).get('readmeFile'))
        entry.pop('folder', None)
        items.append(entry)
    return {'ok': True, 'items': items, 'sourceKind': source_kind,
            'localSource': source.get('source', '') if source_kind == 'local' else '',
            'remoteSource': source.get('source', '') if source_kind == 'remote' else ''}


@_locked
def set_enabled(plugin_id: str, enabled: bool) -> dict:
    plugin_id = _safe_id(plugin_id)
    folder = _in_installed(plugin_id)
    if not folder.is_dir():
        return _result(False, '插件还没安装')
    record = _installed_record(folder, False)
    manifest = record['manifest']
    if enabled and record['broken']:
        return _result(False, BROKEN_PLUGIN_ERROR, type=manifest.get('type'))
    if enabled and compatibility_reason(manifest):
        return _result(False, compatibility_reason(manifest))
    data = _state()
    data[plugin_id] = bool(enabled)
    if not _write_json(STATE, data):
        return _result(False, '保存插件状态失败')
    message = ('已启用，' + _effect(manifest)) if enabled else ('已禁用' if consumer(manifest) == 'launcher'
                                                             else '已禁用，重启主播程序后生效')
    return _result(True, message, type=manifest['type'])


def _extract_zip(data: bytes, dest: Path) -> Path:
    archive = dest / 'download.zip'
    archive.write_bytes(data)
    extract = dest / 'extract'
    extract.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zf:
        total = 0
        for member in zf.infolist():
            name = member.filename.replace('\\', '/')
            if name.startswith('/') or '..' in Path(name).parts or re.match(r'^[A-Za-z]:', name):
                raise ValueError('插件压缩包包含越界路径')
            if stat.S_ISLNK(member.external_attr >> 16):
                raise ValueError('插件压缩包包含符号链接')
            if member.file_size > MAX_PLUGIN_BYTES:
                raise ValueError('插件压缩包解压后过大')
            total += member.file_size
            if total > MAX_PLUGIN_TOTAL_BYTES:
                raise ValueError('插件压缩包解压后总量过大')
        zf.extractall(extract)
    if read_manifest(extract):
        return extract
    children = [p for p in extract.iterdir() if p.is_dir()]
    if len(children) == 1 and read_manifest(children[0]):
        return children[0]
    # 有些 zip 会多一层目录，找第一个含 plugin.json 的子目录
    for child in children:
        if read_manifest(child):
            return child
    raise ValueError('压缩包里没有 plugin.json')


def _download(url: str, opener=None, limit: int = MAX_PLUGIN_BYTES) -> bytes:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ('https', 'http'):
        raise ValueError('插件下载地址必须是 https/http')
    if parsed.scheme == 'http' and parsed.hostname not in ('127.0.0.1', 'localhost', '::1'):
        raise ValueError('远程插件只允许 https（本机调试除外）')
    request = urllib.request.Request(url, headers={'User-Agent': 'DaFeiYu-Plugin-Market/1.0'})
    if opener is None:
        opener = urllib.request.build_opener()
    with opener.open(request, timeout=30) as response:
        if response.status != 200:
            raise ValueError(f'下载失败：HTTP {response.status}')
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError('插件包超过 20MB')
    return data


def _validate_candidate(manifest: dict | None, item: dict) -> dict:
    if not manifest:
        raise ValueError('插件清单不合法')
    for field in ('id', 'version', 'type', 'apiVersion'):
        if manifest.get(field) != item.get(field):
            raise ValueError(f'插件清单 {field} 与市场候选不匹配')
    if manifest.get('game', {}).get('kind') != item.get('game', {}).get('kind'):
        raise ValueError('插件清单 game.kind 与市场候选不匹配')
    reason = compatibility_reason(manifest)
    if reason:
        raise ValueError(reason)
    return manifest


def _switch_staged(source: Path, target: Path, temp: Path):
    """Only rename complete directories on the installed volume; never copy into target."""
    # A staged revision survives rename and cannot be changed by Python's import cache.
    revision_file = _safe_relative(source, '.install-generation')
    manifest = read_manifest(source)
    revision_file.write_text(f'{manifest["type"]}:{uuid.uuid4().hex}' if manifest else uuid.uuid4().hex,
                             encoding='ascii')
    previous = temp / 'previous'
    if target.exists():
        os.replace(target, previous)
    try:
        os.replace(source, target)
    except OSError as switch_error:
        if previous.exists():
            try:
                os.replace(previous, target)
            except OSError as restore_error:
                # Keep this directory when even restoration is blocked (e.g. antivirus).
                raise OSError(f'切换失败：{switch_error}；恢复失败：{restore_error}；旧版保留在 {previous}') from restore_error
        raise


@_locked
def install(plugin_id: str, force: bool = False, opener=None) -> dict:
    plugin_id = _safe_id(plugin_id)
    info = catalog(include_remote=True)
    item = next((x for x in info['items'] if x['id'] == plugin_id), None)
    if item is None:
        return _result(False, '插件不在当前市场源里')
    target = _in_installed(plugin_id)
    if target.exists() and not force:
        return _result(False, '插件已经安装；需要覆盖请点「更新」')
    if compatibility_reason(item):
        return _result(False, compatibility_reason(item))
    if item.get('installedOnly'):
        return _result(False, '该插件仅在本地安装，没有可用下载包；请刷新提供该插件的市场源')
    temp = None
    committed = False
    had_target = target.exists()
    try:
        INSTALLED.mkdir(parents=True, exist_ok=True)
        temp = Path(tempfile.mkdtemp(prefix='.install-', dir=INSTALLED))
        if item.get('builtin'):
            shutil.copytree(BUILTIN / plugin_id, temp / 'plugin', ignore=plugin_icons.ignore_linked_icon)
            source_dir = temp / 'plugin'
        else:
            if item.get('source') == 'local':
                package = _local_package(Path(info['localSource']), item.get('package'))
                with package.open('rb') as source:
                    data = source.read(MAX_PLUGIN_BYTES + 1)
                if len(data) > MAX_PLUGIN_BYTES:
                    raise ValueError('插件包超过 20MB')
            elif item.get('download'):
                data = _download(item['download'], opener=opener)
            else:
                return _result(False, '当前插件没有可用下载包')
            if item.get('sha256') and hashlib.sha256(data).hexdigest() != item['sha256']:
                return _result(False, '插件包校验失败（sha256 不一致）')
            source_dir = _extract_zip(data, temp)
        manifest = _validate_candidate(read_manifest(source_dir), item)
        _backup_current(target, plugin_id)
        _switch_staged(source_dir, target, temp)
        committed = True
        state = _state()
        state[plugin_id] = state.get(plugin_id, False) if had_target else state.get(plugin_id, True)
        if not _write_json(STATE, state):
            return _result(False, '插件文件已安装，但保存插件状态失败；请重试启用',
                           partial=True, version=manifest['version'], type=manifest['type'])
        _prune_backups(plugin_id)
        return _result(True, '已安装并启用，' + _effect(manifest) if state[plugin_id] else
                       '已安装，保持禁用状态' + ('' if consumer(manifest) == 'launcher' else '，重启主播程序后生效'),
                       version=manifest['version'], type=manifest['type'])
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        return _result(False, str(exc), **({'partial': True} if committed else {}))
    finally:
        if temp is not None and (committed or not (temp / 'previous').exists()):
            shutil.rmtree(temp, ignore_errors=True)


@_locked
def uninstall(plugin_id: str) -> dict:
    plugin_id = _safe_id(plugin_id)
    target = _in_installed(plugin_id)
    if not target.exists():
        return _result(False, '插件还没安装')
    manifest = _installed_record(target, False)['manifest']
    try:
        shutil.rmtree(target)
    except OSError as exc:
        return _result(False, f'删除失败：{exc}')
    state = _state()
    state.pop(plugin_id, None)
    if not _write_json(STATE, state):
        return _result(False, '插件文件已删除，但清理插件状态文件失败；请检查状态文件权限', partial=True)
    return _result(True, '已卸载' if consumer(manifest) == 'launcher' else
                   '已卸载，重启主播程序后生效', type=manifest.get('type'))


def _backup_current(target: Path, plugin_id: str):
    """Prepare a complete backup before switching; pruning belongs after commit."""
    if not target.exists():
        return None
    manifest = read_manifest(target)
    version = _safe_version(manifest['version'] if manifest else 'unknown')
    dest = _backup_root() / plugin_id / version
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix='.backup-', dir=dest.parent))
    try:
        staged = temp / 'plugin'
        shutil.copytree(target, staged, ignore=plugin_icons.ignore_linked_icon)
        if manifest and read_manifest(staged) != manifest:
            raise ValueError('备份插件清单验证失败')
        previous = temp / 'previous'
        if dest.exists():
            os.replace(dest, previous)
        try:
            os.replace(staged, dest)
        except OSError:
            if previous.exists():
                os.replace(previous, dest)
            raise
        return dest
    finally:
        if not (temp / 'previous').exists() or dest.exists():
            shutil.rmtree(temp, ignore_errors=True)


def _backup_versions(plugin_id: str) -> list:
    root = _backup_root() / plugin_id
    if not root.is_dir():
        return []
    return sorted((d.name for d in root.iterdir() if d.is_dir() and not d.name.startswith('.')),
                  key=_version_key)


def _prune_backups(plugin_id: str):
    root = _backup_root() / plugin_id
    if not root.is_dir():
        return
    versions = sorted((d for d in root.iterdir() if d.is_dir() and not d.name.startswith('.')),
                      key=lambda d: _version_key(d.name))
    for old in versions[:-MAX_BACKUP_VERSIONS]:
        shutil.rmtree(old, ignore_errors=True)


def backup_versions(plugin_id: str) -> list:
    return _backup_versions(_safe_id(plugin_id))


def plugin_requirements(plugin_id: str) -> list:
    """插件声明的额外 pip 依赖（增量安装用）。过滤掉 pip 选项，只留包要求字符串。"""
    manifest = read_manifest(_in_installed(_safe_id(plugin_id)))
    raw = manifest.get('requirements') or [] if manifest else []
    return [r.strip() for r in raw if r.strip() and not r.strip().startswith('-')]


@_locked
def rollback(plugin_id: str) -> dict:
    plugin_id = _safe_id(plugin_id)
    target = _in_installed(plugin_id)
    versions = _backup_versions(plugin_id)
    if not versions:
        return _result(False, '没有可回滚的备份')
    source = _backup_root() / plugin_id / versions[-1]
    temp = None
    committed = False
    try:
        manifest = read_manifest(source)
        if not manifest or manifest['id'] != plugin_id:
            raise ValueError('备份插件清单无效或 ID 不匹配')
        if compatibility_reason(manifest):
            raise ValueError(compatibility_reason(manifest))
        INSTALLED.mkdir(parents=True, exist_ok=True)
        temp = Path(tempfile.mkdtemp(prefix='.install-', dir=INSTALLED))
        staged = temp / 'plugin'
        shutil.copytree(source, staged, ignore=plugin_icons.ignore_linked_icon)
        _validate_candidate(read_manifest(staged), manifest)
        _switch_staged(staged, target, temp)
        committed = True
        state = _state()
        state[plugin_id] = state.get(plugin_id, False)
        version = manifest['version']
        if not _write_json(STATE, state):
            return _result(False, f'插件文件已恢复到 {version}，但保存插件状态失败；回滚未完成，请重试',
                           partial=True, version=version)
        _prune_backups(plugin_id)
        return _result(True, f'已回滚到 {version}，' + _effect(manifest), version=version,
                       type=manifest['type'])
    except (OSError, ValueError) as exc:
        return _result(False, f'回滚失败：{exc}', **({'partial': True} if committed else {}))
    finally:
        if temp is not None and (committed or not (temp / 'previous').exists()):
            shutil.rmtree(temp, ignore_errors=True)


@_locked
def ensure_game_plugin(kind: str, force: bool = False) -> str | None:
    """当前 games.json 选中的游戏如果是内置游戏插件，升级后自动安装一次。

    只处理 builtin/ 里的游戏插件；用户自己从远程安装的插件由 PluginManager 直接加载。
    已经安装但被禁用的插件不会强行启用，避免覆盖用户选择。
    """
    kind = str(kind or '').strip()
    migrated = PLUGINS / '.games-migrated'
    if not kind or (migrated.exists() and not force):
        return None
    for folder in (INSTALLED.iterdir() if INSTALLED.is_dir() else []):
        if not folder.is_dir():
            continue
        manifest = read_manifest(folder)
        meta = manifest.get('game') if manifest else None
        if isinstance(meta, dict) and meta.get('kind') == kind:
            try:
                migrated.write_text('game plugins are managed through the plugin market\n', encoding='utf-8')
            except OSError:
                pass
            return manifest['id']
    if not BUILTIN.is_dir():
        return None
    for folder in sorted(BUILTIN.iterdir()):
        if not folder.is_dir():
            continue
        manifest = read_manifest(folder)
        meta = manifest.get('game') if manifest else None
        if not isinstance(meta, dict) or meta.get('kind') != kind:
            continue
        if read_manifest(_in_installed(manifest['id'])):
            try:
                migrated.write_text('game plugins are managed through the plugin market\n', encoding='utf-8')
            except OSError:
                pass
            return manifest['id']
        result = install(manifest['id'])
        if result.get('ok'):
            try:
                migrated.write_text('game plugins are managed through the plugin market\n', encoding='utf-8')
            except OSError:
                pass
            return manifest['id']
        return None
    return None


@_locked
def installed_plugins() -> list[dict]:
    """Installed inventory, including broken packages; never marketplace candidates."""
    state = _state()
    result = []
    if not INSTALLED.is_dir():
        return result
    for folder in sorted(INSTALLED.iterdir()):
        if not folder.is_dir() or not ID_RE.fullmatch(folder.name):
            continue
        result.append(_installed_record(folder, bool(state.get(folder.name))))
    return result


@_locked
def enabled_plugins() -> list[dict]:
    return [{'id': item['id'], 'path': item['path'], 'manifest': item['manifest']}
            for item in installed_plugins() if item['enabled'] and not item.get('broken')
            and not compatibility_reason(item['manifest'])]


@_locked
def runtime_signature() -> str:
    """Stable installed generation/state fingerprint; no remote I/O or plugin file hashing."""
    snapshot = []
    for item in installed_plugins():
        folder = Path(item['path'])
        manifest = item['manifest']
        if consumer(manifest) == 'launcher':
            continue
        generation = []
        observed = item.get('metadata', manifest)
        for filename in ('plugin.json', observed.get('file') if manifest['type'] == 'persona' else observed.get('entry')):
            try:
                if not filename:
                    raise ValueError('No entry')  # Do not fingerprint directory mtimes/import caches.
                metadata = _safe_relative(folder, filename).stat()
                generation.append((metadata.st_mtime_ns, metadata.st_size))
            except (OSError, ValueError):
                generation.append((0, 0))
        revision = _installed_revision(folder)
        runtime_manifest = {key: value for key, value in manifest.items()
                            if key not in ('icon', 'icon_data')}
        snapshot.append({'id': item['id'], 'manifest': runtime_manifest, 'revision': revision,
                         'broken': bool(item.get('broken')),
                         'enabled': item['enabled'], 'generation': generation})
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode('utf-8')).hexdigest()


def _save_source(kind: str, payload: dict) -> bool:
    selected, other = (_local_path(), REMOTE) if kind == 'local' else (REMOTE, _local_path())
    previous = _read_json(selected, None)
    if not _write_json(selected, payload):
        return False
    try:
        other.unlink(missing_ok=True)
        return True
    except OSError:
        if previous is None:
            selected.unlink(missing_ok=True)
        else:
            _write_json(selected, previous)
        return False


@_locked
def refresh_local(folder: str) -> dict:
    """Read only the explicit filesystem catalog; package paths stay relative to it."""
    source = str(folder or '').strip()
    failure = {'sourceKind': 'local', 'localSource': source}
    if not source or '://' in source:
        return {'ok': False, 'message': '请选择本地插件市场目录，不是 URL', **failure}
    try:
        root = Path(source).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ValueError('本地插件源必须是目录')
        catalog_path = _safe_relative(root, 'catalog.json')
        with catalog_path.open('rb') as catalog_file:
            data = catalog_file.read(MAX_CATALOG_BYTES + 1)
        if len(data) > MAX_CATALOG_BYTES:
            raise ValueError('本地 catalog.json 超过 2MB')
        payload = json.loads(data.decode('utf-8-sig'))
        raw_items = payload.get('plugins') if isinstance(payload, dict) else payload
        if not isinstance(raw_items, list):
            raise ValueError('插件源格式不对：需要 plugins 数组')
        if len(raw_items) > 200:
            raise ValueError('本地插件源最多支持 200 个插件')
        items = [_entry_from_local(item, root, validate=True) for item in raw_items]
        if len({item['id'] for item in items}) != len(items):
            raise ValueError('本地插件源包含重复 ID')
        if not _save_source('local', {'source': str(root), 'items': items}):
            return {'ok': False, 'message': '保存本地插件源失败', **failure}
        return {'ok': True, 'message': f'已加载 {len(items)} 个本地插件', 'count': len(items),
                'sourceKind': 'local', 'localSource': str(root)}
    except (OSError, ValueError, UnicodeError) as exc:
        return {'ok': False, 'message': f'读取本地插件源失败：{exc}', **failure}


@_locked
def refresh_remote(url: str, opener=None) -> dict:
    url = str(url or '').strip()
    if not url:
        return {'ok': False, 'message': '先填插件源地址'}
    try:
        data = _download(url, opener=opener, limit=MAX_CATALOG_BYTES)
        payload = json.loads(data.decode('utf-8'))
        raw_items = payload.get('plugins') if isinstance(payload, dict) else payload
        if not isinstance(raw_items, list):
            raise ValueError('插件源格式不对：需要 plugins 数组')
        items = []
        for raw in raw_items[:200]:
            entry = _entry_from_remote(raw)
            if entry:
                items.append(entry)
        if not _save_source('remote', {'source': url, 'items': items,
                                       'updated': str(__import__('time').time())}):
            return {'ok': False, 'message': '保存插件源失败'}
    except (OSError, ValueError, UnicodeError) as exc:
        return {'ok': False, 'message': f'读取插件源失败：{exc}'}
    return {'ok': True, 'message': f'已加载 {len(items)} 个远程插件', 'count': len(items),
            'sourceKind': 'remote', 'remoteSource': url, 'localSource': ''}


@_locked
def clear_remote() -> dict:
    try:
        _local_path().unlink(missing_ok=True)
        REMOTE.unlink(missing_ok=True)
    except OSError as exc:
        return {'ok': False, 'message': str(exc)}
    return {'ok': True, 'message': '已清除外部插件源', 'sourceKind': 'builtin',
            'localSource': '', 'remoteSource': ''}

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

PROJECT = Path(__file__).resolve().parents[2]
PLUGINS = PROJECT / 'plugins'
BUILTIN = PLUGINS / 'builtin'
INSTALLED = PLUGINS / 'installed'
CATALOG = PLUGINS / 'catalog.json'
REMOTE = PLUGINS / 'remote_catalog.json'
STATE = PLUGINS / 'state.json'
TYPES = ('python', 'persona', 'game')
ID_RE = re.compile(r'^[a-z0-9][a-z0-9_-]{0,63}$')
MAX_CATALOG_BYTES = 1_000_000
MAX_PLUGIN_BYTES = 20_000_000
# 解压后累计上限：单个文件都不大、但成千上万个小文件也能撑爆磁盘（zip 炸弹）。
MAX_PLUGIN_TOTAL_BYTES = 60_000_000
MAX_BACKUP_VERSIONS = 5
PERMISSIONS = ('speak', 'memory', 'status')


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
    except (OSError, ValueError):
        return fallback


def _write_json(path: Path, data) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + '.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        os.replace(tmp, path)
        return True
    except OSError:
        return False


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
    manifest = {
        'id': plugin_id,
        'name': str(data.get('name') or plugin_id)[:80],
        'version': str(data.get('version') or '0.0.0')[:40],
        'author': str(data.get('author') or '未知作者')[:80],
        'description': str(data.get('description') or '')[:500],
        'type': kind,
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
    except (ValueError, OSError):
        return None
    return manifest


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


def _readme_text(folder: Path, filename: str = 'README.md') -> str:
    try:
        name = Path(str(filename or 'README.md')).name
        path = (folder / name).resolve()
        if not path.is_relative_to(folder.resolve()) or not path.is_file():
            return ''
        return path.read_text(encoding='utf-8-sig')[:120000]
    except (OSError, ValueError):
        return ''


def catalog(include_remote: bool = True) -> dict:
    state = _state()
    merged = {}
    order = []
    for item in _catalog_file():
        if not isinstance(item, dict):
            continue
        if item.get('builtin') is True:
            entry = _entry_from_builtin(item)
        else:
            entry = _entry_from_remote(item)
        if entry:
            merged[entry['id']] = entry
            order.append(entry['id'])
    if include_remote:
        remote = _remote_catalog()
        for item in remote.get('items') or []:
            entry = _entry_from_remote(item)
            if entry and entry['id'] not in merged:
                merged[entry['id']] = entry
                order.append(entry['id'])
    # 本地手动放进 installed/ 的插件也显示出来
    if INSTALLED.is_dir():
        for folder in sorted(INSTALLED.iterdir()):
            if not folder.is_dir() or folder.name.startswith('.'):
                continue
            manifest = read_manifest(folder)
            if manifest and manifest['id'] not in merged:
                merged[manifest['id']] = {**manifest, 'source': 'local', 'builtin': False,
                                           'folder': str(folder)}
                order.append(manifest['id'])

    items = []
    for plugin_id in order:
        entry = dict(merged[plugin_id])
        folder = _in_installed(plugin_id)
        installed_manifest = read_manifest(folder) if folder.is_dir() else None
        entry['installed'] = bool(installed_manifest)
        entry['enabled'] = bool(installed_manifest and state.get(plugin_id))
        entry['installedVersion'] = installed_manifest['version'] if installed_manifest else ''
        entry['updateAvailable'] = bool(installed_manifest and _newer(entry['version'], installed_manifest['version']))
        perms = (installed_manifest or entry).get('permissions')
        entry['permissions'] = perms if isinstance(perms, list) else []
        reqs = (installed_manifest or entry).get('requirements')
        entry['requirements'] = reqs if isinstance(reqs, list) else []
        entry['rollbackAvailable'] = bool(installed_manifest and _backup_versions(plugin_id))
        builtin_folder = Path(entry['folder']) if entry.get('folder') else None
        if installed_manifest:
            entry['readme'] = _readme_text(folder, installed_manifest.get('readmeFile'))
        elif builtin_folder and not entry.get('readme'):
            entry['readme'] = _readme_text(builtin_folder,
                                           (entry.get('readmeFile') or 'README.md'))
        entry.pop('folder', None)
        items.append(entry)
    return {
        'ok': True,
        'items': items,
        'remoteSource': _remote_catalog().get('source') or '',
    }


def set_enabled(plugin_id: str, enabled: bool) -> dict:
    plugin_id = _safe_id(plugin_id)
    if not read_manifest(_in_installed(plugin_id)):
        return {'ok': False, 'message': '插件还没安装'}
    data = _state()
    data[plugin_id] = bool(enabled)
    if not _write_json(STATE, data):
        return {'ok': False, 'message': '保存插件状态失败'}
    return {'ok': True, 'message': '已启用，重启主播程序后生效' if enabled else '已禁用，重启主播程序后生效'}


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


def install(plugin_id: str, force: bool = False, opener=None) -> dict:
    plugin_id = _safe_id(plugin_id)
    info = catalog(include_remote=True)
    item = next((x for x in info['items'] if x['id'] == plugin_id), None)
    if item is None:
        return {'ok': False, 'message': '插件不在当前市场源里'}
    target = _in_installed(plugin_id)
    if target.exists() and not force:
        return {'ok': False, 'message': '插件已经安装；需要覆盖请点「更新」'}

    INSTALLED.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(prefix='.install-', dir=INSTALLED))
    try:
        if item.get('builtin'):
            source = BUILTIN / plugin_id
            shutil.copytree(source, temp / 'plugin')
            source_dir = temp / 'plugin'
        else:
            data = _download(item['download'], opener=opener)
            if item.get('sha256'):
                digest = hashlib.sha256(data).hexdigest()
                if digest != item['sha256']:
                    return {'ok': False, 'message': '插件包校验失败（sha256 不一致）'}
            source_dir = _extract_zip(data, temp)
        manifest = read_manifest(source_dir)
        if not manifest or manifest['id'] != plugin_id:
            return {'ok': False, 'message': '插件清单不合法或 ID 不匹配'}
        backup_path = _backup_current(target, plugin_id)
        try:
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(source_dir, target)
        except OSError:
            # 覆盖中途失败：把刚备份的旧版本还原回去，不留半残插件。
            if backup_path is not None:
                shutil.rmtree(target, ignore_errors=True)
                shutil.copytree(backup_path, target)
            raise
        state = _state()
        state[plugin_id] = True
        if not _write_json(STATE, state):
            return {'ok': False, 'message': '插件文件已安装，但保存插件状态失败；请重试启用',
                    'version': manifest['version'], 'type': manifest['type']}
        return {'ok': True, 'message': '已安装并启用，重启主播程序后生效',
                'version': manifest['version'], 'type': manifest['type']}
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        return {'ok': False, 'message': str(exc)}
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def uninstall(plugin_id: str) -> dict:
    plugin_id = _safe_id(plugin_id)
    target = _in_installed(plugin_id)
    if not target.exists():
        return {'ok': False, 'message': '插件还没安装'}
    try:
        shutil.rmtree(target)
    except OSError as exc:
        return {'ok': False, 'message': f'删除失败：{exc}'}
    state = _state()
    state.pop(plugin_id, None)
    if not _write_json(STATE, state):
        return {'ok': False, 'message': '插件文件已删除，但清理插件状态文件失败；请检查状态文件权限'}
    return {'ok': True, 'message': '已卸载，重启主播程序后生效'}


def _backup_current(target: Path, plugin_id: str):
    """覆盖安装前把现有版本备份到 .backup/<id>/<version>，返回备份路径（无旧版本则 None）。"""
    if not target.exists():
        return None
    manifest = read_manifest(target)
    version = _safe_version(manifest['version'] if manifest else 'unknown')
    dest = _backup_root() / plugin_id / version
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(target, dest)
    _prune_backups(plugin_id)
    return dest


def _backup_versions(plugin_id: str) -> list:
    root = _backup_root() / plugin_id
    if not root.is_dir():
        return []
    return sorted((d.name for d in root.iterdir() if d.is_dir()), key=_version_key)


def _prune_backups(plugin_id: str):
    root = _backup_root() / plugin_id
    if not root.is_dir():
        return
    versions = sorted((d for d in root.iterdir() if d.is_dir()), key=lambda d: _version_key(d.name))
    for old in versions[:-MAX_BACKUP_VERSIONS]:
        shutil.rmtree(old, ignore_errors=True)


def backup_versions(plugin_id: str) -> list:
    return _backup_versions(_safe_id(plugin_id))


def plugin_requirements(plugin_id: str) -> list:
    """插件声明的额外 pip 依赖（增量安装用）。过滤掉 pip 选项，只留包要求字符串。"""
    manifest = read_manifest(_in_installed(_safe_id(plugin_id)))
    raw = manifest.get('requirements') or [] if manifest else []
    return [r.strip() for r in raw if r.strip() and not r.strip().startswith('-')]


def rollback(plugin_id: str) -> dict:
    plugin_id = _safe_id(plugin_id)
    target = _in_installed(plugin_id)
    versions = _backup_versions(plugin_id)
    if not versions:
        return {'ok': False, 'message': '没有可回滚的备份'}
    source = _backup_root() / plugin_id / versions[-1]
    try:
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(source, target)
    except OSError as exc:
        return {'ok': False, 'message': f'回滚失败：{exc}'}
    manifest = read_manifest(target)
    state = _state()
    state[plugin_id] = True
    version = manifest['version'] if manifest else versions[-1]
    if not _write_json(STATE, state):
        return {'ok': False, 'message': f'插件文件已恢复到 {version}，但保存插件状态失败；回滚未完成，请重试',
                'version': version}
    return {'ok': True, 'message': f'已回滚到 {version}，重启主播程序后生效', 'version': version}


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


def enabled_plugins() -> list[dict]:
    state = _state()
    result = []
    if not INSTALLED.is_dir():
        return result
    for plugin_id, enabled in state.items():
        if not enabled:
            continue
        folder = _in_installed(plugin_id)
        manifest = read_manifest(folder)
        if manifest:
            result.append({'id': plugin_id, 'path': str(folder), 'manifest': manifest})
    return result


def refresh_remote(url: str, opener=None) -> dict:
    url = str(url or '').strip()
    if not url:
        return {'ok': False, 'message': '先填插件源地址'}
    try:
        data = _download(url, opener=opener, limit=MAX_CATALOG_BYTES)
        payload = json.loads(data.decode('utf-8'))
    except (OSError, ValueError, UnicodeError) as exc:
        return {'ok': False, 'message': f'读取插件源失败：{exc}'}
    raw_items = payload.get('plugins') if isinstance(payload, dict) else payload
    if not isinstance(raw_items, list):
        return {'ok': False, 'message': '插件源格式不对：需要 plugins 数组'}
    items = []
    for raw in raw_items[:200]:
        entry = _entry_from_remote(raw)
        if entry:
            items.append(entry)
    if not _write_json(REMOTE, {'source': url, 'items': items, 'updated': str(__import__('time').time())}):
        return {'ok': False, 'message': '保存插件源失败'}
    return {'ok': True, 'message': f'已加载 {len(items)} 个远程插件', 'count': len(items)}


def clear_remote() -> dict:
    try:
        REMOTE.unlink(missing_ok=True)
    except OSError as exc:
        return {'ok': False, 'message': str(exc)}
    return {'ok': True, 'message': '已清除远程插件源'}

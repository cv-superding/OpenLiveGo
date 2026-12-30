"""外部程序定位：手动选目录要容错，常见路径要覆盖到用户实际装的地方。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / 'legacy' / 'python-launcher'
if str(LAUNCHER) not in sys.path:
    sys.path.insert(0, str(LAUNCHER))
import launcher_paths


def test_source_settings_stay_at_project_root():
    assert launcher_paths._base_dir() == ROOT
    assert launcher_paths.CONFIG_PATH == ROOT / 'launcher_settings.json'


def _fake_install(tmp_path: Path, kind: str) -> Path:
    """造一个假的安装目录：目录里放一个能被识别的 exe。"""
    target = tmp_path / 'webcast_mate'
    target.mkdir()
    (target / launcher_paths.TARGETS[kind]['exe'][0]).write_bytes(b'MZ')
    return target


def test_remember_accepts_the_program_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher_paths, 'CONFIG_PATH', tmp_path / 'cfg.json')
    install = _fake_install(tmp_path, 'companion')
    result = launcher_paths.remember('companion', str(install))
    assert result['ok'] and Path(result['path']) == install


def test_remember_accepts_the_parent_folder(tmp_path, monkeypatch):
    """很多人会选到上一层，别直接判错。"""
    monkeypatch.setattr(launcher_paths, 'CONFIG_PATH', tmp_path / 'cfg.json')
    install = _fake_install(tmp_path, 'companion')
    result = launcher_paths.remember('companion', str(install.parent))
    assert result['ok'] and Path(result['path']) == install


def test_remember_rejects_a_folder_without_the_exe(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher_paths, 'CONFIG_PATH', tmp_path / 'cfg.json')
    empty = tmp_path / 'empty'
    empty.mkdir()
    result = launcher_paths.remember('companion', str(empty))
    assert not result['ok']
    assert '直播伴侣' in result['message']


def test_companion_detection_knows_the_running_process_and_common_dirs():
    spec = launcher_paths.TARGETS['companion']
    # 直播伴侣开着的时候能靠进程名兜住
    assert spec['process'] == '直播伴侣 Launcher.exe'
    known = [str(p).lower() for p in spec['known']]
    assert any('douyinmoyu' in p for p in known)
    assert any('webcast_mate' in p for p in known)


def test_env_path_falls_back_when_variable_missing(monkeypatch):
    monkeypatch.delenv('LOCALAPPDATA', raising=False)
    assert str(launcher_paths._env_path('LOCALAPPDATA', 'DouyinMoyu')) == 'DouyinMoyu'
    monkeypatch.setenv('LOCALAPPDATA', r'C:\Users\x\AppData\Local')
    assert str(launcher_paths._env_path('LOCALAPPDATA', 'DouyinMoyu')).endswith(
        r'AppData\Local\DouyinMoyu')

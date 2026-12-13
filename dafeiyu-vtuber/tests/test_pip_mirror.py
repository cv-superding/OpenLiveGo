"""pip 镜像源：默认走国内镜像，自定义源要校验，注入的 env 要能被 pip 认。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import launcher_paths


def test_default_network_uses_domestic_mirror():
    network = launcher_paths._clean_runtime_network({})
    assert network['pip_source'] == 'tsinghua'
    env = launcher_paths.apply_pip_env({}, network)
    assert env['PIP_INDEX_URL'] == 'https://pypi.tuna.tsinghua.edu.cn/simple'
    assert env['PIP_TRUSTED_HOST'] == 'pypi.tuna.tsinghua.edu.cn'


def test_every_preset_resolves_to_an_https_index():
    for source in ('tsinghua', 'aliyun', 'tencent', 'official'):
        url = launcher_paths.pip_index_url({'pip_source': source})
        assert url.startswith('https://'), source
        env = launcher_paths.apply_pip_env({}, {'pip_source': source})
        assert env['PIP_INDEX_URL'] == url


def test_custom_source_needs_a_valid_url():
    cleaned = launcher_paths._clean_runtime_network({'pip_source': 'custom', 'pip_url': 'ftp://mirror/simple'})
    assert cleaned['pip_source'] == 'tsinghua'
    assert cleaned['pip_url'] == ''

    cleaned = launcher_paths._clean_runtime_network(
        {'pip_source': 'custom', 'pip_url': 'https://mirror.example.com/simple'})
    assert launcher_paths.pip_index_url(cleaned) == 'https://mirror.example.com/simple'


def test_unknown_source_falls_back_to_mirror_not_official():
    cleaned = launcher_paths._clean_runtime_network({'pip_source': 'nonsense'})
    assert cleaned['pip_source'] == 'tsinghua'


def test_pip_env_keeps_proxy_settings_intact():
    network = launcher_paths._clean_runtime_network({'mode': 'direct', 'pip_source': 'aliyun'})
    env = {}
    launcher_paths.apply_network_env(env, network)
    launcher_paths.apply_pip_env(env, network)
    assert env['NO_PROXY'] == '*'
    assert env['PIP_INDEX_URL'] == 'https://mirrors.aliyun.com/pypi/simple'

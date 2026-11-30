from pathlib import Path
from urllib.parse import urlparse
import yaml
from dotenv import dotenv_values

from . import endpoints

ROOT = Path(__file__).resolve().parents[1]


class ConfigError(ValueError):
    """可修复的配置问题；消息不含密钥，可以安全写进启动日志。"""


def load_config(path=None):
    base = yaml.safe_load((ROOT / 'config.yaml').read_text(encoding='utf-8'))
    if path and Path(path).resolve() != ROOT / 'config.yaml':
        custom = yaml.safe_load(Path(path).read_text(encoding='utf-8')) or {}
        for section, values in custom.items():
            if isinstance(values, dict) and isinstance(base.get(section), dict):
                base[section].update(values)
            else:
                base[section] = values
    # 端口可以在启动器/控制台改（存 launcher_settings.json），这里覆盖 YAML；
    # 命令行 --port 会在 app.run 里再覆盖一次。
    try:
        from .runtime_settings import read_present
        runtime = read_present()
        runtime_port = int(runtime.get('server', {}).get('port') or 0)
        if 1024 <= runtime_port <= 65535:
            base['server']['port'] = runtime_port
        # OBS 预设页写 launcher_settings.json；只有显式保存过才覆盖 config.yaml。
        obs = runtime.get('obs')
        if isinstance(obs, dict):
            if isinstance(base.get('overlay'), dict):
                for key in ('game', 'danmaku', 'canvas', 'components'):
                    if isinstance(obs.get(key), dict):
                        base['overlay'][key] = dict(obs[key])
                base['overlay']['game_delay_seconds'] = obs.get('delay', 0)
                base['overlay']['preset'] = obs.get('preset', 'custom')
    except (ImportError, OSError, ValueError, TypeError):
        pass
    if base['server']['host'] not in ('127.0.0.1', 'localhost', '::1'):
        raise ConfigError('Server must bind to loopback; public binding is not supported')
    if not 1024 <= int(base['server']['port']) <= 65535:
        raise ConfigError('Invalid server port')
    platform = (base.get('platform') or 'bilibili').strip().lower()
    if platform not in ('bilibili', 'douyin'):
        raise ConfigError('platform must be bilibili or douyin')
    base['platform'] = platform
    if not isinstance(base.get(platform), dict):
        raise ConfigError(f'Missing config section for platform: {platform}')
    for section, keys in {
        'brain': ['max_tokens', 'max_text_chars', 'requests_per_minute', 'requests_per_hour',
                  'chat_replies_per_minute', 'min_gap_seconds', 'idle_seconds', 'chat_batch_seconds',
                  'queue_size', 'topic_ttl_seconds', 'dedupe_seconds', 'input_chars', 'context_turns', 'game_lines_per_minute'],
        'audio': ['playback_grace_seconds', 'max_duration_seconds', 'retention_seconds', 'max_files', 'max_bytes'],
        'game': ['snapshot_seconds', 'reconnect_seconds', 'decision_cooldown_seconds', 'topic_ttl_seconds'],
    }.items():
        if any(float(base[section][k]) <= 0 for k in keys):
            raise ConfigError(f'Positive settings required in {section}')
    if base['diary']['dynamic'] not in ('auto', 'draft', 'off') or not 0 < int(base['diary']['max_tokens']) <= 3000:
        raise ConfigError('diary.dynamic must be auto/draft/off; diary.max_tokens <= 3000')
    if base['brain']['max_text_chars'] > 300 or base['brain']['max_tokens'] > 500:
        raise ConfigError('Safety/cost cap: max_text_chars <=300, max_tokens <=500')
    if not isinstance(base['brain'].get('viewer_memory_live', True), bool):
        raise ConfigError('brain.viewer_memory_live must be true/false')
    if not 1 <= int(base['brain'].get('viewer_memory_max_tokens', 320)) <= 500:
        raise ConfigError('brain.viewer_memory_max_tokens must be between 1 and 500')
    return base


def load_secrets():
    # Explicit file only: process environment cannot override or accidentally choose Key A.
    return {k: (v or '').strip() for k, v in dotenv_values(ROOT / '.env', interpolate=False).items()}


def validate_secrets(secrets, offline=False):
    game = urlparse(secrets.get('STS2_AGENT_URL') or 'http://127.0.0.1:8080')
    if game.scheme != 'http' or game.hostname not in ('127.0.0.1', 'localhost', '::1') or game.username:
        raise ConfigError('STS2_AGENT_URL must be a local HTTP URL')
    if not offline:
        provider = (secrets.get('TTS_PROVIDER') or 'elevenlabs').strip().lower()
        if provider not in ('elevenlabs', 'edge'):
            raise ConfigError('TTS_PROVIDER must be elevenlabs or edge')
        # edge 走微软 Edge 朗读接口，不需要任何 key；elevenlabs 才校验它自己那两个。
        # 和 Brain 使用同一解析路径：有效端点列表优先，旧单组配置只作兜底。
        items = endpoints.parse(secrets)
        required = [] if items else ['DEEPSEEK_HOST_API_KEY']
        if provider == 'elevenlabs':
            required += ['ELEVENLABS_API_KEY', 'ELEVENLABS_VOICE_ID']
        missing = [k for k in required if not (secrets.get(k) or '').strip()]
        if missing:
            raise ConfigError('Missing .env variable(s): ' + ', '.join(missing))
        if not items:
            raise ConfigError('No valid LLM endpoint; check DEEPSEEK_ENDPOINTS or legacy base URL/model/key')
        for item in items:
            try:
                ds = urlparse(item['baseUrl'])
                hostname = (ds.hostname or '').lower()
            except ValueError:
                raise ConfigError('LLM baseUrl must be a valid HTTP(S) URL') from None
            if ds.username or ds.password:
                raise ConfigError('LLM baseUrl must not embed credentials')
            # 本机网关（Ollama / LM Studio / magpie 之类）允许 HTTP，公网仍须 HTTPS。
            local_llm = hostname in ('127.0.0.1', 'localhost', '::1')
            if not hostname or not (ds.scheme == 'https' or (ds.scheme == 'http' and local_llm)):
                raise ConfigError('LLM baseUrl must be HTTPS (plain HTTP only for localhost)')

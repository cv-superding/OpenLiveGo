'use strict';

// Keep management actions separate from the fast status and audio paths.
const studio = $('studio');
const tabs = [...studio.querySelectorAll('nav button')];
const panes = { extensions: loadPlugins, assets: loadAssets, diary: renderMemory, preferences: loadSettings, diagnostics: loadChecks };
let activePane = 'extensions';
let pluginVersion = 0;

function message(text, failed = false) {
  label($('studio-message'), text);
  $('studio-message').classList.toggle('error', failed);
}

function selectPane(name) {
  activePane = name;
  for (const tab of tabs) {
    const selected = tab.dataset.pane === name;
    tab.setAttribute('aria-pressed', String(selected));
    $(tab.dataset.pane).hidden = !selected;
  }
  studio.querySelector('.studio-body').scrollTop = 0;
  message('');
  panes[name]();
}

$('studio-open').onclick = () => { studio.showModal(); selectPane(activePane); };
$('studio-close').onclick = () => studio.close();
for (const tab of tabs) tab.onclick = () => selectPane(tab.dataset.pane);

const settingsForm = $('settings-form');
const settingNames = ['port', 'mode', 'proxyHost', 'proxyPort', 'preset', 'delay', 'obsPath'];
const networkLabels = { system: '环境变量代理', proxy: '指定代理', direct: '直连' };
let savedSettings;
let saving = false;

function proxyVisibility() {
  const hidden = settingsForm.elements.mode.value !== 'proxy';
  $('proxy-fields').hidden = hidden;
  for (const field of $('proxy-fields').querySelectorAll('input')) field.disabled = hidden;
}
settingsForm.elements.mode.onchange = proxyVisibility;

function showSettings(data) {
  savedSettings = data.settings;
  for (const key of settingNames) settingsForm.elements[key].value = savedSettings[key];
  proxyVisibility();
  label($('running-info'), `当前运行：端口 ${data.currentPort} · ${networkLabels[data.currentMode]}`);
  $('restart-hint').hidden = !data.restartRequired;
  $('settings-restore').disabled = !savedSettings.hasBackup;
}

async function loadSettings() {
  if (saving) return;
  saving = true;
  $('settings-fields').disabled = true;
  message('正在读取设置…');
  try {
    showSettings(await api('/api/runtime-config'));
    $('settings-fields').disabled = false;
    if (activePane === 'preferences') message('');
  } catch (error) {
    if (activePane === 'preferences') message(error.message + '。修复后请重新打开此页。', true);
  } finally { saving = false; }
}

async function saveSettings(restore) {
  if (!savedSettings || saving) return;
  const values = {};
  if (!restore) {
    for (const key of settingNames) {
      const field = settingsForm.elements[key];
      if (field.disabled) continue;
      const value = field.type === 'number' ? field.valueAsNumber : field.value.trim();
      if (savedSettings[key] !== value) values[key] = value;
    }
    if (!Object.keys(values).length) return message('没有需要保存的改动');
  } else if (!confirm('确定使用上次保存前的备份替换当前启动器设置？')) return;
  saving = true;
  $('settings-fields').disabled = true;
  try {
    const data = await api('/api/runtime-config', { revision: savedSettings.revision, values, restore });
    showSettings(data);
    if (activePane === 'preferences') message((restore ? '已恢复备份' : '已保存') + (data.restartRequired ? '，重启后生效' : ''));
  } catch (error) {
    if (activePane === 'preferences') message(error.message, true);
  } finally {
    saving = false;
    $('settings-fields').disabled = false;
  }
}
settingsForm.onsubmit = event => { event.preventDefault(); saveSettings(false); };
$('settings-reload').onclick = loadSettings;
$('settings-restore').onclick = () => saveSettings(true);

let checkingRelease = false;
async function loadChecks() {
  $('check-refresh').disabled = true;
  $('check-release').disabled = true;
  try {
    const data = await api('/api/preflight');
    const configured = yes => yes ? '已配置，未联网验证' : '未配置';
    const bridge = { connecting: '连接中', connected: '已连接本机采集器', reconnecting: '重连中' };
    const result = [
      ['运行环境', `${data.os} / ${data.arch} · ${data.go}`],
      ['角色卡', data.personaCard ? '可读取' : '使用配置描述'],
      ['形象配置', data.avatarConfig ? '可读取' : '未找到'],
      ['语音播放端', data.avatarReady ? '就绪' : '未就绪'],
      ['模型端点', configured(data.modelConfigured)],
      ['当前语音', { tone: '测试音', windows: 'Windows SAPI', elevenlabs: 'ElevenLabs' }[data.tts] || data.tts],
      ['ElevenLabs', configured(data.elevenLabsConfigured)],
      ['付费素材', data.mediaEnabled ? '可手动生成' : '关闭'],
      ['插件记录', data.pluginsAvailable ? '正常' : '不可读取'],
      ['弹幕桥接', bridge[data.bridge] || '未连接'],
      ['只读游戏', data.gameOnline ? '收到本机状态' : '未连接真实数据源'],
    ];
    $('checks').replaceChildren(...result.flatMap(([key, value]) => [element('dt', key), element('dd', value)]));
    $('check-release').disabled = !data.allowUpdateCheck || checkingRelease;
    const info = data.allowUpdateCheck ? '使用本机 gh 查询，不下载、不安装。' : '启动时添加 -allow-update-check 可手动查询。';
    label($('update-hint'), `Go 开发版基于 ${data.baseTag} 的源码。${info}`);
    if (activePane === 'diagnostics') message('');
  } catch (error) {
    if (activePane === 'diagnostics') message(error.message, true);
  } finally { $('check-refresh').disabled = false; }
}
$('check-refresh').onclick = loadChecks;
$('check-release').onclick = async () => {
  if (checkingRelease || !confirm('使用本机已登录的 GitHub CLI 查询 cv-superding/OpenLiveGo 最新正式发布？')) return;
  checkingRelease = true;
  $('check-release').disabled = true;
  label($('release-result'), '正在查询…');
  try {
    const data = await api('/api/update-check', { confirm: true }, AbortSignal.timeout(16000));
    const change = data.newer ? '有比源码基线更新的发布，请先备份再手动核对差异。' : '没有比源码基线更新的发布。';
    label($('release-result'), `最新发布 ${data.latest}。${change} 发布包未必包含 Go 版。`);
  } catch (error) { label($('release-result'), error.message); }
  finally { checkingRelease = false; $('check-release').disabled = false; }
};

window.addEventListener('openlive-status', () => {
  if (!studio.open) return;
  if (activePane === 'diary') renderMemory();
  if (activePane === 'assets') updateMediaState();
});

const placementForm = $('place-media');
placementForm.onsubmit = event => event.preventDefault();
function placement() {
  const corner = placementForm.elements.corner.value;
  const [x, y] = { right: [.7, .14], left: [.04, .14], center: [.37, .35] }[corner];
  return { x, y, ttl: placementForm.elements.ttl.valueAsNumber };
}

let generation;
let listVersion = 0;
function updateMediaState() {
  const enabled = statusData?.media_enabled === true;
  $('generate-media').hidden = !enabled && !generation;
  $('paid-hint').hidden = enabled;
  $('generate').disabled = !!generation || !enabled;
  $('cancel-generation').hidden = !generation;
}
async function loadAssets() {
  updateMediaState();
  const version = ++listVersion;
  try {
    const {items} = await api('/api/media/list');
    if (version !== listVersion) return;
    const rows = items.map(item => {
      const row = document.createElement('div');
      row.className = 'tool-row';
      const name = element('strong', item.name);
      name.append(element('small', `${item.kind === 'video' ? '视频' : '图片'} · ${Math.ceil(item.size / 1024)} KB`));
      const show = element('button', '展示');
      show.type = 'button';
      show.onclick = () => {
        if (placementForm.reportValidity()) mediaAction('show', {url: item.url, ...placement()});
      };
      row.append(name, show);
      return row;
    });
    if (!rows.length) rows.push(element('p', '暂无素材。将 PNG、JPEG、MP4 或 WebM 放入 dafeiyu-vtuber/overlay/media/ 后刷新。'));
    $('asset-list').replaceChildren(...rows);
  } catch (error) { if (activePane === 'assets') message(error.message, true); }
}
async function mediaAction(action, body, signal) {
  try {
    const data = await api('/api/media/' + action, body, signal);
    if (activePane === 'assets' && studio.open) message(data.message || '已隐藏素材');
    else notify(data.message || '已隐藏素材');
    if (action === 'generate') await loadAssets();
  } catch (error) {
    if (activePane === 'assets' && studio.open) message(error.message, true);
    else notify(error.message, true);
  }
}
$('assets-refresh').onclick = loadAssets;
$('media-hide').onclick = () => mediaAction('hide', {});
$('cancel-generation').onclick = () => generation?.abort();
$('generate-media').onsubmit = async event => {
  event.preventDefault();
  if (generation || !statusData?.media_enabled || !placementForm.reportValidity()) return;
  const {kind, prompt} = event.currentTarget.elements;
  if (!confirm('将向 Agnes 发送描述，生成一次' + (kind.value === 'image' ? '图片' : '视频') + '并展示，可能产生费用。继续？')) return;
  generation = new AbortController();
  updateMediaState();
  message('正在生成，完成后会自动展示。');
  try {
    await mediaAction('generate', { kind: kind.value, prompt: prompt.value.trim(), ...placement() }, generation.signal);
  } finally {
    generation = null;
    updateMediaState();
  }
};

function renderMemory() {
  const stats = statusData?.memory;
  label($('memory-count'), stats?.enabled ? `已结算 ${stats.sessions} 场 · 累计 ${stats.viewers} 位观众` : '本次启动未开启记忆');
  label($('memory-last'), stats?.last_diary || '暂无日记');
  $('forget').disabled = !stats?.enabled || statusData?.stream?.live !== false;
}
$('forget').onclick = async () => {
  if (!confirm('将永久清除 Go 版的场次统计和日记，不能撤销。确认清除？')) return;
  try {
    await api('/api/memory/clear', { confirm: true });
    await refreshStatus();
    message('已清除 Go 版记忆');
  } catch (error) { message(error.message, true); }
};

function themeColors(tokens) {
  const root = document.documentElement;
  root.classList.toggle('themed', !!tokens);
  const keys = { ink: 'text', muted: 'text-3', border: 'line', blue: 'accent', wash: 'sunk', green: 'ok', red: 'bad',
    background: 'bg', panel: 'surface', bar: 'sidebar', soft: 'accent-soft', softText: 'text-2', hover: 'accent-hover' };
  for (const [key, token] of Object.entries(keys)) {
    if (tokens) root.style.setProperty('--' + key, tokens[token]);
    else root.style.removeProperty('--' + key);
  }
  if (tokens) {
    const rgb = tokens.accent.match(/\w\w/g).map(x => parseInt(x, 16) / 255).map(x => x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4);
    const light = .2126 * rgb[0] + .7152 * rgb[1] + .0722 * rgb[2] > .179;
    root.style.setProperty('--on-accent', light ? '#000' : '#fff');
  }
}

function renderPlugins(data) {
  themeColors(data.theme?.tokens);
  const preset = data.preset;
  label($('preset-info'), preset ? `-preset 启动：${preset.openPreview ? '打开独立预览' : '仅运行服务'}${preset.openObs ? '，提示手动启动 OBS' : ''}。计费仍需命令行明确开启。` : '');
  const groups = { python: '直播互动', game: '只读游戏', persona: '在线人设', theme: '控制室主题', startup: '启动预设' };
  const entries = [];
  for (const [kind, title] of Object.entries(groups)) {
    const items = data.items.filter(item => item.type === kind);
    if (items.length) entries.push(element('h3', `${title} · ${items.length}`));
    for (const item of items) {
      const row = document.createElement('div');
      row.className = 'tool-row';
      const name = element('strong', item.name);
      name.append(element('small', item.error || `v${item.version} · ${item.enabled ? '已启用' : item.installed ? '已安装' : '未安装'}`));
      row.append(name);
      function add(action, title) {
        const button = element('button', title);
        button.type = 'button';
        button.ariaLabel = `${title} ${item.name}`;
        button.onclick = () => loadPlugins({ id: item.id, action });
        row.append(button);
      }
      if (kind === 'game' && item.enabled && !data.gameLocked) {
        if (data.demo === item.id) add('stop-demo', '停止演示');
        else add('demo', '演示');
      }
      if (item.installed) {
        if (item.enabled) add('disable', '停用');
        else if (!item.error) add('enable', '启用');
        add('remove', '移除');
      } else if (!item.error) add('install', '安装');
      entries.push(row);
    }
  }
  $('plugins').replaceChildren(...(entries.length ? entries : [element('p', '未找到内置插件，请检查 plugins/builtin 目录。')]));
}

async function loadPlugins(action) {
  const version = ++pluginVersion;
  $('plugins').inert = true;
  try {
    const data = await api(action ? '/api/plugins/action' : '/api/plugins', action);
    if (version !== pluginVersion) return;
    renderPlugins(data);
    if (action && activePane === 'extensions') message('已更新，未更改 Python 版插件');
  } catch (error) {
    if (activePane === 'extensions') message(error.message, true);
  } finally {
    if (version === pluginVersion) $('plugins').inert = false;
  }
}
loadPlugins();

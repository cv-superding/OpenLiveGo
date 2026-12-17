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
  const groups = { wasm: 'WASM 沙箱', python: '直播互动', game: '只读游戏', persona: '在线人设', theme: '控制室主题', startup: '启动预设', unknown: '缺失或损坏' };
  const entries = [];
  for (const [kind, title] of Object.entries(groups)) {
    const items = data.items.filter(item => item.type === kind);
    if (items.length) entries.push(element('h3', `${title} · ${items.length}`));
    for (const item of items) {
      const row = document.createElement('div');
      row.className = 'tool-row';
      const name = element('strong', item.name);
      name.append(element('small', item.error || `v${item.version} · ${item.enabled ? '已启用' : item.installed ? '已安装' : '未安装'} · ${item.runtimeStatus || '未加载'}${item.loadedVersion ? ' v' + item.loadedVersion : ''}`));
      row.append(name);
      function add(action, title) {
        const button = element('button', title);
        button.type = 'button';
        button.ariaLabel = `${title} ${item.name}`;
        button.onclick = () => pluginWebAction(item, action);
        row.append(button);
      }
      if (kind === 'game' && item.enabled && !data.gameLocked) {
        if (data.demo === item.id) add('stop-demo', '停止演示');
        else add('demo', '演示');
      }
      if (item.installed) {
        if (item.enabled) add('disable', '停用');
        else if (!item.error) add('enable', '启用');
        if (item.updateAvailable) add('update', '更新');
        if (item.rollbackAvailable) add('rollback', '回滚');
        if (item.enabled && item.goRuntime) add('reload', '热重载');
        if (Object.keys(item.configSchema || {}).length) add('config', '设置');
        add('remove', '移除');
      } else if (!item.error && item.compatible !== false) add('install', '安装');
      if (item.goRuntime?.role === 'game' && item.enabled) add('game-source', '游戏数据源');
      const details = document.createElement('details');
      details.append(element('summary', '来源、权限与说明'));
      details.append(element('p', `${item.source || 'builtin'} · ${item.signatureStatus || '未签名'}\nSHA256: ${item.sha256 || '随主程序提供'}\n能力: ${(item.permissions || []).join('、') || '无'}`));
      details.append(element('pre', item.readme || item.runtimeError || '安装前检查来源和摘要；安装不代表启用。'));
      row.append(details);
      entries.push(row);
    }
  }
  $('plugins').replaceChildren(...(entries.length ? entries : [element('p', '未找到内置插件，请检查 plugins/builtin 目录。')]));
}

async function pluginWebAction(item, action) {
  if (['install','update','remove','rollback'].includes(action) && !window.confirm(`${action}「${item.name}」？\n来源: ${item.source || 'builtin'}\n摘要: ${item.sha256 || '随程序提供'}\n安装不会启用；未签名来源需自行信任。`)) return;
  if (action === 'enable' && item.needsAuthorization) {
    if (!window.confirm(`授权「${item.name}」？\nSHA256: ${item.sha256}\n能力: ${(item.permissions || []).join('、') || '无'}\n取消会保持停用。`)) return;
    try { await api('/api/plugins/control', {action:'authorize',id:item.id,sha256:item.sha256,grants:item.permissions || []}); }
    catch (error) { message(error.message, true); return; }
  }
  if (action === 'config') {
    const config = {...item.config};
    for (const [key, rule] of Object.entries(item.configSchema || {})) {
      const value = window.prompt(`${rule.label || key} (${rule.type})`, String(config[key] ?? rule.default ?? ''));
      if (value === null) return;
      if (rule.type === 'boolean' && !['true','false'].includes(value)) { message('布尔值须为 true/false', true); return; }
      config[key] = rule.type === 'integer' ? Number(value) : rule.type === 'boolean' ? value === 'true' : value;
    }
    return loadPlugins({id:item.id, action, config});
  }
  if (action === 'game-source') {
    const endpoint = window.prompt('本机 HTTP JSON 完整地址，或 demo；不会自动连接游戏/启动服务', 'demo');
    if (endpoint === null) return;
    return loadPlugins({id:item.id,action,endpoint});
  }
  return loadPlugins({id:item.id,action});
}

$('plugin-source-form').onsubmit = event => { event.preventDefault(); loadPlugins({action:'browse',source:event.target.elements.source.value.trim()}); };
$('plugin-refresh').onclick = () => loadPlugins();
$('plugin-source-clear').onclick = () => loadPlugins({action:'clear-source'});
$('plugin-upload').onchange = async event => {
  const file = event.target.files?.[0]; event.target.value = ''; if (!file) return;
  if (file.size > 24 * 1024 * 1024) return message('ZIP 超过 24 MiB', true);
  try {
    const archive = await new Promise((resolve,reject) => { const reader = new FileReader(); reader.onload = () => resolve(String(reader.result).split(',')[1]); reader.onerror = reject; reader.readAsDataURL(file); });
    const check = await api('/api/plugins/control',{action:'inspect-upload',archive});
    if (!window.confirm(`安装「${check.manifest.name}」v${check.ref.version}？\n来源: 本地上传（未签名）\nSHA256: ${check.ref.sha256}\n能力: ${check.manifest.goRuntime?.capabilities?.join('、') || '数据包'}\n安装不会启用。`)) return;
    await loadPlugins({action:'import',archive,ref:check.ref});
  } catch(error) { message(error.message,true); }
};

async function loadPlugins(action) {
  const version = ++pluginVersion;
  $('plugins').inert = true;
  try {
    const legacy = action && ['demo', 'stop-demo'].includes(action.action);
    const data = await api(action ? legacy ? '/api/plugins/action' : '/api/plugins/control' : '/api/plugins', action);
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

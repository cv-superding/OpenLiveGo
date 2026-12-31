/* 启动器外壳的交互。
   Python 侧通过 evaluate_js 调 window.setProgress / appendLog / applyCheck 推结果，
   反方向用 pywebview.api.* 发起动作——两边都不轮询。 */

const goDesktop = window.openliveDesktop === true;
const $ = (id) => document.getElementById(id);

let state = {
  hostAlive: false,
  hostMode: null,   // 'preview' | 'live'：最后一次成功启动用的模式
  primary: 'start',
  envReady: false,
  configOk: false,
  configMissing: [],
  hasDeepseek: false,
  hasRoom: false,
  obsOk: false,
  obsSceneOk: false,
};
let api = null;
// 主播程序状态的可信证据：环境检查的进程探测；get_status 成功应答时只用于纠正漏判。
// get_status 失败只回裸 {ok:false}（无原因），不能据此断言「未启动」，
// 也不能推翻独立检查已确认的运行状态。
let hostProbe = null;   // null 未知 | true 运行中 | false 检查确认未运行
let toolBusy = false;
let envEditorBusy = false;
let envEditorSeq = 0;
let envEditorLoaded = false;
let envFormLoaded = false;
let envFormLoadSeq = 0;
let guideActive = '';
let guideAuto = true;
let envSection = 'guide';
const envScroll = { guide: 0, paths: 0, network: 0, log: 0 };
const GUIDE_KEYS = ['env', 'key', 'room', 'obs', 'host'];
const ENV_SECTIONS = ['guide', 'paths', 'network', 'log'];

/* ---------- 渲染 ---------- */

function setStatus(tone, text) {
  const status = $('status');
  status.dataset.tone = tone;
  status.title = text;
  status.setAttribute('aria-label', text);
  $('statusText').textContent = goDesktop && text === '主播程序运行中' ? '运行中' : text;
}

function appendLog(text, tone) {
  setProgressDetail(text);
  const box = $('log');
  if (!box) return;
  const line = document.createElement('div');
  line.className = 'log-line';
  if (tone) line.dataset.tone = tone;
  const t = document.createElement('time');
  t.textContent = new Date().toLocaleTimeString('zh-CN', { hour12: false });
  const s = document.createElement('span');
  s.textContent = text;
  line.append(t, s);
  box.appendChild(line);
  while (box.children.length > 400) box.firstElementChild.remove();
  if (!logBatchDepth) box.scrollTop = box.scrollHeight;
  // 安装/检查/启动的错误都值得在「运行日志」分区外给一个提示点；普通日志不打扰
  if (tone === 'bad' && envSection !== 'log') {
    const dot = $('envNavLogDot');
    if (dot) dot.hidden = false;
  }
}

// Python 侧批量推送日志（安装依赖时一次几十行），一次调用把整批渲染完，
// 避免每行都跨线程 evaluate_js，窗口最大化/拖动时被日志洪峰拖死。
function appendLogs(lines) {
  if (!Array.isArray(lines)) return;
  logBatchDepth += 1;
  try {
    for (const item of lines) {
      if (!Array.isArray(item)) continue;
      appendLog(item[0], item[1]);
    }
  } finally {
    logBatchDepth -= 1;
  }
  if (!logBatchDepth) {
    const box = $('log');
    if (box) box.scrollTop = box.scrollHeight;
  }
}

let progressHideTimer = 0;
let logBatchDepth = 0;

const SETUP_STEPS = {
  venv: '虚拟环境', deps: 'Python 依赖', external: '外部程序', config: '密钥配置',
};

function setSetupStep(key, state, detail = '') {
  const label = detail || ({ pending: '待检查', running: '进行中', done: '已完成', warn: '需注意', skip: '可选', failed: '失败' }[state] || '待检查');
  const node = document.querySelector(`.setup-step[data-step="${key}"]`);
  if (node) {
    node.dataset.state = state || 'pending';
    const text = node.querySelector('em');
    if (text) text.textContent = label;
  }
  if (key === 'venv' || key === 'deps') {
    setGuideStatus('env', `${SETUP_STEPS[key]}：${label}`);
  }
}

function resetSetupSteps() {
  for (const key of Object.keys(SETUP_STEPS)) setSetupStep(key, 'pending', key === 'plugin' ? '可选' : '待检查');
}

// 阶段条只在真正开始装环境时出现；检查结果回来后由 renderCheck 收掉，
// 否则「运行日志」之外会一直挂着上一次安装的阶段状态。
function showSetupStages() {
  const stages = $('setupStages');
  if (stages) stages.hidden = false;
}

function hideSetupStages() {
  const stages = $('setupStages');
  if (stages) stages.hidden = true;
}

// 配置过程中把最新一行（pip 正在下载哪个包）显示在进度卡片里，
// 否则逐行日志只落在「运行日志」分区，向导页看不到在装什么。
function setProgressDetail(text) {
  const wrap = $('progressWrap');
  const detail = $('progressDetail');
  if (!wrap || !detail || wrap.hidden) return;
  // pip 进度条是 \r 刷新的制表符块，落到一行里会挤满卡片，先把块状字符清掉
  const line = String(text ?? '')
    .replace(/[\u2500-\u257f\u2580-\u259f]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  if (!line) return;
  detail.textContent = line.length > 160 ? `${line.slice(0, 160)}…` : line;
  detail.hidden = false;
}

function renderSetupStepsFromCheck(d) {
  const items = d.items || {};
  setSetupStep('venv', items.python?.ok ? 'done' : 'warn', items.python?.ok ? '已就绪' : '缺少 .venv');
  setSetupStep('deps', items.packages?.ok ? 'done' : 'warn', items.packages?.ok ? '已安装' : (items.packages?.text || '未安装'));
  if (items.plugin) {
    setSetupStep('plugin', items.plugin.ok ? 'done' : 'skip',
      items.plugin.ok ? '已启用' : '未安装（可选）');
  } else {
    setSetupStep('plugin', 'skip', '可选');
  }
  setSetupStep('external', items.obs?.ok ? 'done' : 'warn', items.obs?.ok ? '已找到 OBS' : '未找到 OBS');
  setSetupStep('config', items.config?.ok ? 'done' : 'warn', items.config?.ok ? '已配置' : (items.config?.text || '缺少 .env'));
}

function setGuideStatus(key, text) {
  const panel = document.querySelector(`.guide-panel[data-guide-panel="${key}"]`);
  const status = panel ? panel.querySelector('[data-guide-status]') : null;
  if (status) status.textContent = text || '';
}

function setGuideStepState(key, done, text) {
  const button = document.querySelector(`.stepper-item[data-guide-step="${key}"]`);
  if (button) {
    button.classList.toggle('is-done', Boolean(done));
    const row = button.closest('li');
    if (row) row.classList.toggle('is-done', Boolean(done));
  }
  setGuideStatus(key, text);
  const steps = document.querySelectorAll('.stepper-item[data-guide-step]');
  const finished = Array.from(steps).filter((item) => item.classList.contains('is-done')).length;
  const badge = $('envGuideBadge');
  if (badge) badge.textContent = `${finished}/${steps.length}`;
}

/* ---------- 环境页分区导航 ---------- */

function switchEnvSection(name, focus = false) {
  if (!ENV_SECTIONS.includes(name)) return;
  if (envSection === 'guide' && name !== 'guide' && clearVoiceCheck) stopVoicePreview();
  const body = $('envBody');
  if (body) envScroll[envSection] = body.scrollTop;
  envSection = name;
  for (const tab of document.querySelectorAll('.env-tab[data-env-section]')) {
    const on = tab.dataset.envSection === name;
    tab.classList.toggle('is-active', on);
    tab.setAttribute('aria-selected', on ? 'true' : 'false');
    tab.tabIndex = on ? 0 : -1;
  }
  for (const panel of document.querySelectorAll('.env-section[data-env-panel]')) {
    const on = panel.dataset.envPanel === name;
    panel.hidden = !on;
    panel.classList.toggle('is-active', on);
  }
  if (body) body.scrollTop = envScroll[name] || 0;
  // 切到「程序路径」就重新探一次：刚装完软件不用再点顶部「重新检查」
  if (name === 'paths') loadPaths();
  const logDot = $('envNavLogDot');
  if (logDot && name === 'log') logDot.hidden = true;
  if (name === 'log') {
    const log = $('log');
    if (log) log.scrollTop = log.scrollHeight;
  }
  if (focus) {
    const tab = document.querySelector(`.env-tab[data-env-section="${name}"]`);
    if (tab) tab.focus();
  }
}

function bindEnvNav() {
  const tabs = Array.from(document.querySelectorAll('.env-tab[data-env-section]'));
  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => switchEnvSection(tab.dataset.envSection));
    tab.addEventListener('keydown', (event) => {
      const moves = { ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: tabs.length - 1 };
      if (!(event.key in moves)) return;
      event.preventDefault();
      const next = (moves[event.key] + tabs.length) % tabs.length;
      switchEnvSection(tabs[next].dataset.envSection, true);
    });
  });
}

// 第 1 步没有「上一步」，第 5 步没有「跳过引导」：留着就是点了没反应的死按钮
function syncGuideNav() {
  if (goDesktop) return;
  const step = GUIDE_KEYS.includes(guideActive) ? guideActive : GUIDE_KEYS[0];
  const back = $('btnGuideBack');
  if (back) back.hidden = step === GUIDE_KEYS[0];
  const skip = $('btnGuideSkip');
  if (skip) skip.hidden = step === GUIDE_KEYS[GUIDE_KEYS.length - 1];
}

function activateGuideStep(key, manual = true) {
  if (!GUIDE_KEYS.includes(key)) return;
  guideActive = key;
  syncGuideNav();
  if (manual) {
    guideAuto = false;
    // 从其他分区点「前往这一步」时先回到向导，别让用户对着不变的分区发愣
    switchEnvSection('guide');
  }
  document.querySelectorAll('.stepper-item[data-guide-step]').forEach((item) => {
    item.classList.toggle('is-active', item.dataset.guideStep === key);
  });
  document.querySelectorAll('.guide-panel[data-guide-panel]').forEach((panel) => {
    panel.classList.toggle('is-active', panel.dataset.guidePanel === key);
  });
  // 外部程序 / 网络与端口现在收在可折叠区里，任何步骤都能找到，不再整块隐藏。
  if (key === 'key' || key === 'room') loadEnvForm();
  if (manual) {
    const input = key === 'key' ? $('guideDeepseekKey')
      : key === 'room' ? $('guideDouyinRoom') : null;
    if (input) input.focus({ preventScroll: true });
  }
}

// 桌面版可以单独试播，不用五步向导的完成比例推断是否就绪。
function showPreviewState(phase, message = '') {
  const copy = {
    checking: ['检查中', '正在检查运行环境', '正在读取本机配置和形象文件…'],
    blocked: ['需要处理', '暂时无法试播', '请检查项目文件，然后点击「重新检查」。'],
    ready: ['运行环境就绪', '开始本地试播', '用模拟弹幕和本机语音测试互动，无需连接直播间。'],
    running: ['主播运行中', '本地预览已启动', '在控制台打开形象预览，查看画面、听取播报。'],
  }[phase];
  $('previewBanner').dataset.state = phase;
  $('previewState').textContent = copy[0];
  $('previewTitle').textContent = copy[1];
  $('previewNote').textContent = message || copy[2];
  $('btnPrimary').textContent = phase === 'running' ? '打开控制台' : '本地预览';
  $('btnPrimary').disabled = toolBusy || phase === 'blocked' || phase === 'checking';
  if (phase === 'blocked' || phase === 'checking') {
    for (const id of ['modelSummary', 'roomSummary', 'sceneSummary']) {
      setHealth(id, 'idle', phase === 'checking' ? '检查中' : '未知');
    }
  }
}

function renderDesktopGuide(items) {
  const {envReady, hasDeepseek, hasRoom} = state;
  const hostAlive = Boolean(items.host?.ok);
  state.hostMode = hostAlive ? 'preview' : null;
  if (hostAlive) showPreviewState('running');
  else if (envReady) showPreviewState('ready');
  else showPreviewState('blocked', items.runtime?.message);
  setHealth('modelSummary', hasDeepseek ? 'ok' : 'idle', hasDeepseek ? '已配置' : '未配置');
  setHealth('roomSummary', hasRoom ? 'ok' : 'idle', hasRoom ? '已填写' : '未填写');
  const exported = items.obsScene?.exported && !obsDirty;
  setHealth('sceneSummary', exported ? 'ok' : 'idle', obsDirty ? '有未保存修改' : exported ? '已导出' : '未导出');
  $('envNavPathsDot').dataset.tone = state.obsOk ? 'ok' : 'idle';
}

function renderGuide(d) {
  const items = d.items || {};
  const envReady = goDesktop ? Boolean(items.runtime?.ok) : Boolean(items.python?.ok && items.packages?.ok);
  const hasDeepseek = Boolean(items.config?.hasDeepseek);
  const hasDouyinRoom = Boolean(items.config?.hasDouyinRoom);
  const hasBiliRoom = Boolean(items.config?.hasBiliRoom);
  const hasRoom = Boolean(items.config?.hasRoom);
  const obsOk = Boolean(items.obs?.ok);
  const sceneOk = Boolean(items.obsScene?.ok) && !obsDirty;
  const obsReady = obsOk && sceneOk;
  const hostAlive = Boolean(items.host?.ok);
  state.envReady = envReady;
  state.configOk = Boolean(items.config?.ok);
  state.configMissing = items.config?.missing || [];
  state.hasDeepseek = hasDeepseek;
  state.hasRoom = hasRoom;
  state.obsOk = obsOk;
  state.obsSceneOk = sceneOk;
  if (goDesktop) return renderDesktopGuide(items);

  const venvPath = $('venvPath');
  if (venvPath) {
    const path = items.python?.path || '';
    venvPath.textContent = path || '未知';
    venvPath.title = path;
  }
  const resetVenv = $('btnResetVenv');
  if (resetVenv) resetVenv.disabled = !items.python?.isCustom;

  setGuideStepState('env', envReady,
    envReady
      ? '已完成：Python 就绪 · 依赖齐全'
      : `未完成：${items.python?.ok ? '依赖未装齐' : '缺少虚拟环境'}；点「一键配置环境」即可`);
  setGuideStepState('key', hasDeepseek,
    hasDeepseek
      ? '已填写：模型 API Key 已保存'
      : '未填写：点下面的链接获取 Key，再粘贴到输入框');
  let roomText = '未填写：填 live.douyin.com/ 后面的数字';
  if (hasDouyinRoom) roomText = '已填写：抖音直播间号已保存';
  else if (hasBiliRoom) roomText = '已填写：B站直播间号已保存（用 B站直播才需要）';
  setGuideStepState('room', hasRoom, roomText);
  let obsText;  if (!obsOk) obsText = '未找到：先下载 OBS；装过但没识别到就点「选择目录」';
  else if (!sceneOk) obsText = `已找到 OBS：${items.obs.text}；场景待应用，先退出 OBS；点「打开 OBS」会先保存并生成场景`;
  else obsText = '已完成：当前 OBS 场景已就绪，可以直接打开检查画面';
  setGuideStepState('obs', obsReady, obsText);
  setGuideStepState('host', hostAlive,
    hostAlive
      ? (state.hostMode === 'preview'
          ? (hasRoom
              ? '本地预览运行中：未连接直播间；切正式模式要先停止主播程序，再回这里点「启动直播」'
              : '本地预览运行中：未连接直播间，正式开播前在第 3 步填房间号')
          : '运行中：可以点「打开控制台」')
      : (hasRoom ? '未启动：点「启动直播」开播' : '未启动：可先点「本地预览」检查画面，开播前再填房间号'));

  const obsAction = $('btnGuideObsAction');
  const obsSecondary = $('btnGuideObsSecondary');
  if (obsAction) {
    obsAction.textContent = !obsOk ? '下载 OBS' : sceneOk ? '重新生成场景' : '生成 OBS 场景';
  }
  if (obsSecondary) obsSecondary.textContent = obsOk ? '打开 OBS' : '已安装？选择目录';

  renderEnvHealth({ envReady, hasDeepseek, hasRoom, obsOk, sceneOk, obsReady, hostAlive, packages: items.packages, python: items.python });
  renderEnvNext({ envReady, hasDeepseek, hasRoom, obsOk, obsReady, hostAlive, hostMode: state.hostMode });

  if (guideAuto) {
    const next = !envReady ? 'env' : !hasDeepseek ? 'key'
      : !obsReady ? 'obs' : 'host';   // 房间号不再拦路：空着也能进预览
    activateGuideStep(next, false);
  } else if (guideActive && GUIDE_KEYS.includes(guideActive)) {
    activateGuideStep(guideActive, false);
  }
}

/* 准备情况汇总：只搬运已有检查结果，不推断成功 */
const HEALTH_LABELS = { ok: '就绪', warn: '待处理', bad: '失败', idle: '未检查' };

function setHealth(id, tone, label) {
  const node = $(id);
  if (!node) return;
  node.dataset.tone = tone || 'idle';
  node.textContent = label || HEALTH_LABELS[tone] || HEALTH_LABELS.idle;
}

function renderEnvHealth(s) {
  setHealth('healthEnv', s.envReady ? 'ok' : 'warn',
    s.envReady ? '已就绪' : (s.python?.ok ? '依赖未装齐' : '未准备'));
  setHealth('healthKey', s.hasDeepseek ? 'ok' : 'warn', s.hasDeepseek ? '已配置' : '待填写');
  setHealth('healthRoom', s.hasRoom ? 'ok' : 'idle', s.hasRoom ? '已填写' : '可留空预览');
  setHealth('healthObs', s.obsReady ? 'ok' : 'warn',
    s.obsReady ? '场景就绪' : (s.obsOk ? '场景待生成' : '未找到 OBS'));
  setHealth('healthHost', s.hostAlive ? 'ok' : 'idle', s.hostAlive ? '运行中' : '未启动');
  // 分区导航上留一个状态点：OBS 没找到时不用点进去也知道要处理
  const pathsDot = $('envNavPathsDot');
  if (pathsDot) pathsDot.dataset.tone = s.obsOk ? 'ok' : 'warn';
  const foot = $('healthFoot');
  if (foot) foot.textContent = '只汇总已有检查结果，不会把路径检测当成 OBS 已连接或已推流。';
}

function renderEnvNext(s) {
  const wrap = $('envNext');
  const text = $('envNextText');
  const kicker = $('envNextKicker');
  const jump = $('btnNextStep');
  if (!wrap || !text) return;
  let target = 'host';
  let tone = 'ok';
  let message = '';
  let kickerText = '';
  if (!s.envReady) {
    target = 'env'; tone = 'warn';
    message = '点「一键配置环境」自动创建 Python 虚拟环境并安装依赖。';
  } else if (!s.hasDeepseek) {
    target = 'key'; tone = 'warn';
    message = '第 2 步：填写并保存模型接口，然后点「测试连通」确认。';
  } else if (!s.obsReady) {
    target = 'obs'; tone = 'warn';
    message = s.obsOk
      ? '第 4 步：生成 OBS 场景；生成前先退出 OBS。'
      : '第 4 步：安装 OBS，或手动选择已安装的目录。';
  } else if (s.hostAlive) {
    // 只按 start_host 真实返回的模式区分；模式未知时不下结论
    target = 'host';
    if (s.hostMode === 'preview') {
      tone = 'idle';
      kickerText = '当前状态';
      message = s.hasRoom
        ? '本地预览运行中：未连接直播间；要正式开播，先到控制台停止主播程序，再回环境页点「启动直播」。'
        : '本地预览运行中：未连接直播间；要正式开播，先在第 3 步填直播间号。';
    } else if (s.hostMode === 'live') {
      tone = 'ok';
      message = '主播程序已按正式模式启动，开播状态以控制台为准。';
    } else {
      tone = 'idle';
      kickerText = '当前状态';
      message = '主播程序已运行；启动模式未知，请到控制台查看开播状态。';
    }
  } else if (!s.hasRoom) {
    target = 'host'; tone = 'idle';
    message = '可以点「本地预览」检查画面；要正式开播，先在第 3 步填直播间号。';
  } else {
    target = 'host'; tone = 'ok';
    message = '准备就绪，可以启动直播。';
  }
  wrap.dataset.tone = tone;
  if (kicker) kicker.textContent = kickerText || (tone === 'ok' ? '当前状态' : '下一步');
  text.textContent = message;
  if (jump) {
    jump.disabled = false;
    jump.hidden = s.hostAlive;
    jump.dataset.guideTarget = target;
    // 第 1 步就在当前页，再「前往这一步」没有意义：直接给一键配置
    const direct = target === 'env';
    jump.dataset.guideAction = direct ? 'setup' : 'jump';
    jump.textContent = direct ? '一键配置环境' : (tone === 'ok' ? '查看这一步' : '前往这一步');
  }
}

function resetGuideBadge() {
  const badge = $('envGuideBadge');
  if (badge) badge.textContent = '—/5';
}

function resetGuideProgress(phase) {
  resetGuideBadge();
  // 第一次检查/上次检查的完成态不能留在步骤条和步骤说明里，否则失败时仍显示绿色勾
  const statusText = phase === 'checking' ? '检查中…' : '检查未完成，状态未知';
  for (const key of GUIDE_KEYS) setGuideStatus(key, statusText);
  for (const item of document.querySelectorAll('.stepper-item[data-guide-step]')) {
    item.classList.remove('is-done');
    const row = item.closest('li');
    if (row) row.classList.remove('is-done');
  }
}

function renderEnvChecking() {
  if (goDesktop) {
    $('previewFeedback').hidden = true;
    return showPreviewState('checking');
  }
  // 旧检查的 5/5 不能留在页签上冒充当前进度
  resetGuideProgress('checking');
  const wrap = $('envNext');
  if (wrap) wrap.dataset.tone = 'idle';
  const kicker = $('envNextKicker');
  if (kicker) kicker.textContent = '检查中';
  const text = $('envNextText');
  if (text) text.textContent = '正在重新检查环境…结果出来前不显示成功。';
  // 旧结果的目标可能已经不对了：检查期间先收起，结束再按新结果重设
  const jump = $('btnNextStep');
  if (jump) {
    jump.hidden = true;
    jump.disabled = true;
  }
  for (const id of ['healthEnv', 'healthKey', 'healthRoom', 'healthObs', 'healthHost']) {
    setHealth(id, 'idle', '检查中');
  }
  const pathsDot = $('envNavPathsDot');
  if (pathsDot) pathsDot.dataset.tone = 'idle';
  const foot = $('healthFoot');
  if (foot) foot.textContent = '正在检查环境…';
}

function renderEnvCheckFailed(message) {
  if (goDesktop) {
    state.envReady = false;
    hostProbe = null;
    return showPreviewState('blocked', message);
  }
  resetGuideProgress('failed');
  for (const id of ['healthEnv', 'healthKey', 'healthRoom', 'healthObs', 'healthHost']) {
    setHealth(id, 'idle', '未知');
  }
  const pathsDot = $('envNavPathsDot');
  if (pathsDot) pathsDot.dataset.tone = 'idle';
  const foot = $('healthFoot');
  if (foot) foot.textContent = `检查没有完成：${message || '没有返回结果'}；修好后点「重新检查」。`;
  const wrap = $('envNext');
  if (wrap) wrap.dataset.tone = 'bad';
  const kicker = $('envNextKicker');
  if (kicker) kicker.textContent = '检查失败';
  const text = $('envNextText');
  if (text) text.textContent = message || '环境检查没有返回结果，点右上角「重新检查」重试。';
  const jump = $('btnNextStep');
  if (jump) {
    jump.hidden = true;
    jump.disabled = true;
  }
  hideSetupStages();
}

// 正在一键配置 / 装依赖：横幅只说「配置中」并收起按钮，避免重复点击；
// 进度、阶段和「正在处理什么」都在下方进度卡片里。
function renderEnvSettingUp() {
  const wrap = $('envNext');
  if (wrap) wrap.dataset.tone = 'idle';
  const kicker = $('envNextKicker');
  if (kicker) kicker.textContent = '配置中';
  const text = $('envNextText');
  if (text) text.textContent = '正在配置环境：下方显示当前阶段、进度和正在处理的包。';
  const jump = $('btnNextStep');
  if (jump) {
    jump.hidden = true;
    jump.disabled = true;
  }
}

// scope：env 只写环境页的进度卡片，obs 只写 OBS 页的操作条，both（默认）两处都写。
// 环境检查/装依赖的进度不该出现在 OBS 页，生成场景的进度也不该出现在环境页。
function setProgress(pct, text, scope = 'both') {
  clearTimeout(progressHideTimer);
  const value = Math.max(0, Math.min(100, Number(pct) || 0));
  const bars = [];
  if (scope !== 'obs') bars.push(['progressWrap', 'progressFill', 'progressText']);
  if (scope !== 'env') bars.push(['obsProgressWrap', 'obsProgressFill', 'obsProgressText']);
  for (const [wrap, fill, label] of bars) {
    const box = $(wrap);
    if (!box) continue;
    box.hidden = false;
    $(fill).style.width = `${value}%`;
    $(label).textContent = text || '';
  }
  if (scope !== 'obs') {
    const main = $('progressWrap');
    if (main) main.dataset.state = value >= 100 ? 'done' : 'running';
    const percent = $('progressPct');
    if (percent) percent.textContent = `${Math.round(value)}%`;
  }
}

function hideProgress(delay = 0) {
  clearTimeout(progressHideTimer);
  progressHideTimer = setTimeout(() => {
    for (const id of ['progressWrap', 'obsProgressWrap']) {
      const box = $(id);
      if (box) box.hidden = true;
    }
    const detail = $('progressDetail');
    if (detail) {
      detail.hidden = true;
      detail.textContent = '';
    }
  }, delay);
}

function previewUnavailable() {
  return goDesktop && !['ready', 'running'].includes($('previewBanner').dataset.state);
}

function setBusy(busy) {
  $('btnRefresh').disabled = busy;
  $('btnPrimary').disabled = busy || previewUnavailable();
}

function renderCheck(d) {
  if (!d || d.error) {
    setStatus('bad', '检查失败');
    appendLog(d?.error || '检查没有返回结果', 'bad');
    renderEnvCheckFailed(d?.error || '');
    setBusy(false);
    return;
  }
  state.hostAlive = Boolean(d.items.host?.ok);
  hostProbe = state.hostAlive;   // 独立检查结果：确定在跑或确定没跑
  hideSetupStages();
  if (!goDesktop) renderSetupStepsFromCheck(d);
  renderGuide(d);
  state.primary = state.hostAlive ? 'running' : 'start';
  if (!goDesktop) {
    const depsButton = $('btnInstallDeps');
    if (depsButton) depsButton.textContent = d.items.packages?.ok ? '重装依赖' : '安装 / 修复依赖';
    $('btnPrimary').textContent = state.hostAlive ? '打开控制台' : (state.hasRoom ? '启动直播' : '本地预览');
  }

  setStatus(state.hostAlive ? 'ok' : 'idle', state.hostAlive ? '主播程序运行中' : '未启动');
  // 控制台空态跟着同一份独立证据走：检查确认没在跑就撤掉可能残留的运行卡片；
  // 检查确认在跑但还没有状态细节时写「暂不可取」，不留旧结论。
  if (!state.hostAlive) showConsoleEmpty('stopped');
  else if ($('consoleLive').hidden) showConsoleEmpty('unreachable');
  setBusy(false);
  loadPaths();
  if (document.getElementById("panel-console").classList.contains("is-active")) startPolling();
}

/* ---------- 外部程序路径 ---------- */

async function loadPaths() {
  if (!api) return;
  let d = null;
  try { d = await api.detect_paths(); } catch { return; }
  if (!d || !d.ok) return;

  for (const [kind, item] of Object.entries(d.items || {})) {
    const row = document.querySelector(`.path[data-kind="${kind}"]`);
    if (!row) continue;
    const val = row.querySelector('[data-role="path"]');
    const pick = row.querySelector('[data-action="pick"]');
    const dl = row.querySelector('[data-action="download"]');
    row.dataset.status = item.ok ? 'ok' : 'bad';

    if (item.ok) {
      val.textContent = item.path;
      val.title = item.path;
      if (pick) pick.textContent = '更换';
    } else {
      // 装好了但没自动认出来也能自己指过去，别逼着人家去下载
      val.textContent = '没找到，点「选择」指到程序目录';
      val.title = '';
      if (pick) pick.textContent = '选择';
    }
    if (dl) {
      dl.hidden = goDesktop || !!item.ok;
      dl.dataset.url = item.download || '';
    }
  }
}

function bindPaths() {
  document.querySelectorAll('#pathList .ghost-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      // 「去下载」只负责开官网；「选择/更换」永远可点，自动检测失败时也能手动指路
      if (btn.dataset.action === 'download') {
        if (btn.dataset.url) {
          const r = await api.open_url(btn.dataset.url).catch(() => null);
          if (r && !r.ok) appendLog(r.message || '打不开下载页', 'bad');
        }
        return;
      }
      const kind = btn.dataset.kind;
      btn.disabled = true;
      try {
        const r = await api.choose_folder(kind);
        if (r.ok) {
          appendLog(`已记住：${r.path}`, 'ok');
          await loadPaths();
          refresh();
        } else if (!r.cancelled) {
          appendLog(r.message || '选择失败', 'bad');
        }
      } finally {
        btn.disabled = false;
      }
    });
  });
}

/* ---------- 控制台：本地渲染，不嵌任何页面 ---------- */

const PLATFORM_STATE = {
  connected: ['已连接', 'ok'],
  connecting: ['连接中', 'warn'],
  reconnecting: ['重连中', 'warn'],
  offline: ['未开播', 'idle'],
  disabled: ['未接入', 'idle'],
};

let statusTimer = 0;
let statusSeq = 0;
let liveNow = false;
let avatarLoaded = false;
let avatarLoading = false;
let avatarRetryAt = 0;
let lastActivitySig = null;
let previewAudio = null;
let musicSyncAt = 0;

function mini(id, text, tone) {
  const el = $(id);
  if (!el) return;
  el.textContent = text;
  if (tone) el.dataset.tone = tone; else delete el.dataset.tone;
  // 卡片上的状态点也要跟着变，否则文字变绿了点还是灰的
  const card = el.closest('.card');
  if (card) {
    if (tone) card.dataset.tone = tone; else delete card.dataset.tone;
  }
}

const BLOCKER_NAME = { obs: 'OBS 未运行', platform: '平台未连接', avatar: '形象页未连接' };

// 控制台空态分三种：还没确认、确认没在跑、跑着但控制台接口读不到。
// ok:false 没有原因，只能落到「读不到」，不能落到「未启动」。
const CONSOLE_EMPTY = {
  idle: {
    title: '还没有读取主播程序状态',
    note: '切到这里会先读取一次程序状态；读不到时不会当成已停止。首次使用先在环境页完成 5 步配置。',
  },
  unknown: {
    title: '程序状态未知',
    note: '没能读到主播程序状态（接口没有返回原因）：程序可能没在运行，也可能只是暂时取不到。稍后会自动重试；也可回环境页点「重新检查」。',
  },
  unreachable: {
    title: '程序状态暂不可取',
    note: '环境检查显示主播程序在运行，但控制台状态接口暂时没有回应：开播和停止操作先不显示，稍后自动重试。',
  },
  stopped: {
    title: '主播程序未启动',
    note: '环境检查显示主播程序没有在运行。启动后这里会显示 OBS、平台、形象和开播状态；首次使用先在环境页完成 5 步配置。',
  },
};

function showConsoleEmpty(kind) {
  const copy = CONSOLE_EMPTY[kind] || CONSOLE_EMPTY.idle;
  const title = $('consoleEmptyTitle');
  const note = $('consoleEmptyNote');
  if (title) title.textContent = copy.title;
  if (note) note.textContent = goDesktop && kind === 'stopped'
    ? '在环境页点击「本地预览」，即可测试互动，无需配置模型或直播间。' : copy.note;
  const card = $('consoleLive');
  const empty = $('consoleEmpty');
  if (card) card.hidden = true;
  if (empty) empty.hidden = false;
}

// get_status 读失败（裸 ok:false 或桥接异常）：都不带原因，只说读不到；
// 这个分支自己从不写「确定停止」，也不推翻环境检查已确认的进程状态。
function renderStatusReadFailed() {
  if (hostProbe === true) {
    setStatus('warn', '运行中 · 状态暂不可取');
    showConsoleEmpty('unreachable');
    return;
  }
  if (hostProbe === false) {
    // 环境检查已给出「没在运行」的结论：侧栏保持那份结论，本分支不改写；
    // 空态跟着同一份证据走，也顺手撤掉可能残留的旧成功卡片。
    showConsoleEmpty('stopped');
    return;
  }
  setStatus('idle', '程序状态未知');
  showConsoleEmpty('unknown');
}

// get_status 能返回数据就说明程序在跑。若环境检查刚用 0.8s 探测判成「未启动」，
// 把环境页也改回运行中，避免侧栏「运行中」和健康徽章「未启动」同屏矛盾。
function syncEnvHostRunning() {
  if (hostProbe !== false) return;   // 只在检查明确说过「没在运行」时纠正
  state.hostAlive = true;
  hostProbe = true;
  state.primary = 'running';
  if (goDesktop) return showPreviewState('running');
  const primary = $('btnPrimary');
  if (primary) {
    primary.textContent = '打开控制台';
    primary.disabled = false;
  }
  setGuideStepState('host', true, '运行中：可以点「打开控制台」');
  setHealth('healthHost', 'ok', '运行中');
  renderEnvNext({
    envReady: state.envReady, hasDeepseek: state.hasDeepseek, hasRoom: state.hasRoom,
    obsOk: state.obsOk, obsReady: state.obsOk && state.obsSceneOk,
    hostAlive: true, hostMode: state.hostMode,
  });
}

// Console and games share an in-flight read, never a cached success.
let statusRequest = null;
function readHostStatus() {
  if (!api) return Promise.resolve({ ok: false });
  if (statusRequest) return statusRequest;
  let deadline;
  const read = Promise.resolve().then(() => api.get_status()).catch(() => ({ ok: false }));
  const unavailable = new Promise(resolve => {
    deadline = window.setTimeout?.(() => resolve({ ok: false }), 7000);
  });
  const request = Promise.race([read, unavailable]).finally(() => {
    window.clearTimeout?.(deadline);
    if (statusRequest === request) statusRequest = null;
  });
  statusRequest = request;
  return request;
}

async function pollStatus() {
  const card = document.querySelector('.live-card');
  const empty = $('consoleEmpty');
  const body = $('consoleLive');
  if (!api) return;

  const seq = ++statusSeq;
  const d = await readHostStatus();
  if (seq !== statusSeq) return;   // 慢请求不能覆盖新状态

  if (!d || !d.ok) {
    // 桥接没回应，或后端代理返回裸 ok:false：两种情况都没有原因，
    // 不能断言程序已退出，也不能把侧栏留在成功态。
    renderStatusReadFailed();
    return;
  }
  body.hidden = false;
  empty.hidden = true;
  syncEnvHostRunning();
  // 侧栏和环境页读的是 check()，控制台读的是 get_status()；两边同步，避免同屏一个「运行中」一个「未启动」
  setStatus('ok', '主播程序运行中');
  const program = $('runtimeProgram');
  if (program) {
    program.textContent = '主播程序运行中';
    program.dataset.tone = 'ok';
  }

  const s = d.stream || {};
  const link = d.link || {};
  // stream.live 只是会话记录（可能从上次恢复而来），
  // 真正在播还要三环齐全，否则观众其实看不到任何画面。
  const sessionLive = Boolean(s.live);
  liveNow = sessionLive && (goDesktop || Boolean(d.linkReady));
  state.linkReady = Boolean(d.linkReady);

  card.dataset.live = liveNow ? 'true' : 'false';

  if (goDesktop) {
    $('liveState').textContent = liveNow ? '彩排中' : '本地预览';
  } else if (liveNow) {
    $('liveState').textContent = '直播中';
  } else if (sessionLive) {
    $('liveState').textContent = '直播中断';
  } else {
    $('liveState').textContent = '未开播';
  }

  // 状态、时长、在线、模式合成一行，别在卡片里堆三行小灰字
  const bits = [];
  const viewers = Number(d.viewers);
  // 只在真的在播时显示人数：下播后 status 里的数字是上一次的残留
  if (liveNow && Number.isFinite(viewers) && viewers > 0) bits.push(`在线 ${viewers}`);
  const modeName = { live: '正式直播', 'dry-run': '彩排', offline: '离线测试' }[d.mode];
  if (modeName) bits.push(modeName);
  // 在播时用「·」连成状态行；没开播时模式放进括号，读起来才像一句话
  const withBits = (text, wrap = false) => {
    if (!bits.length) return text;
    return wrap ? `${text}（${bits.join(' · ')}）` : `${text} · ${bits.join(' · ')}`;
  };

  if (goDesktop) {
    const elapsed = liveNow && s.since ? Math.max(0, Math.floor((Date.now() - Date.parse(s.since)) / 60000)) : 0;
    $('liveTime').textContent = liveNow ? `本地彩排 · 已进行 ${elapsed} 分钟` : '离线测试 · 不推流';
  } else if (liveNow && s.since) {
    const mins = Math.max(0, Math.floor((Date.now() - new Date(s.since).getTime()) / 60000));
    $('liveTime').textContent = withBits(
      mins < 1 ? '刚开播' : `已播 ${Math.floor(mins / 60)} 小时 ${mins % 60} 分`);
  } else if (sessionLive) {
    $('liveTime').textContent = '直播链路中断，检查 OBS、平台和形象页';
  } else if (!d.linkReady) {
    $('liveTime').textContent = withBits('OBS、平台、形象都就绪后才能开播', true);
  } else {
    $('liveTime').textContent = withBits('准备就绪，点「开播」', true);
  }

  const st = d.bilibili || 'disabled';
  const [ptext, ptone] = PLATFORM_STATE[st] || ['断开', 'bad'];
  const pname = { bilibili: 'B站', douyin: '抖音' }[d.platform] || d.platform || '';

  if (goDesktop) mini('mObs', '未检测', 'idle');
  else mini('mObs', link.obs ? '运行中' : '未运行', link.obs ? 'ok' : 'bad');
  mini('mPlatform', st === 'disabled' ? ptext : `${pname} ${ptext}`.trim(),
    link.platform ? 'ok' : (st === 'disabled' ? 'idle' : 'bad'));
  if (goDesktop && !d.avatar_ready) mini('mAvatar', '待预览', 'idle');
  else mini('mAvatar', d.avatar_ready ? (d.speaking ? '说话中' : '就位') : '未连接', link.avatar ? 'ok' : 'bad');
  if (goDesktop && d.game_demo) mini('mGame', '离线示例', 'idle');
  else mini('mGame', d.game_stream && d.game_online ? '游戏中' : (d.game_online ? '已连接' : '未接入'),
    d.game_online ? (d.game_stream ? 'ok' : 'warn') : 'idle');
  if (gameEnv) {
    gameEnv.hostRunning = true;
    updateGameDiagnostics(d.game_diagnostics);
  }

  // 缺口提示：说清楚到底差哪一环，别让按钮状态成为谜
  const blockers = (d.blockers || []).map((k) => BLOCKER_NAME[k] || k);
  const hint = $('liveHint');
  if (goDesktop) {
    hint.hidden = Boolean(d.avatar_ready);
    hint.textContent = '请打开形象预览，或在 OBS 中加载形象页，才能听到播报。';
  } else if (blockers.length) {
    hint.hidden = false;
    hint.textContent = sessionLive
      ? `上次会话还没结束，但现在${blockers.join('、')}——观众看不到画面。`
      : `开播前还差：${blockers.join('、')}`;
  } else {
    hint.hidden = true;
  }

  const btn = $('btnLive');
  if (goDesktop) {
    btn.textContent = liveNow ? '结束彩排' : '开始彩排';
    btn.disabled = false;
    btn.dataset.mode = liveNow ? 'live' : 'start';
  } else if (liveNow) {
    // 下播是收尾动作，别用实心蓝去和「开播」抢主操作的语义
    btn.textContent = '下播';
    btn.disabled = false;
    btn.dataset.mode = 'live';
  } else if (d.linkReady) {
    btn.textContent = '开播';
    btn.disabled = false;
    btn.dataset.mode = 'start';
  } else {
    btn.textContent = '链路未就绪';
    btn.disabled = true;
    btn.dataset.mode = 'idle';
  }

  $('mDiary').textContent = s.diary ? `memory\\${s.diary.replace('/', '\\')}` : '—';
  $('mDynamic').textContent = s.dynamic || '—';

  // 主播程序起来之后形象列表才读得到；进控制台时补拉一次，失败就隔 10 秒再试。
  if (!avatarLoaded && Date.now() - avatarRetryAt > 10000) {
    avatarRetryAt = Date.now();
    loadAvatarPacks();
  }

  renderActivity(d.activity || []);
  renderGuidance(d.guidance || {});

  // 弹幕点歌会改队列，隔几秒对一次，别让面板停在旧状态
  if (Date.now() - musicSyncAt > 8000) {
    musicSyncAt = Date.now();
    loadMusic();
  }
}

const ACTIVITY_LABEL = { stream: goDesktop ? '彩排' : '直播', speech: '她说', danmaku: '弹幕', media: '素材', avatar: '形象', game: '游戏' };

function renderActivity(items) {
  const box = $('activityFeed');
  if (!box) return;
  const sig = items.map((item) => `${item.ts || 0}:${item.kind || ''}:${item.text || ''}`).join('|');
  if (sig === lastActivitySig) return;   // 轮询没新内容就不重绘
  lastActivitySig = sig;
  const scroll = box.scrollTop;

  box.replaceChildren();
  const recent = items.slice(-10).reverse();
  if (!recent.length) {
    const empty = document.createElement('li');
    empty.className = 'feed-empty';
    empty.textContent = '开播后这里会显示弹幕、她说过的话和素材生成。';
    box.appendChild(empty);
    return;
  }
  for (const item of recent) {
    const row = document.createElement('li');
    row.className = 'feed-row';
    row.dataset.kind = item.kind || '';
    const badge = document.createElement('span');
    badge.className = 'feed-badge';
    badge.textContent = ACTIVITY_LABEL[item.kind] || item.kind || '动态';
    const text = document.createElement('span');
    text.className = 'feed-text';
    text.textContent = item.text || '';
    const time = document.createElement('time');
    time.className = 'feed-time';
    time.textContent = item.ts ? new Date(item.ts * 1000).toLocaleTimeString('zh-CN', { hour12: false }) : '';
    row.append(badge, text, time);
    box.appendChild(row);
  }
  box.scrollTop = scroll;
}

function renderGuidance(g) {
  const box = $('guidanceList');
  if (!box) return;
  const items = (g && g.items) || [];
  box.replaceChildren();
  if (!items.length) {
    const row = document.createElement('div');
    row.className = 'path';
    const dot = document.createElement('span');
    dot.className = 'card-dot';
    const body = document.createElement('div');
    body.className = 'path-body';
    const text = document.createElement('span');
    text.className = 'path-value';
    text.textContent = '暂时还没有观众建议';
    body.appendChild(text);
    row.append(dot, body);
    box.appendChild(row);
    return;
  }
  for (const item of items) {
    const row = document.createElement('div');
    row.className = 'path';
    const dot = document.createElement('span');
    dot.className = 'card-dot';
    const body = document.createElement('div');
    body.className = 'path-body';
    const name = document.createElement('span');
    name.className = 'path-name';
    name.textContent = `${item.name || '观众'} · ${item.age != null ? item.age + ' 秒前' : ''}`;
    const text = document.createElement('span');
    text.className = 'path-value';
    text.textContent = item.text || '';
    body.append(name, text);
    row.append(dot, body);
    box.appendChild(row);
  }
}

function startPolling() {
  stopPolling();
  pollStatus();
  statusTimer = setInterval(pollStatus, 3000);
}

function stopPolling() {
  if (statusTimer) { clearInterval(statusTimer); statusTimer = 0; }
  ++statusSeq;
}

async function toggleLive() {
  if (!api) return;
  if (!goDesktop && !liveNow && !state.linkReady) {
    appendLog('链路未就绪，先补齐 OBS / 平台 / 形象页', 'bad');
    return;
  }
  const btn = $('btnLive');
  btn.disabled = true;
  try {
    const r = liveNow ? await api.stream('end') : goDesktop ? await startConfirmedSession() : await api.stream('start');
    if (!r?.canceled) appendLog(r?.ok ? (r.message || '彩排操作已受理，以实际状态为准。') : gameReason(r?.reason), r?.ok ? 'ok' : 'bad');
  } catch (err) {
    appendLog(`操作失败：${err}`, 'bad');
  }
  btn.disabled = false;
  window.setTimeout?.(() => { if (statusTimer) pollStatus(); }, 900);
}

/* ---------- 形象切换与手动动作 ---------- */

let avatarItems = [];

async function loadAvatarPacks() {
  if (!api || avatarLoading) return;
  const sel = $('avatarPack');
  if (!sel) return;
  avatarLoading = true;
  try {
    const r = await api.get_avatar_packs().catch(() => null);
    if (!r || !r.ok) {
      avatarLoaded = false;
      sel.innerHTML = '<option>读不到形象列表</option>';
      sel.disabled = true;
      const box = $('avatarActions');
      if (box) box.innerHTML = '';
      return;
    }
    avatarLoaded = true;
    avatarItems = r.items || [];
    sel.disabled = false;
    sel.innerHTML = avatarItems.map((it) => {
      // 非商用包必须标明，避免用户拿去做商业直播
      const warn = it.commercial ? '' : '（仅限非商用）';
      return `<option value="${esc(it.pack)}"${it.current ? ' selected' : ''}>${esc(it.name)}${warn}</option>`;
    }).join('');
    renderAvatarActions();
  } finally {
    avatarLoading = false;
  }
}

const AVATAR_ACTION_LABEL = {
  wave: '挥手', nod: '点头', dance: '跳舞', idle: '待机', think: '思考', shy: '害羞',
};

function renderAvatarActions() {
  const sel = $('avatarPack');
  const box = $('avatarActions');
  if (!sel || !box) return;
  const cur = avatarItems.find((i) => i.pack === sel.value) || avatarItems.find((i) => i.current);
  const names = (cur && cur.actions) || [];
  if (!names.length) {
    box.innerHTML = '<span class="save-hint">这个形象没有动作</span>';
    return;
  }
  box.innerHTML = names
    .map((n) => `<button type="button" class="ghost-btn" data-avatar-action="${esc(n)}">${AVATAR_ACTION_LABEL[n] || esc(n)}</button>`)
    .join('');
  box.querySelectorAll('[data-avatar-action]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      try {
        const r = await api.avatar_action(btn.dataset.avatarAction);
        appendLog((r && r.message) || '', r && r.ok ? 'ok' : 'bad');
      } finally {
        btn.disabled = false;
      }
    });
  });
}

function bindAvatarPicker() {
  const sel = $('avatarPack');
  if (!sel) return;
  sel.addEventListener('change', async () => {
    sel.disabled = true;
    try {
      const r = await api.switch_avatar_pack(sel.value);
      appendLog((r && r.message) || '', r && r.ok ? 'ok' : 'bad');
      await loadAvatarPacks();
    } finally {
      sel.disabled = false;
    }
  });
}

/* ---------- 游戏联动：只使用受控公开诊断，不从配置或端口推断运行成功 ---------- */

let gamesPageActive = false;
let gamesStatusTimer = null;
let gamesStatusSeq = 0;
let gamesPageEpoch = 0;
let gameStatusSnapshot = null;
let gameActionBusy = false;
let gameNextAction = 'setup';

const GAME_REASONS = Object.freeze({
  session_inactive: '彩排场次尚未开始', provider_unavailable: '当前没有可用的游戏插件',
  runtime_loading: '插件运行时仍在加载', runtime_failed: '插件加载失败',
  runtime_unavailable: '插件运行时不可用', permission_denied: '插件尚未获得所需授权',
  context_unavailable: '游戏或独立适配器尚未送来可靠局势', context_stale: '游戏数据已过期',
  demo_mismatch: '演示数据与当前模式不匹配', player_unavailable: '形象语音播放器尚未连接',
  game_rate_disabled: '游戏解说频率已关闭', offline_mode: '离线模式只支持固定演示，不是 AI 理解',
  model_unavailable: '模型服务不可用', voice_unavailable: '语音服务不可用',
  offer_throttled: '解说请求过于频繁', duplicate_offer: '相同局势已有解说请求',
  offer_budget_exceeded: '本轮解说预算已用完', game_rate_limited: '已达到游戏解说频率限制',
  budget_exhausted: '解说预算已用完', queue_full: '解说队列已满',
  invalid_request: '请求未通过后端校验', invalid_origin: '请求来源未通过后端校验',
  online_confirmation_required: '需要明确确认在线调用',
  queued: '已排队，尚未生成或播放', generating: '模型正在生成游戏解说',
  synthesizing: '语音正在合成', waiting_player: '等待形象播放器接收',
  playing: '正在播放，尚未收到完成回执', played: '已收到实际播放完成回执',
  generation_failed: '模型生成失败', tts_failed: '语音合成失败', playback_failed: '语音播放失败',
  playback_timeout: '等待播放回执超时', job_expired: '解说任务已过期',
  job_canceled: '解说任务已取消', queue_replaced: '任务已被新队列替换', playback_skipped: '本次播放已跳过',
  mode_mismatch: '当前主播模式不同，请明确切换并重启', unsupported: '当前后端不支持此操作',
});
const GAME_STAGES = Object.freeze({idle: '尚未请求', queued: '排队等待', generating: '生成中',
  synthesizing: '合成中', waiting_player: '等待播放器', playing: '正在播放', played: '已播放',
  blocked: '已阻塞', failed: '失败', canceled: '已取消'});
function gameReason(code) {
  return Object.hasOwn(GAME_REASONS, code) ? `${GAME_REASONS[code]} · ${code}` : '原因未知（后端未提供可识别原因）';
}
function gameText(id, value) {
  const el = $(id);
  if (el && el.textContent !== value) el.textContent = value;
}
function gameFeedback(text, tone = 'idle') {
  gameText('gameActionFeedback', text);
  if ($('gameActionFeedback')) $('gameActionFeedback').dataset.tone = tone;
}
function gameDiagnostics(data) {
  const d = data?.game_diagnostics;
  return data?.ok === true && d?.supported === true ? d : null;
}
function gameModeKnown(d) {
  return typeof d?.online === 'boolean' && typeof d?.voice_online === 'boolean';
}
function gameHasFreshData(d) {
  const now = Date.now();
  return d?.source_status === 'fresh' && Number.isFinite(d.observed_at_ms) && d.observed_at_ms > 0 &&
    d.observed_at_ms <= now && Number.isFinite(d.expires_at_ms) && d.expires_at_ms > now &&
    d.expires_at_ms >= d.observed_at_ms;
}
function gameCanNarrate(d) {
  return gameModeKnown(d) && d.online === true && d.demo === false && d.session_active === true &&
    d.runtime_status === 'loaded' && gameHasFreshData(d) && d.context_available === true &&
    d.can_narrate === true && !d.block_reason;
}
function gameLinkPart(name, stateText, detail, tone = 'idle') {
  gameText(`game${name}State`, stateText);
  gameText(`game${name}Detail`, detail);
  if ($(`game${name}Link`)) $(`game${name}Link`).dataset.tone = tone;
}
function renderGameDiagnostics(data) {
  gameStatusSnapshot = data?.ok === true ? data : null;
  const d = gameDiagnostics(data), available = data?.ok === true;
  const modeKnown = gameModeKnown(d), fresh = gameHasFreshData(d);
  const expired = d && d.expires_at_ms > 0 && d.expires_at_ms <= Date.now();
  const stage = Object.hasOwn(GAME_STAGES, d?.narration?.stage) ? d.narration.stage : '';
  const failure = stage === 'failed';
  let title = '联动状态暂不可取', note = '未取得可信主播诊断，已撤下上一轮成功状态。',
    next = '点击「刷新诊断」重试；若主播未启动，先启动所需模式。', tone = 'idle';
  gameNextAction = 'env';
  if (hostProbe === false && !available) {
    title = '主播程序未启动'; note = '程序未启动，彩排、游戏数据与语音状态均未确认。';
    next = '启动 AI 联动模式；也可去运行环境启动本地离线演示。';
  } else if (available && !d) {
    title = '当前后端尚不支持游戏联动诊断';
    note = '旧版 Python / 兼容接口未提供 game_diagnostics；不把配置、端口或空 diagnostics 当作实时状态。';
    next = '可继续编辑接入设置；请使用支持该诊断与受控解说操作的桌面后端。'; gameNextAction = 'setup';
  } else if (d) {
    note = '运行中的主播、已开始的彩排、已加载的插件、新鲜数据和已播放语音，是五件不同的事。';
    if (!modeKnown) {
      title = '在线模式未知，操作已暂停'; next = '刷新诊断确认模型与语音模式；不会按 dry-run、preview 或端口猜测。';
    } else if (d.runtime_status === 'failed' || d.block_reason === 'runtime_failed') {
      title = '游戏插件加载失败'; next = '打开插件详情，检查授权与运行失败原因；修复后再显式重启主播。'; tone = 'bad'; gameNextAction = 'detail';
    } else if (d.online === false) {
      title = '当前是离线固定演示，不是 AI 理解';
      next = '切换到 AI 联动模式，再单独开始彩排；离线固定演示不代表接通了真实游戏。'; tone = 'warn';
    } else if (d.demo === true) {
      title = '当前是合成演示数据，不是真实对局';
      next = '在线模型可处理演示样本，但不能据此验证真实游戏联动。展开接入设置，连接游戏 / 独立适配器的新鲜数据。'; gameNextAction = 'setup'; tone = 'warn';
    } else if (d.session_active !== true) {
      title = '联动彩排尚未开始'; next = '点击「开始联动彩排」建立本地场次；这不会向平台开播。';
    } else if (!d.provider_id || d.block_reason === 'provider_unavailable') {
      title = '尚未接入游戏插件'; next = '前往插件市场安装、授权并启用只读游戏适配器，再选择对应游戏。'; gameNextAction = 'plugins';
    } else if (d.runtime_status !== 'loaded') {
      title = d.runtime_status === 'loading' ? '游戏插件仍在加载' : '游戏插件尚未确认加载';
      next = '打开插件详情查看实际运行时；安装或启用不等于已经加载。'; gameNextAction = 'detail';
    } else if (!fresh || d.context_available !== true) {
      title = expired || d.source_status === 'stale' ? '游戏数据已过期' : d.source_status === 'disconnected' ? '游戏数据已断开' : '尚无新鲜、可靠的游戏局势';
      next = '游戏 / 独立适配器尚未送来新鲜数据。查看接入设置，检查地址与适配器；刷新不会代替它读取游戏。';
      gameNextAction = 'setup'; tone = 'warn';
    } else if (failure) {
      title = '最近一次游戏解说失败'; next = `${gameReason(d.narration.reason)}。查看下方实际阶段；修复服务后再手动重试。`;
      gameNextAction = ['playback_failed', 'playback_timeout'].includes(d.narration.reason) ? 'player' : 'env'; tone = 'bad';
    } else if (d.block_reason) {
      title = '联动仍有阻塞'; note = gameReason(d.block_reason);
      next = d.block_reason === 'player_unavailable' ? '前往 OBS / 形象页面，显式打开形象预览以连接语音播放器；再刷新诊断。'
        : '按下方原因检查设置；只有后端允许且数据新鲜时，才能手动解说。';
      gameNextAction = d.block_reason === 'player_unavailable' ? 'player' : 'env'; tone = 'warn';
    } else if (gameCanNarrate(d)) {
      title = '已取得可靠局势，可以解说当前局势';
      next = '手动点击「解说当前局势」；请求接受只代表排队，须等到实际播放回执。'; tone = 'ok'; gameNextAction = 'setup';
    } else {
      title = '局势可读，解说尚未就绪'; next = '后端尚未允许解说。刷新诊断或查看接入设置，不会自动调用模型。'; gameNextAction = 'setup';
    }
    if (d.block_reason && !note.includes(d.block_reason)) note += ` 当前阻塞：${gameReason(d.block_reason)}。`;
  }
  gameText('gameLinkTitle', title); gameText('gameLinkNote', note); gameText('gameNextStep', `下一步：${next}`);
  if ($('gameLinkSummary')) $('gameLinkSummary').dataset.tone = tone;
  gameText('gameModeNote', !d || !modeKnown ? '模型 / 语音在线状态未知；暂不允许开始彩排或手动解说。'
    : d.online === false ? `离线模式只是固定演示，不是 AI 对游戏的理解。${d.voice_online ? '语音为在线服务，仍可能外发文本并产生费用。' : '当前语音未标记为在线。'}`
      : `${d.demo === true ? '合成演示数据，不代表真实对局。' : ''}模型在线${d.voice_online ? ' · 语音在线' : ' · 语音本地'}；游戏是否接通仍取决于插件与数据。`);
  gameLinkPart('Session', d ? d.session_active === true ? '已开始 · 本地场次' : d.session_active === false ? '未开始' : '未知' : '未知', '主播运行不等于彩排开始', d?.session_active === true ? 'ok' : 'idle');
  gameLinkPart('Provider', !d ? '未知' : d.runtime_status === 'loaded' ? '已加载' : d.runtime_status === 'failed' ? '加载失败' : d.runtime_status === 'loading' ? '加载中' : '未确认加载',
    typeof d?.provider_name === 'string' && d.provider_name ? d.provider_name : '尚未确认当前游戏插件', d?.runtime_status === 'loaded' ? 'ok' : d?.runtime_status === 'failed' ? 'bad' : 'idle');
  const age = d?.observed_at_ms > 0 && d.observed_at_ms <= Date.now() ? `${Math.floor((Date.now() - d.observed_at_ms) / 1000)} 秒前` : '无可靠时间';
  const sourceText = !d ? '未知' : d.demo === true ? '合成演示数据' : expired || d.source_status === 'stale' ? '已过期' : d.source_status === 'disconnected' ? '已断开' : fresh ? '新鲜快照' : d.source_status === 'inactive' ? '未启用' : d.source_status === 'waiting' ? '等待数据' : '时间 / 数据未知';
  gameLinkPart('Source', sourceText, age, fresh && d?.demo === false ? 'ok' : 'idle');
  const generated = ['synthesizing', 'waiting_player', 'playing', 'played'].includes(stage);
  gameLinkPart('Generation', !d ? '尚未确认' : stage === 'generating' ? '生成中' : generated ? '已生成台词' : stage === 'failed' ? '失败' : stage === 'blocked' ? '已阻塞' : stage === 'canceled' ? '已取消' : stage === 'queued' ? '排队等待' : '尚未生成',
    d?.online === false ? '固定离线演示，不是 AI 生成' : d?.demo === true ? '模型处理的是合成演示样本' : '只认后端实际生成阶段', failure ? 'bad' : generated ? 'ok' : 'idle');
  gameLinkPart('Voice', stage === 'played' ? '已播放 · 收到回执' : stage === 'playing' ? '正在播放' : stage === 'synthesizing' ? '合成中' : stage === 'waiting_player' ? '等待播放器' : failure ? '失败 / 未确认播放' : d ? '尚未播放' : '尚未确认',
    d?.demo === true ? '演示播放，不代表 AI 理解' : '排队 / 生成均不等于已播放', stage === 'played' ? 'ok' : failure ? 'bad' : 'idle');
  gameText('gameDataAge', `数据年龄：${age}`);
  gameText('gameCharacter', typeof d?.character === 'string' && d.character ? d.character : '未知');
  gameText('gameLocation', typeof d?.location === 'string' && d.location ? d.location : '未知');
  gameText('gameContextVerdict', !d ? '未知，不能确认 AI 获得了局势' : d.online === false ? '仅固定离线演示，不是 AI 理解' : d.demo === true ? '合成演示样本，不代表真实对局；暂不验证手动实况解说' : fresh && d.context_available === true ? '当前有可靠公开快照；不代表实时战斗全貌' : '尚无可靠新鲜局势，不能据此解说');
  gameText('gameSourceCaveat', '仅展示插件公开的角色与位置；保存点 / 快照不是实时战斗值，不推测手牌、血量或敌方意图。');
  gameText('gameNarrationStage', stage ? `${d.demo === true ? '演示 · ' : ''}${GAME_STAGES[stage]} · ${stage}` : '尚未确认');
  gameText('gameNarrationText', typeof d?.narration?.text === 'string' && d.narration.text ? d.narration.text.slice(0, 1000) : '尚无可确认的游戏解说台词。');
  gameText('gameNarrationReason', d?.narration?.reason ? gameReason(d.narration.reason) : '暂无实际原因回执；排队成功不代表已经播放。');
  const at = d?.narration?.at_ms;
  gameText('gameNarrationTime', Number.isFinite(at) && at > 0 && at <= Date.now() ? `阶段回执：${new Date(at).toLocaleTimeString('zh-CN', { hour12: false })}` : '无可靠回执时间');
  const rehearse = $('btnGameRehearse'), narrate = $('btnGameNarrate'), online = $('btnGameOnline');
  if (rehearse) { rehearse.disabled = gameActionBusy || !modeKnown || !d || d.session_active === true || typeof api?.stream !== 'function'; rehearse.textContent = d?.session_active === true ? '彩排场次已开始' : d?.online === false ? '开始离线固定演示' : '开始联动彩排'; }
  if (narrate) narrate.disabled = gameActionBusy || !gameCanNarrate(d) || typeof api?.narrate_current_game !== 'function';
  if (online) {
    online.hidden = !goDesktop || (d?.online === true && modeKnown);
    online.disabled = gameActionBusy || (!available && hostProbe !== false) || (available && !d) || typeof api?.start_host !== 'function' || typeof api?.restart_host !== 'function';
    online.textContent = available || hostProbe === true ? '切换到 AI 联动模式' : '启动 AI 联动模式';
  }
  gameText('btnGameSetup', {setup: '查看接入设置', env: '前往运行环境', plugins: '打开插件市场', detail: '查看插件详情', player: '前往 OBS / 形象播放页'}[gameNextAction]);
}

async function pollGameStatus() {
  if (!gamesPageActive || !api) return;
  const seq = ++gamesStatusSeq, epoch = gamesPageEpoch;
  const data = await readHostStatus();
  if (!gamesPageActive || epoch !== gamesPageEpoch || seq !== gamesStatusSeq) return;
  renderGameDiagnostics(data);
}
function startGamePolling() {
  if (!gamesPageActive) { gamesPageActive = true; ++gamesPageEpoch; }
  renderGameDiagnostics(null);
  pollGameStatus();
  if (gamesStatusTimer) clearInterval(gamesStatusTimer);
  gamesStatusTimer = setInterval(pollGameStatus, 3000);
}
function stopGamePolling() {
  if (gamesStatusTimer) clearInterval(gamesStatusTimer);
  gamesStatusTimer = null;
  if (gamesPageActive) { ++gamesPageEpoch; ++gamesStatusSeq; statusRequest = null; }
  gamesPageActive = false;
  gameStatusSnapshot = null;
  gameFeedback('');
}

const GAME_ONLINE_WARNING = '本次操作可能将游戏摘要 / 解说文本发送给已配置的模型或在线语音服务，并可能产生费用。这里只做本地彩排，不会向平台开播。';
function confirmGameCost(d, action) {
  if (!gameModeKnown(d)) return false;
  return !(d.online || d.voice_online) || (typeof window.confirm === 'function' && window.confirm(`${action}\n\n${GAME_ONLINE_WARNING}\n是否继续？`));
}
async function startConfirmedSession(data) {
  const current = data || await readHostStatus();
  const d = gameDiagnostics(current);
  if (d?.session_active === true) return { ok: true, message: '彩排场次已开始，无需重复开始。' };
  if (!d || !gameModeKnown(d)) return { ok: false, reason: 'unsupported' };
  if (!confirmGameCost(d, '开始联动彩排？')) return { ok: false, canceled: true };
  return api.stream('start');
}
async function gameRunAction(action) {
  if (!api || gameActionBusy || !gamesPageActive) return;
  gameActionBusy = true;
  const epoch = gamesPageEpoch;
  renderGameDiagnostics(gameStatusSnapshot);
  try { await action(() => gamesPageActive && epoch === gamesPageEpoch); }
  catch { if (gamesPageActive && epoch === gamesPageEpoch) gameFeedback('操作未得到可信响应，请刷新诊断；不会视为已成功。', 'bad'); }
  finally {
    gameActionBusy = false;
    if (gamesPageActive && epoch === gamesPageEpoch) { renderGameDiagnostics(gameStatusSnapshot); await pollGameStatus(); }
  }
}
async function startGameRehearsal() {
  return gameRunAction(async currentPage => {
    const data = await readHostStatus();
    if (!currentPage()) return;
    renderGameDiagnostics(data);
    const result = await startConfirmedSession(data);
    if (!currentPage() || result?.canceled) return;
    gameFeedback(result?.ok ? '已请求开始本地彩排；以刷新后的场次状态为准，尚不代表游戏或语音已接通。' : gameReason(result?.reason), result?.ok ? 'idle' : 'bad');
  });
}
async function narrateCurrentGame() {
  return gameRunAction(async currentPage => {
    const data = await readHostStatus();
    if (!currentPage()) return;
    renderGameDiagnostics(data);
    const d = gameDiagnostics(data);
    if (!gameCanNarrate(d) || typeof api.narrate_current_game !== 'function') return gameFeedback('当前尚不能手动解说；请按上方下一步处理可靠局势与在线模式。', 'warn');
    if (!confirmGameCost(d, '解说当前局势？仅请求这一条游戏解说。')) return;
    const result = await api.narrate_current_game({ confirm_online: true });
    if (!currentPage()) return;
    gameFeedback(result?.ok && result.accepted === true ? '请求已排队，等待实际生成与播放回执；尚未播放。' : gameReason(result?.reason), result?.ok && result.accepted === true ? 'idle' : 'bad');
  });
}
async function startGameOnlineMode() {
  if (!goDesktop || !gameStatusSnapshot && hostProbe !== false) return;
  return gameRunAction(async currentPage => {
    const running = gameStatusSnapshot?.ok === true || hostProbe === true;
    if (typeof window.confirm !== 'function' || !window.confirm(`${running ? '切换到 AI 联动模式将重启主播，取消当前彩排并中断语音。' : '启动 AI 联动模式？'}\n\n${GAME_ONLINE_WARNING}\n只启动主播，不会自动开始彩排。请确认已保存模型与语音配置。`)) return;
    const result = await api[running ? 'restart_host' : 'start_host']('online', { confirm_online: true });
    if (!currentPage()) return;
    if (result?.ok === true) {
      gameConfigRestartRequired = false;
      gameStatusSnapshot = null;
      gameFeedback('AI 联动模式已请求启动。请刷新确认后，单独点击「开始联动彩排」。', 'idle');
    } else gameFeedback(gameReason(result?.reason), 'bad');
  });
}
function openGameNextStep() {
  if (gameNextAction === 'plugins') return openGameMarket();
  if (gameNextAction === 'detail') return openActiveGamePluginDetail();
  if (gameNextAction === 'player') return switchTab('obs');
  if (gameNextAction === 'env') return switchTab('env');
  if ($('gameConnectionSettings')) $('gameConnectionSettings').open = true;
  $('gameConnectionSettings')?.scrollIntoView?.({ block: 'nearest', behavior: 'instant' });
}

/* ---------- 游戏配置 ---------- */

let gamesCache = null;
let gamesKindMeta = {};
let gamesLoading = false;
let gamesLoadSeq = 0;
let gamesMetaSeq = 0;
let gamesSaving = false;
let gamesReadReady = false;
let gameConfigRestartRequired = false;
let gamesRevision = 0;
let gamesOriginalSignature = null;
let gamesPersisted = null;
let gameSelectedId = '';
let gameIdSerial = 0;
let gamePluginReturn = null;

const gamesSignature = (data) => JSON.stringify({ active: data?.active || '', games: data?.games || [] });
const cloneGames = (data) => ({ ...data, games: (data?.games || []).map(game => ({ ...game })) });
const gameRuntimeSignature = (data) => {
  const game = data?.games?.find(entry => entry.id === data.active) || {};
  return JSON.stringify([game.id, game.kind, game.baseUrl || '', game.enabled !== false]);
};

function noteGameConfigChange(data) {
  if (gameEnv?.hostRunning && gamesPersisted && gameRuntimeSignature(data) !== gameRuntimeSignature(gamesPersisted)) {
    gameConfigRestartRequired = true;
  }
}

function syncGameWriteControls() {
  const save = $('btnSaveGames'), add = $('btnAddGame'), reload = $('btnReloadGames');
  if (save) save.disabled = !gamesReadReady || gamesSaving;
  if (add) add.disabled = !gamesReadReady || (goDesktop && !Object.keys(gamesCache?.kinds || {}).length);
  if (reload) reload.disabled = gamesSaving;
}

function selectedGame() {
  if (gamesCache) return gamesCache.games?.find(game => game.id === gameSelectedId) || {};
  return gameEnv?.game || {};
}

function selectedGamePlugin() {
  const game = selectedGame();
  const metadata = gamesCache?.gameKinds || gameEnv?.gameKinds;
  return metadata ? (metadata[game.kind] || {}) : (gameEnv?.plugin || {});
}

function isPersistedGameSelected() {
  const game = selectedGame();
  const saved = gamesPersisted?.games?.find(entry => entry.id === gamesPersisted.active) || gameEnv?.game;
  return Boolean(game.id && saved && game.id === saved.id && game.kind === saved.kind
    && (game.baseUrl || '') === (saved.baseUrl || '') && (game.enabled !== false) === (saved.enabled !== false));
}

function hasSelectedGameRuntime() {
  const game = selectedGame();
  const live = gameEnv?.game;
  return isPersistedGameSelected() && live?.id === game.id && live.kind === game.kind
    && (live.baseUrl || '') === (game.baseUrl || '') && (live.enabled !== false) === (game.enabled !== false);
}

function gamesHint(text, tone = '') {
  const hint = $('gamesHint');
  if (hint) { hint.textContent = text; hint.dataset.tone = tone; }
}

function captureGameDraft() {
  if (!gamesCache) return;
  const before = gamesSignature(gamesCache);
  const card = $('gamesBody')?.querySelector('.game-card');
  const game = gamesCache.games.find(entry => entry.id === card?.dataset.id);
  if (game) {
    for (const key of ['name', 'kind', 'baseUrl', 'note']) game[key] = card.querySelector(`[data-g="${key}"]`).value;
    game.enabled = card.querySelector('[data-g="enabled"]').checked;
  }
  if (before !== gamesSignature(gamesCache)) gamesRevision += 1;
}

function gamesAreDirty() {
  captureGameDraft();
  return gamesOriginalSignature !== null && gamesSignature(gamesCache) !== gamesOriginalSignature;
}

function acceptGames(data) {
  noteGameConfigChange(data);
  gamesCache = cloneGames(data);
  gamesPersisted = cloneGames(data);
  gamesOriginalSignature = gamesSignature(data);
  renderGames(gamesCache);
}

let gameEnv = null;
let gameEnvLoadSeq = 0;

const GAME_SETUP_NOTES = {
  ets2: '需要单独运行 Funbit 遥测服务并安装对应遥测组件；本插件不捆绑外部服务。',
  ats: '需要单独运行 Funbit 遥测服务并安装对应遥测组件；美卡身份与欧卡分开校验。',
  minecraft: '读取 Java 服务端状态，不读取玩家坐标或背包；Query 默认关闭，需服务端显式支持。',
};

function updateGameDiagnostics(data) {
  const card = $('gameRuntimeCard');
  if (!card) return;
  let text = '运行状态未知', tone = 'warn';
  const matches = data && data.kind === selectedGame().kind;
  if (gamesCache && !hasSelectedGameRuntime()) text = '未作为当前配置运行；保存并设为当前后再启动主播';
  else if (!gameEnv?.hostRunning) { text = '主播未启动'; tone = ''; }
  else if (gameConfigRestartRequired) text = '配置已保存，待重启主播程序后生效；旧适配器状态不归属于本页配置';
  else if (matches) {
    if (data.demo) { text = '离线演示数据（不是游戏连接）'; tone = ''; }
    else if (data.adapter_status === 'disabled') text = '游戏采集已停用';
    else if (data.adapter_status === 'not-installed') text = '适配器未安装';
    else if (data.reader_status === 'failed' || data.adapter_status === 'create-failed') { text = '数据任务失败，请检查依赖和连接'; tone = 'bad'; }
    else if (data.stale || data.status === 'stale') text = '数据已过期，等待新数据';
    else if (data.status === 'paused') text = '游戏已暂停';
    else if (data.online === true || ['connected', 'online'].includes(data.status)) text = '适配器报告在线';
    else if (['offline', 'disconnected', 'error', 'config_error'].includes(data.status)) text = '未连接，请检查数据源与地址';
    else if (data.reader_status === 'running') text = '数据任务运行中，等待连接确认';
    // The API reports kind only, not a runtime config id or address fingerprint.
    text += '；运行配置未核验';
  }
  card.replaceChildren(gameEnvCard('适配器状态', text, tone));
}

function hasInstalledGamePlugin() {
  return pluginItems.some((item) => (item.installedType || item.type) === 'game' && item.installed);
}

function syncGameNav() {
  const nav = $('navGames');
  if (!nav) return;
  // Even an empty/uninstalled catalogue needs a stable route back to repair configs.
  nav.hidden = false;
  if (hasInstalledGamePlugin() && gameEnv === null) loadGameEnvironment();
}

function gameEnvCard(label, value, tone = '') {
  const card = document.createElement('div');
  card.className = 'game-env-card';
  const key = document.createElement('span');
  key.className = 'k';
  key.textContent = label;
  const text = document.createElement('span');
  text.className = 'v';
  text.textContent = value;
  if (tone) text.dataset.tone = tone;
  card.append(key, text);
  return card;
}

function renderGameEnvironment(env) {
  gameEnv = env;
  const hero = $('gameHero');
  if (!hero) return;
  const active = selectedGame();
  const plugin = selectedGamePlugin();
  const runtimeSelected = Boolean(active.id) && hasSelectedGameRuntime();
  if (goDesktop) {
    const empty = !active.id;
    const hasAdapter = Object.keys(gamesCache?.kinds || {}).length > 0;
    $('gamePage').classList.toggle('is-config-empty', empty);
    $('btnGamePluginDetail').hidden = empty;
    $('btnGameMarket').textContent = empty && !hasAdapter ? '去插件市场' : '更多插件';
    $('btnGameMarket').className = empty && !hasAdapter ? 'btn btn-primary' : 'ghost-btn';
    if (empty) {
      $('gameHeroTitle').textContent = hasAdapter ? '添加第一款游戏' : '还没有游戏插件';
      $('gameHeroMeta').textContent = hasAdapter
        ? '点击右上角「添加游戏」，填写 demo 即可使用离线示例。'
        : '从插件市场安装并启用游戏插件，再添加游戏配置。';
      $('gameEnvGrid').replaceChildren();
      return;
    }
  }
  $('gameHeroTitle').textContent = active.name || '未选择游戏';
  const status = plugin.name
    ? `${plugin.name} · v${plugin.version || '—'} · ${plugin.enabled ? '已启用' : '未启用'}`
    : '本页游戏的插件未安装，可前往插件市场修复';
  $('gameHeroMeta').textContent = [status, active.note || plugin.description].filter(Boolean).join(' · ');

  const grid = $('gameEnvGrid');
  grid.replaceChildren();
  const pluginCard = gameEnvCard('游戏插件', plugin.name || '未安装',
    plugin.name ? (plugin.enabled ? 'ok' : 'warn') : 'bad');
  const pluginActions = document.createElement('div');
  pluginActions.className = 'mini-actions';
  const detail = document.createElement('button');
  detail.type = 'button';
  detail.className = 'ghost-btn';
  detail.textContent = '详情';
  detail.addEventListener('click', openActiveGamePluginDetail);
  pluginActions.appendChild(detail);
  pluginCard.appendChild(pluginActions);
  grid.appendChild(pluginCard);
  const runtimeCard = document.createElement('div');
  runtimeCard.id = 'gameRuntimeCard'; grid.appendChild(runtimeCard);
  updateGameDiagnostics(env?.diagnostics);
  const setupNote = goDesktop ? (plugin.description || '使用 demo 样例，或提供带端口的本机 HTTP JSON 完整地址。')
    : (GAME_SETUP_NOTES[active.kind] || '请查看已安装插件的 README，按其协议配置数据源。');
  grid.appendChild(gameEnvCard('接入说明', setupNote));

  grid.appendChild(gameEnvCard('数据地址', active.baseUrl || '未填写', active.baseUrl ? '' : 'warn'));
  grid.appendChild(gameEnvCard('游戏能力', (plugin.capabilities || []).join('、') || '基础状态', ''));

  const hostCard = gameEnvCard('主播程序（不会启动游戏）', runtimeSelected
    ? (env?.hostRunning ? '运行中' : '未启动') : '本页未作为当前配置；设为当前并保存后才能操作',
    runtimeSelected && env?.hostRunning ? 'ok' : 'warn');
  // 稳定标识：卡片顺序会变（游戏本体卡片排在后面），按钮不该靠位置去找。
  hostCard.dataset.envCard = 'host';
  const hostAction = document.createElement('button');
  hostAction.type = 'button';
  hostAction.className = 'ghost-btn';
  hostAction.textContent = env?.hostRunning ? '重启主播程序' : '启动主播程序';
  hostAction.disabled = toolBusy || gamesSaving || !runtimeSelected || !plugin.enabled || active.enabled === false;
  const targetId = active.id;
  hostAction.addEventListener('click', async () => {
    if (!api || toolBusy || gamesSaving || selectedGame().id !== targetId) return;
    if (gamesAreDirty()) { gamesHint('请先保存游戏配置，再启动或重启主播；不会自动保存或启动游戏。', 'warn'); return; }
    if (!hasSelectedGameRuntime() || !selectedGamePlugin().enabled || selectedGame().enabled === false) {
      gamesHint('本页未作为当前配置运行，或插件/采集未启用；请显式设为当前并保存。', 'warn'); return;
    }
    if (gameEnv?.hostRunning) {
      await restartHostAction();
      await loadGameEnvironment();
      return;
    }
    toolBusy = true;
    setToolBusy(true);
    hostAction.disabled = true;
    const startingSignature = gameRuntimeSignature(gamesPersisted);
    try {
      const result = await api.start_host();
      if (result?.ok && startingSignature === gameRuntimeSignature(gamesPersisted)) gameConfigRestartRequired = false;
      appendLog(result?.message || '主播程序操作完成（不会启动游戏）', result?.ok ? 'ok' : 'bad');
      await loadGameEnvironment();
    } catch (err) {
      appendLog(`主播程序操作失败：${err}`, 'bad');
    } finally {
      toolBusy = false;
      setToolBusy(false);
      renderGameEnvironment(gameEnv);
      refresh();
    }
  });
  hostCard.appendChild(hostAction);
  grid.appendChild(hostCard);
}

async function loadGameEnvironment() {
  if (!api) return;
  const seq = ++gameEnvLoadSeq;
  try {
    const env = await api.get_game_environment();
    if (seq !== gameEnvLoadSeq) return;
    if (env && env.ok) renderGameEnvironment(env);
    else gamesHint('读不到游戏运行环境；保留本页配置，点「重新读取」重试', 'bad');
  } catch (err) {
    if (seq !== gameEnvLoadSeq) return;
    gamesHint(`读不到游戏运行环境：${err}`, 'bad');
  }
}

async function loadGamePage(force = false) {
  const loaded = await loadGames(force);
  if (loaded !== false) await loadGameEnvironment();
}

async function setupGameEnvironment() {
  if (goDesktop || !api || toolBusy) return;
  captureGameDraft();
  const plugin = selectedGamePlugin();
  const pluginId = plugin.pluginId || plugin.plugin || '';
  if (!pluginId) {
    appendLog('本页没有已安装的游戏插件；先去插件市场安装，再回来增量配环境', 'warn');
    openGameMarket();
    return;
  }
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnGameEnv');
  if (button) { button.classList.add('is-loading'); button.disabled = true; }
  appendLog(`增量配置游戏插件 ${pluginId} 的运行环境：基础 + 该插件声明的额外依赖…`, '');
  try {
    const result = await api.setup_plugin_environment(pluginId);
    appendLog((result && result.message) || '插件环境配置完成', result && result.ok ? 'ok' : 'bad');
  } catch (err) {
    appendLog(`配插件环境失败：${err}`, 'bad');
  } finally {
    if (button) { button.classList.remove('is-loading'); button.disabled = false; }
    toolBusy = false;
    setToolBusy(false);
    await loadGameEnvironment();
  }
}

function openGameMarket() {
  captureGameDraft();
  const game = selectedGame();
  gamePluginReturn = { gameId: game.id, kind: game.kind };
  $('pluginType').value = 'game';
  $('pluginSearch').value = '';
  $('pluginInstalledOnly').checked = false;
  $('pluginUpdatesOnly').checked = false;
  switchTab('plugins');
  renderPlugins();
}

async function openActiveGamePluginDetail() {
  captureGameDraft();
  const game = selectedGame();
  const plugin = selectedGamePlugin();
  const id = plugin.pluginId || plugin.plugin || '';
  if (!pluginItems.length) await loadPlugins();
  if (selectedGame().id !== game.id) return;
  const item = pluginItems.find(entry => id ? entry.id === id : (entry.installedGame?.kind || entry.game?.kind) === game.kind);
  if (item) {
    gamePluginReturn = { pluginId: item.id, gameId: game.id, kind: game.kind };
    openPluginDetail(item);
  } else {
    appendLog('还没有安装这个游戏插件，先去插件市场安装', 'warn');
    openGameMarket();
  }
}

async function openPluginGameSettings(item) {
  closePluginDetail();
  await loadGames();
  captureGameDraft();
  const kind = item.installedGame?.kind || item.game?.kind;
  const target = gamesCache?.games?.find(game => game.id === gamePluginReturn?.gameId
    && (gamePluginReturn.pluginId === item.id || game.kind === kind))
    || gamesCache?.games?.find(game => game.id === gameSelectedId && game.kind === kind)
    || gamesCache?.games?.find(game => game.kind === kind);
  if (target) selectGamePage(target.id);
  switchTab('games');
}

function gameCardHtml(g, kinds, isActive) {
  const entries = Object.entries(kinds || {});
  const installed = new Set(entries.map(([k]) => k));
  const missing = Boolean(g.kind && !installed.has(g.kind));
  let opts = entries
    .map(([k, label]) => `<option value="${esc(k)}"${k === g.kind ? ' selected' : ''}>${esc(label)}</option>`)
    .join('');
  // 下拉里只放短名字，长句提示挪到字段下面，别把选项撑成一句话
  if (missing) opts += `<option value="${esc(g.kind)}" selected>未安装（${esc(g.kind)}）</option>`;
  if (!entries.length && !g.kind) opts = '<option value="">未安装</option>';
  const disabled = entries.length ? '' : ' disabled';
  const adapterNote = missing
    ? `<p class="game-adapter-note">这个适配器的插件还没装：<button type="button" class="link-btn" data-g-market>去插件市场</button></p>`
    : '';
  return `<div class="game-card${isActive ? ' is-active' : ''}" data-id="${esc(g.id)}">
    <div class="game-top">
      <span class="game-badge" data-kind="${esc(g.kind)}">${isActive ? '当前' : '备用'}</span>
      <input class="game-name" data-g="name" value="${esc(g.name)}" placeholder="游戏名">
      <button type="button" class="ghost-btn" data-g-active ${isActive ? 'disabled' : ''}>${isActive ? '使用中' : '设为当前'}</button>
      <button type="button" class="ghost-btn" data-g-del>删除</button>
    </div>
    <div class="game-fields">
      <label>适配器<select data-g="kind"${disabled}>${opts}</select></label>
      <label>数据地址<input type="text" data-g="baseUrl" value="${esc(g.baseUrl || '')}" placeholder="${esc(gamesKindMeta[g.kind]?.defaultBaseUrl || '按插件说明填写数据地址')}"></label>
      <label class="check-row"><input type="checkbox" data-g="enabled"${g.enabled === false ? '' : ' checked'}> 启用本游戏的数据采集</label>
      <label class="game-note">备注<input type="text" data-g="note" value="${esc(g.note || '')}" placeholder="比如：需要先装对应 Mod"></label>
    </div>
    ${adapterNote}
  </div>`;
}

function renderGameTabs() {
  const tabs = $('gameTabs');
  if (!tabs) return;
  const games = gamesCache?.games || [];
  const previous = [...tabs.querySelectorAll('[data-game-tab]')];
  const sameOrder = previous.length === games.length && previous.every((tab, index) => tab.dataset.gameTab === games[index].id);
  if (!sameOrder) tabs.replaceChildren();
  tabs.setAttribute('role', 'tablist');
  for (const [index, game] of games.entries()) {
    const existing = sameOrder ? previous[index] : null;
    const tab = existing || document.createElement('button');
    tab.type = 'button'; tab.className = 'game-tab';
    tab.dataset.gameTab = game.id;
    tab.id = `game-tab-${game.id}`;
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-controls', 'gamePage');
    tab.setAttribute('aria-selected', String(game.id === gameSelectedId));
    tab.setAttribute('tabindex', game.id === gameSelectedId ? '0' : '-1');
    tab.textContent = `${game.name || game.kind || '未命名游戏'}${game.id === gamesCache.active ? ' · 当前' : ''}`;
    if (!existing) {
      tab.addEventListener('click', () => selectGamePage(game.id, true));
      tab.addEventListener('keydown', event => {
        const ids = gamesCache.games.map(entry => entry.id);
        let index = ids.indexOf(game.id);
        if (event.key === 'ArrowRight') index = (index + 1) % ids.length;
        else if (event.key === 'ArrowLeft') index = (index - 1 + ids.length) % ids.length;
        else if (event.key === 'Home') index = 0;
        else if (event.key === 'End') index = ids.length - 1;
        else return;
        event.preventDefault();
        selectGamePage(ids[index], true);
      });
      tabs.appendChild(tab);
    }
  }
  const page = $('gamePage');
  if (page) {
    page.setAttribute('role', 'tabpanel');
    if (gameSelectedId) page.setAttribute('aria-labelledby', `game-tab-${gameSelectedId}`);
    else page.removeAttribute('aria-labelledby');
  }
}

function selectGamePage(id, focus = false) {
  captureGameDraft();
  if (!gamesCache?.games.some(game => game.id === id)) return;
  gameSelectedId = id;
  renderGames(gamesCache);
  $('gamePageScroll')?.scrollTo({ top: 0 });
  const tab = [...($('gameTabs')?.querySelectorAll('[data-game-tab]') || [])].find(entry => entry.dataset.gameTab === id);
  if (focus) tab?.focus();
  tab?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}

function renderGames(data) {
  const body = $('gamesBody');
  if (!body) return;
  gamesCache = data || { active: '', games: [], kinds: {}, gameKinds: {} };
  const games = gamesCache.games || [];
  if (!games.some(game => game.id === gameSelectedId)) {
    gameSelectedId = games.find(game => game.id === gamesCache.active)?.id || games[0]?.id || '';
  }
  if (gamesOriginalSignature === null) {
    gamesOriginalSignature = gamesSignature(gamesCache);
    gamesPersisted = cloneGames(gamesCache);
  }
  gamesKindMeta = gamesCache.gameKinds || {};
  const game = games.find(entry => entry.id === gameSelectedId);
  body.innerHTML = game ? gameCardHtml(game, gamesCache.kinds || {}, game.id === gamesCache.active)
    : goDesktop ? '' : '<p class="empty-note">还没有游戏配置。添加游戏后可选择适配器；插件未安装时也可以保留并修复配置。</p><button type="button" class="ghost-btn" data-g-market>去插件市场安装游戏插件</button>';
  renderGameTabs();
  bindGameCards();
  renderGameEnvironment(gameEnv);
}

function readGamesFromDom() {
  captureGameDraft();
  return cloneGames(gamesCache || { active: '', games: [] });
}


function bindGameCards() {
  const body = $('gamesBody');
  body.querySelectorAll('[data-g-active]').forEach(btn => {
    btn.addEventListener('click', () => {
      captureGameDraft();
      const id = btn.closest('.game-card').dataset.id;
      if (gamesCache.active !== id) { gamesCache.active = id; gamesRevision += 1; }
      renderGames(gamesCache);
      gamesHint('已在草稿中设为当前；点击「保存游戏配置」后生效。', 'warn');
    });
  });
  body.querySelectorAll('[data-g]').forEach(field => {
    const update = () => {
      const card = field.closest('.game-card');
      const game = gamesCache.games.find(entry => entry.id === card.dataset.id);
      if (field.dataset.g === 'kind' && field.value !== game.kind) {
        const url = card.querySelector('[data-g="baseUrl"]');
        const oldDefault = gamesKindMeta[game.kind]?.defaultBaseUrl || '';
        const nextDefault = gamesKindMeta[field.value]?.defaultBaseUrl || '';
        if (!url.value.trim() || (oldDefault && url.value.trim() === oldDefault)) url.value = nextDefault;
        url.placeholder = nextDefault || '按插件说明填写数据地址';
      }
      captureGameDraft();
      renderGameTabs();
      renderGameEnvironment(gameEnv);
    };
    field.addEventListener('input', update);
    field.addEventListener('change', update);
  });
  body.querySelectorAll('[data-g-market]').forEach(btn => btn.addEventListener('click', openGameMarket));
  body.querySelectorAll('[data-g-del]').forEach(btn => {
    btn.addEventListener('click', () => {
      captureGameDraft();
      if (gamesCache.games.length <= 1) { appendLog('至少保留一个游戏', 'bad'); return; }
      const id = btn.closest('.game-card').dataset.id;
      const index = gamesCache.games.findIndex(game => game.id === id);
      gamesCache.games = gamesCache.games.filter(game => game.id !== id);
      if (gamesCache.active === id) gamesCache.active = gamesCache.games[0].id;
      gameSelectedId = gamesCache.games[Math.min(index, gamesCache.games.length - 1)].id;
      gamesRevision += 1;
      renderGames(gamesCache);
    });
  });
}

async function loadGames(force = false) {
  const body = $('gamesBody');
  if (!api || !body || gamesSaving) return false;
  captureGameDraft();
  if (force && gamesAreDirty() && !window.confirm('重新读取会丢弃所有游戏页的未保存修改，继续？')) return false;
  if (!force && gamesCache) return true;
  if (!force && gamesLoading) return false;
  const loadId = ++gamesLoadSeq;
  const revision = gamesRevision;
  const signature = gamesSignature(gamesCache);
  gamesLoading = true;
  try {
    if (!gamesCache) body.innerHTML = '<p class="empty-note">正在读取游戏列表…</p>';
    const result = await api.get_games();
    if (loadId !== gamesLoadSeq) return false;
    captureGameDraft();
    if (revision !== gamesRevision || signature !== gamesSignature(gamesCache)) {
      gamesHint('读取期间有新修改，已保留所有游戏草稿。', 'warn'); return false;
    }
    if (!result?.ok || !Array.isArray(result.games)) throw new Error(result?.message || '响应无效');
    gameEnvLoadSeq += 1;
    acceptGames(result);
    gamesReadReady = true;
    syncGameWriteControls();
    gamesHint('已重新读取游戏配置', 'ok');
    return true;
  } catch (err) {
    if (loadId !== gamesLoadSeq) return false;
    gamesReadReady = false;
    syncGameWriteControls();
    gamesHint(`读取游戏配置失败：${err}；已保留原有配置和草稿，读取成功前禁止写入。`, 'bad');
    if (!gamesCache) body.innerHTML = '<p class="empty-note">读不到游戏配置（games.json）；点「重新读取」重试。</p>';
    return false;
  } finally {
    if (loadId === gamesLoadSeq) gamesLoading = false;
  }
}

async function saveGames() {
  const btn = $('btnSaveGames');
  if (!api || !btn || gamesSaving || !gamesCache || !gamesReadReady) return;
  const draft = readGamesFromDom();
  const revision = gamesRevision;
  const signature = gamesSignature(draft);
  const payload = cloneGames(draft);
  payload.games = payload.games.map(game => ({ ...game,
    name: game.name.trim(), baseUrl: game.baseUrl.trim(), note: game.note.trim() }));
  gamesSaving = true;
  gamesLoadSeq += 1;
  gamesLoading = false;
  gameEnvLoadSeq += 1;
  btn.disabled = true;
  $('btnReloadGames').disabled = true;
  try {
    const result = await api.save_games(payload);
    captureGameDraft();
    if (!result?.ok || !Array.isArray(result.games)) throw new Error(result?.message || '保存失败或响应无效');
    const cleaned = { ...gamesCache, ...result };
    noteGameConfigChange(cleaned);
    gamesPersisted = cloneGames(cleaned);
    gamesOriginalSignature = gamesSignature(cleaned);
    gameEnvLoadSeq += 1;
    if (revision === gamesRevision && signature === gamesSignature(gamesCache)) {
      acceptGames(cleaned);
      gamesHint(result.message || '游戏配置已保存', 'ok');
    } else {
      gamesCache.kinds = cleaned.kinds;
      gamesCache.gameKinds = cleaned.gameKinds;
      // Metadata may change, but fields/new configs edited after the sent revision stay intact.
      renderGames(gamesCache);
      gamesHint('已保存提交时的配置；随后编辑的草稿仍未保存。', 'warn');
    }
    appendLog(result.message || '游戏配置已保存', 'ok');
    await loadGameEnvironment();
  } catch (err) {
    gamesHint(`保存游戏配置失败：${err}；所有草稿已保留。`, 'bad');
    appendLog(`保存游戏配置失败：${err}`, 'bad');
  } finally {
    gamesSaving = false;
    syncGameWriteControls();
    renderGameEnvironment(gameEnv);
  }
}

function addGame() {
  if (!gamesReadReady || !gamesCache) return;
  captureGameDraft();
  const kind = Object.keys(gamesCache.kinds || {})[0] || '';
  let id;
  do { id = `game${Date.now().toString(36)}-${++gameIdSerial}`; } while (gamesCache.games.some(game => game.id === id));
  gamesCache.games.push({ id, name: '新游戏', kind, baseUrl: gamesKindMeta[kind]?.defaultBaseUrl || '', note: '', enabled: true });
  if (!gamesCache.active) gamesCache.active = id;
  gameSelectedId = id;
  gamesRevision += 1;
  renderGames(gamesCache);
}

function bindGames() {
  syncGameWriteControls();
  $('btnSaveGames')?.addEventListener('click', saveGames);
  $('btnAddGame')?.addEventListener('click', addGame);
  $('btnReloadGames')?.addEventListener('click', () => loadGamePage(true));
  $('btnGameRefresh')?.addEventListener('click', pollGameStatus);
  $('btnGameRehearse')?.addEventListener('click', startGameRehearsal);
  $('btnGameNarrate')?.addEventListener('click', narrateCurrentGame);
  $('btnGameOnline')?.addEventListener('click', startGameOnlineMode);
  $('btnGameSetup')?.addEventListener('click', openGameNextStep);
}

/* ---------- AI 生成（画图 / 视频，贴到画面） ---------- */

function readMediaPlace() {
  const pct = (id, fallback) => {
    const el = $(id);
    const v = el ? Number(el.value) : NaN;
    return Number.isFinite(v) ? Math.min(1, Math.max(0, v / 100)) : fallback;
  };
  return { x: pct('mpX', 0.70), y: pct('mpY', 0.14), w: pct('mpW', 0.26), h: pct('mpH', 0.30), ttl: 25 };
}

function saveMediaPlace() {
  try {
    localStorage.setItem('mediaPlace', JSON.stringify({
      x: $('mpX').value, y: $('mpY').value, w: $('mpW').value, h: $('mpH').value,
    }));
  } catch (err) { /* 存不了也不影响使用 */ }
}

function loadMediaPlace() {
  try {
    const raw = localStorage.getItem('mediaPlace');
    if (!raw) return;
    const p = JSON.parse(raw);
    ['x', 'y', 'w', 'h'].forEach((k) => {
      const el = $(`mp${k.toUpperCase()}`);
      if (el && p[k] != null && p[k] !== '') el.value = p[k];
    });
  } catch (err) { /* 忽略损坏的缓存 */ }
}

async function generateMedia(kind) {
  if (!api) return;
  const input = $('mediaPrompt');
  const prompt = (input.value || '').trim();
  if (!prompt) {
    appendLog('先写想让她画什么', 'bad');
    input.focus();
    return;
  }
  const btn = kind === 'video' ? $('btnGenVideo') : $('btnGenImage');
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = kind === 'video' ? '生成中（1~2 分钟）…' : '生成中…';
  saveMediaPlace();
  try {
    const r = await api.generate_media(kind, prompt, '', readMediaPlace());
    appendLog((r && r.message) || '', r && r.ok ? 'ok' : 'bad');
    if (r && r.ok) loadMediaHistory();
  } catch (err) {
    appendLog(`生成失败：${err}`, 'bad');
  } finally {
    btn.disabled = false;
    btn.textContent = label;
  }
}

function bindMediaGen() {
  loadMediaPlace();
  const image = $('btnGenImage');
  const video = $('btnGenVideo');
  const hide = $('btnHideMedia');
  if (image) image.addEventListener('click', () => generateMedia('image'));
  if (video) video.addEventListener('click', () => generateMedia('video'));
  if (hide) {
    hide.addEventListener('click', async () => {
      if (!api) return;
      const r = await api.media_hide().catch(() => null);
      if (r && r.ok) appendLog('已收起贴图', '');
      else appendLog(`收起失败：${(r && r.message) || '主播程序没响应'}`, 'bad');
    });
  }
  ['mpX', 'mpY', 'mpW', 'mpH'].forEach((id) => {
    const el = $(id);
    if (el) el.addEventListener('change', saveMediaPlace);
  });
}

const CHAT_KIND = {
  danmaku: { label: '弹幕', button: 'btnTestChat' },
  enter: { label: '进场', button: 'btnTestEnter' },
  gift: { label: '送礼', button: 'btnTestGift' },
  like: { label: '点赞', button: 'btnTestLike' },
};

function appendChatLog(kind, name, text, ok = true) {
  const box = $('chatLog');
  if (!box) return;
  const row = document.createElement('li');
  row.dataset.tone = ok ? 'ok' : 'bad';
  const time = document.createElement('time');
  time.textContent = new Date().toLocaleTimeString('zh-CN', { hour12: false });
  const who = document.createElement('b');
  who.textContent = name;
  const what = document.createElement('span');
  what.textContent = ok ? text : (text || '投递失败');
  row.append(time, who, what);
  box.prepend(row);
  while (box.children.length > 20) box.lastElementChild.remove();
}

async function sendTestChat(kind = 'danmaku') {
  const meta = CHAT_KIND[kind] || CHAT_KIND.danmaku;
  const btn = $(meta.button);
  if (!api || (btn && btn.disabled)) return;
  const name = $('testName').value.trim() || '测试观众';
  const text = $('testText').value.trim();
  if (kind === 'danmaku' && !text) {
    appendLog('先写一条弹幕内容', 'bad');
    $('testText').focus();
    return;
  }
  if (btn) btn.disabled = true;
  try {
    const r = await api.test_chat(name, text, kind);
    if (r && r.ok) {
      appendChatLog(kind, name, kind === 'danmaku' ? text : `（${meta.label}）`);
      appendLog(`已投递：${name} ${kind === 'danmaku' ? `「${text}」` : meta.label}`, 'ok');
      if (kind === 'danmaku') $('testText').value = '';
    } else {
      appendChatLog(kind, name, (r && r.message) || '投递失败', false);
      appendLog(`投递失败：${(r && r.message) || '未知原因'}`, 'bad');
    }
  } catch (err) {
    appendChatLog(kind, name, String(err), false);
    appendLog(`投递失败：${err}`, 'bad');
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* ---------- 点歌台 ---------- */

let musicState = null;

function renderMusic() {
  const badge = $('musicBadge');
  const now = $('musicNow');
  const queue = $('musicQueue');
  if (!badge || !now || !queue) return;
  const music = musicState;
  if (!music) {
    badge.textContent = '未连接';
    return;
  }
  if (music.enabled === false) {
    badge.textContent = '未接入';
    now.replaceChildren();
    now.appendChild(Object.assign(document.createElement('p'), {
      className: 'test-tip', textContent: '点歌台没有接入，检查主播程序是否开启音乐模块。',
    }));
    return;
  }
  const list = music.queue || [];
  badge.textContent = `${list.length} 首排队`;
  now.replaceChildren();
  if (music.current) {
    const title = document.createElement('p');
    title.className = 'music-current';
    title.textContent = music.current.title || music.current.name || '未知曲目';
    const meta = document.createElement('p');
    meta.className = 'test-tip';
    meta.textContent = `${music.current.user || '控制台'} 点的${music.paused ? ' · 已暂停' : ''}`;
    now.append(title, meta);
  } else {
    const idle = document.createElement('p');
    idle.className = 'test-tip';
    idle.textContent = music.library ? '还没有点歌。弹幕发「点歌 歌名」，或在下面直接点。' : '曲库是空的，先把歌放进 dafeiyu-vtuber/music/。';
    now.appendChild(idle);
  }
  queue.replaceChildren();
  list.slice(0, 6).forEach((item, index) => {
    const row = document.createElement('div');
    row.className = 'music-queue-row';
    const num = document.createElement('i');
    num.textContent = String(index + 1);
    const name = document.createElement('span');
    name.textContent = item.title || item.name || '未知曲目';
    const user = document.createElement('em');
    user.textContent = item.user || '';
    row.append(num, name, user);
    queue.appendChild(row);
  });
  const pause = $('musicPause');
  if (pause) pause.textContent = music.paused ? '继续' : '暂停';
  const volume = $('musicVolume');
  if (volume && document.activeElement !== volume) {
    volume.value = String(Math.round((Number(music.volume) || 0) * 100));
  }
}

let musicSeq = 0;

async function loadMusic() {
  if (!api) return;
  const seq = ++musicSeq;
  const r = await api.music_state().catch(() => null);
  // 轮询的旧响应不能盖掉刚点完「下一首」的新状态
  if (seq !== musicSeq) return;
  if (!r || !r.ok) {
    const badge = $('musicBadge');
    if (badge) badge.textContent = '未连接';
    return;
  }
  musicState = r;
  renderMusic();
}

async function musicAction(action, extra = {}) {
  if (!api) return null;
  musicSeq += 1;   // 作废在途的状态轮询，免得旧队列盖回来
  const r = await api.music_action(action, extra.query || '', extra.volume).catch(() => null);
  if (!r) {
    appendLog('点歌台没响应', 'bad');
    return null;
  }
  if (r.ok === false) {
    appendLog(r.message || '点歌操作失败', 'bad');
    return r;
  }
  const { ok, message, tracks, ...rest } = r;
  musicState = { ...(musicState || {}), ...rest, ok: true };
  renderMusic();
  if (message) appendLog(message, 'ok');
  return r;
}

function bindMusic() {
  const map = {
    musicNext: ['next'],
    musicPause: null,
    musicClear: ['clear'],
    musicRescan: ['rescan'],
  };
  Object.entries(map).forEach(([id, args]) => {
    const btn = $(id);
    if (!btn) return;
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      try {
        if (id === 'musicPause') await musicAction(musicState && musicState.paused ? 'resume' : 'pause');
        else await musicAction(args[0]);
      } finally {
        btn.disabled = false;
      }
    });
  });
  const add = $('musicAdd');
  const query = $('musicQuery');
  const submit = () => {
    const value = (query && query.value || '').trim();
    if (!value) { query && query.focus(); return; }
    musicAction('add', { query: value }).then((r) => {
      if (r && r.ok !== false && query) query.value = '';
    });
  };
  if (add) add.addEventListener('click', submit);
  if (query) query.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.isComposing) submit(); });
  const volume = $('musicVolume');
  if (volume) {
    volume.addEventListener('change', () => {
      musicAction('volume', { volume: Number(volume.value) / 100 });
    });
  }
}

/* ---------- 生成历史 ---------- */

let mediaSeq = 0;

async function loadMediaHistory() {
  if (!api) return;
  const seq = ++mediaSeq;
  const r = await api.media_list().catch(() => null);
  if (seq !== mediaSeq) return;   // 旧响应不覆盖新的
  const box = $('mediaHistory');
  const count = $('mediaCount');
  if (!box) return;
  if (!r || r.ok === false) {
    // 主播程序没起来时别显示成「还没生成过」，会让人以为自己删光了
    if (count) count.textContent = '';
    box.replaceChildren(Object.assign(document.createElement('p'), {
      className: 'test-tip', textContent: (r && r.message) || '读不到生成历史，主播程序可能没在运行。',
    }));
    return;
  }
  const items = r.items || [];
  if (count) count.textContent = items.length ? `${items.length} 个` : '';
  box.replaceChildren();
  if (!items.length) {
    box.appendChild(Object.assign(document.createElement('p'), {
      className: 'test-tip', textContent: goDesktop ? '将图片或视频放入 dafeiyu-vtuber/overlay/media/，再进入控制台查看。' : '还没有生成过素材。上面画一张或出一段视频，会存在本机。',
    }));
    return;
  }
  for (const item of items) {
    const card = document.createElement('div');
    card.className = 'media-thumb-card';
    card.dataset.kind = item.kind === 'video' ? 'video' : 'image';
    let thumb;
    if (item.kind === 'video') {
      thumb = document.createElement('video');
      thumb.src = item.absUrl || item.url;
      thumb.muted = true;
      thumb.loop = true;
      thumb.playsInline = true;
      thumb.preload = 'auto';
    } else {
      thumb = document.createElement('img');
      thumb.src = item.absUrl || item.url;
      thumb.alt = '';
      thumb.loading = 'lazy';
    }
    const meta = document.createElement('div');
    meta.className = 'media-thumb-meta';
    const time = document.createElement('span');
    time.textContent = item.mtime
      ? new Date(item.mtime * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
      : '';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'link-btn';
    btn.textContent = '贴上';
    btn.addEventListener('click', async (event) => {
      event.stopPropagation();
      btn.disabled = true;
      try {
        saveMediaPlace();
        const res = await api.media_show(item.url, readMediaPlace()).catch(() => null);
        appendLog((res && res.message) || (res && res.ok ? '已贴上画面' : '贴图失败'), res && res.ok ? 'ok' : 'bad');
      } finally {
        btn.disabled = false;
      }
    });
    meta.append(time, btn);
    card.append(thumb, meta);
    box.appendChild(card);
  }
}

/* ---------- 控制台任务页签 ---------- */

// 页签只切换可见性，不销毁面板：输入、异步任务与结果都留在原节点上。
const CONSOLE_WORKS = ['creation', 'activity', 'test', 'music'];
const CONSOLE_PANELS = {
  creation: 'workCreation', activity: 'workActivity', test: 'workTest', music: 'workMusic',
};
let consoleWork = 'creation';

function selectConsoleWork(key, focus = false) {
  if (!CONSOLE_WORKS.includes(key)) return;
  consoleWork = key;
  for (const tab of document.querySelectorAll('.work-tab[data-work]')) {
    const on = tab.dataset.work === key;
    tab.classList.toggle('is-active', on);
    tab.setAttribute('aria-selected', on ? 'true' : 'false');
    tab.tabIndex = on ? 0 : -1;
  }
  for (const panel of document.querySelectorAll('.work-panel')) {
    const on = panel.id === CONSOLE_PANELS[key];
    panel.hidden = !on;
    panel.classList.toggle('is-active', on);
  }
  if (focus) {
    const node = document.querySelector(`.work-tab[data-work="${key}"]`);
    if (node) node.focus();
  }
}

function bindConsoleTabs() {
  for (const tab of document.querySelectorAll('.work-tab[data-work]')) {
    tab.addEventListener('click', () => selectConsoleWork(tab.dataset.work));
    tab.addEventListener('keydown', (event) => {
      const index = CONSOLE_WORKS.indexOf(tab.dataset.work);
      if (index < 0) return;
      let next = null;
      if (event.key === 'ArrowRight' || event.key === 'ArrowDown') next = CONSOLE_WORKS[(index + 1) % CONSOLE_WORKS.length];
      else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') next = CONSOLE_WORKS[(index - 1 + CONSOLE_WORKS.length) % CONSOLE_WORKS.length];
      else if (event.key === 'Home') next = CONSOLE_WORKS[0];
      else if (event.key === 'End') next = CONSOLE_WORKS[CONSOLE_WORKS.length - 1];
      if (!next) return;
      event.preventDefault();
      selectConsoleWork(next, true);
    });
  }
  selectConsoleWork(consoleWork);
}

function switchTab(name) {
  if (goDesktop || name !== 'settings') stopVoicePreview();
  document.querySelectorAll('.nav-item').forEach((b) => {
    const active = b.dataset.tab === name;
    b.classList.toggle('is-active', active);
    if (active) b.setAttribute('aria-current', 'page');
    else b.removeAttribute('aria-current');
  });
  document.querySelectorAll('.panel').forEach((p) => {
    p.classList.toggle('is-active', p.id === `panel-${name}`);
  });
  const panel = document.querySelector('.panel.is-active');
  if (panel) panel.scrollTop = 0;
  syncTitlebarPage(name);
  if (name !== 'games') stopGamePolling();
  if (name === 'console') {
    startPolling();
    loadMusic();
    loadMediaHistory();
  } else stopPolling();
  if (name === 'games') { startGamePolling(); loadGamePage(); }
  if (goDesktop) showRelay(name === 'obs');
  if (name === 'obs') {
    loadObs();
    requestAnimationFrame(() => renderObsPreview());
  }
  if (name === 'plugins') loadPlugins();
  if (name === 'settings') loadSettings();
}

/* ---------- 动作 ---------- */

async function refresh(manual = false) {
  if (!api || toolBusy) return;
  setBusy(true);
  setStatus('idle', '检查中');
  renderEnvChecking();
  try {
    renderCheck(await api.check());
    if (manual) appendLog('环境检查完成', 'ok');
  } catch (err) {
    setStatus('bad', '检查失败');
    // 跨线程桥接本身失败时也得把「检查中」收干净，否则健康带和下一步会一直停在未知态
    renderEnvCheckFailed(String(err));
    appendLog(String(err), 'bad');
    setBusy(false);
  }
}

async function onPrimary() {
  if (!api) return;
  if (state.primary === 'running') {
    switchTab('console');
    return;
  }
  await startHostFromEnv();
}

function appendHostDetail(detail) {
  const lines = String(detail || '').split(/\r?\n/).map((line) => line.trim())
    .filter(Boolean).slice(-8);
  for (const line of lines) {
    appendLog(line.length > 240 ? `${line.slice(0, 240)}…` : line, 'bad');
  }
}

async function startHostFromEnv() {
  if (!api || toolBusy) return;
  if (!state.envReady) {
    activateGuideStep('env');
    appendLog('先完成第 1 步：准备运行环境', 'bad');
    return;
  }
  if (!goDesktop && !state.hasDeepseek) {
    activateGuideStep('key');
    appendLog('先完成第 2 步：填写模型接口', 'bad');
    return;
  }
  // 房间号为空 ≠ 不能启动：走「本地预览」（host --offline，不连直播间、零付费）。
  // 正式开播前仍会回到第 3 步，由后端 live 校验兜底。
  const preview = goDesktop || !state.hasRoom;
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnPrimary');
  const label = button.textContent;
  button.textContent = preview ? '预览启动中…' : '启动中…';
  let result = null;
  try {
    result = await api.start_host(preview ? 'preview' : 'live');
    appendLog((result && result.message) || '', result && result.ok ? 'ok' : 'bad');
    if (!goDesktop && result?.ok && preview) {
      appendLog('提示：这是本地预览，未连接直播间；正式开播前在第 3 步填入房间号。', 'warn');
    }
    if (result && result.ok) {
      // 只认后端真实返回的模式；mode 缺失/为 null 时保持未知，不按房间号猜
      state.hostMode = (result.mode === 'preview' || result.mode === 'live') ? result.mode : null;
      avatarLoaded = false;
      loadAvatarPacks();
    } else if (result) {
      if (result.detail) appendHostDetail(result.detail);
      if (result.needsConfig) {
        if (state.configMissing.some((item) => item.includes('模型 API Key'))) {
          activateGuideStep('key');
        } else if (state.configMissing.some((item) => item.includes('直播间'))) {
          activateGuideStep('room');
        } else {
          openEnvEditor(result.message || '启动前先补全 .env');
        }
      }
    }
  } catch (err) {
    appendLog(`启动失败：${err}`, 'bad');
  } finally {
    button.textContent = label;
    toolBusy = false;
    setToolBusy(false);
  }
  if (goDesktop) {
    await refresh();
    if (result?.ok) switchTab('console');
    else {
      const feedback = $('previewFeedback');
      feedback.hidden = false;
      feedback.dataset.tone = 'bad';
      feedback.textContent = result?.message || '启动失败，请查看运行日志。';
    }
    return;
  }
  setTimeout(refresh, result && result.ok ? 2600 : 500);
}

/* ---------- 设置页 ---------- */

function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}


/* 语音试听：改完音色立刻听一句，不用等她说话 */
function ttsPreviewHtml() {
  return `<div class="field-row tts-preview-row ep-wide">
      <input id="ttsText" type="text" aria-label="试听文本" placeholder="试听文本（留空就说一句默认问候）" autocomplete="off">
      <button type="button" class="ghost-btn" id="btnTtsPreview">试听</button>
    </div>
    <p class="ep-test ep-wide" id="ttsResult" hidden></p>
    <p class="ep-tip ep-wide">${goDesktop ? '概览和设置页都按最新保存的音色和语速试听，无需重启。试听文本最多 150 字。使用 Edge 时，每次确认后才会将文本发送到微软。本地预览仍使用离线语音。' : '试听使用当前已生效的语音配置；改了 .env 后需要重启主播程序。'}</p>`;
}

function voicePreviewWarning(provider, text) {
  if (provider === 'elevenlabs') return 'ElevenLabs 按用量计费，桌面版仅保存配置，不提供试听。';
  if (!['windows', 'tone', 'edge'].includes(provider)) return '请选择支持的语音引擎并保存。';
  if ([...text].length > 150) return '试听内容最多 150 字。';
  return '';
}

function confirmVoicePreview(provider, text) {
  return provider !== 'edge' || window.confirm(`Edge 会将${text ? '本次试听文本' : '默认问候文本'}发送到微软在线语音服务。确定发送并试听？`) === true;
}

function bindTtsPreview() {
  const btn = $('btnTtsPreview');
  if (!btn) return;
  btn.addEventListener('click', () => {
    const out = $('ttsResult');
    const text = $('ttsText').value.trim();
    if (!goDesktop) return previewVoice(btn, out, () => api.tts_preview(text));
    if (!api || btn.disabled) return;
    const provider = envOriginal.TTS_PROVIDER;
    const warn = message => {
      out.hidden = false;
      out.dataset.tone = 'bad';
      out.textContent = message;
    };
    if (settingsLoading || $('btnSaveSettings').disabled) return warn('请等待设置读写完成后再试听。');
    if (provider !== $('set-env-TTS_PROVIDER')?.value || (provider === 'edge' &&
        ['EDGE_TTS_VOICE', 'EDGE_TTS_RATE'].some(key => $(`set-env-${key}`)?.value !== envOriginal[key]))) {
      return warn('语音设置有改动，请先保存或重新读取后再试听。');
    }
    const warning = voicePreviewWarning(provider, text);
    if (warning) return warn(warning);
    if (!confirmVoicePreview(provider, text)) return;
    return previewVoice(btn, out, () => api.tts_preview(text, provider));
  });
}

// 首页与设置共用一个播放器。切页后，不再播放之前发起的试听。
let voiceRequest = 0;
let clearVoiceCheck = null;
function stopVoicePreview() {
  voiceRequest += 1;
  if (previewAudio) previewAudio.pause();
  previewAudio = null;
  clearVoiceCheck?.();
  clearVoiceCheck = null;
}

// 首页只在按钮内展示进度，不能占用试播启动失败的反馈行。
async function previewSavedVoice() {
  const btn = $('btnVoiceCheck');
  if (!api || btn.disabled) return;
  stopVoicePreview();
  const request = voiceRequest;
  const caption = btn.querySelector('span');
  const label = caption.textContent;
  btn.disabled = true;
  caption.textContent = '读取中…';
  clearVoiceCheck = () => { btn.disabled = false; caption.textContent = label; };
  function finish(message) {
    if (request !== voiceRequest) return;
    stopVoicePreview();
    if (!message) return;
    const status = $('voiceCheckStatus');
    status.textContent = message;
    status.tabIndex = 0;
    clearVoiceCheck = () => { status.textContent = ''; status.removeAttribute('tabindex'); };
  }
  const failed = () => finish('试听失败，请检查语音设置和音频输出。');
  try {
    const saved = await api.get_tts_provider();
    if (request !== voiceRequest) return;
    if (saved?.ok !== true) return finish(saved?.message || '无法读取已保存的语音引擎。');
    const {provider} = saved;
    const warning = voicePreviewWarning(provider, '');
    if (warning) return finish(warning);
    if (!confirmVoicePreview(provider, '')) return finish();
    if (request !== voiceRequest) return;
    caption.textContent = '合成中…';
    const r = await api.tts_preview('', provider);
    if (request !== voiceRequest) return;
    if (!r?.ok || !r.audioUrl) return finish(r?.message || '试听合成失败。');
    const audio = new Audio(r.audioUrl);
    previewAudio = audio;
    audio.addEventListener('ended', () => finish());
    audio.addEventListener('error', failed);
    await audio.play();
    if (request === voiceRequest) caption.textContent = '播放中…';
  } catch {
    failed();
  }
}

async function previewVoice(btn, out, synthesize) {
  if (!api || btn.disabled) return;
  stopVoicePreview();
  const request = voiceRequest;
  const caption = btn.querySelector('span') || btn;
  const label = caption.textContent;
  btn.disabled = true;
  caption.textContent = '合成中…';
  out.hidden = false;
  delete out.dataset.tone;
  out.textContent = '正在合成…';
  try {
    const r = await synthesize();
    if (request !== voiceRequest) { out.hidden = true; return; }
    if (!r?.ok) {
      out.dataset.tone = 'bad';
      out.textContent = r?.message || '合成失败';
      return;
    }
    const audio = new Audio(r.audioUrl);
    previewAudio = audio;
    audio.addEventListener('ended', () => { if (previewAudio === audio) previewAudio = null; });
    await audio.play();
    if (request !== voiceRequest) return;
    out.dataset.tone = 'ok';
    out.textContent = `合成完成${r.duration ? '，' + r.duration.toFixed(1) + ' 秒' : ''}`;
  } catch (err) {
    if (request !== voiceRequest) { out.hidden = true; return; }
    out.dataset.tone = 'bad';
    out.textContent = goDesktop ? '试听失败，请检查语音设置和音频输出。' : String(err);
  } finally {
    btn.disabled = false;
    caption.textContent = label;
  }
}

/* ---------- 人格卡（系统提示词） ---------- */

function applyPersona(data) {
  const area = $('personaText');
  if (!area || !data) return;
  area.value = data.text || '';
  personaOriginal = area.value;
  const meta = $('personaPath');
  if (meta) meta.textContent = data.path || '';
  const msg = $('personaMsg');
  if (msg) {
    msg.textContent = data.exists ? '' : '文件还不存在，保存后会创建';
    delete msg.dataset.tone;
  }
}

async function loadPersona() {
  const area = $('personaText');
  if (!api || !area) return;
  const msg = $('personaMsg');
  const seq = ++personaLoadSeq;
  const before = area.value;
  const version = personaEditVersion;
  const r = await api.get_persona().catch(() => null);
  if (seq !== personaLoadSeq || area.value !== before || version !== personaEditVersion) return;
  if (!r || !r.ok) {
    personaCache = null;
    area.placeholder = (r && r.message) || '读不到人格卡';
    if (msg) { msg.textContent = (r && r.message) || ''; msg.dataset.tone = 'bad'; }
    return;
  }
  personaCache = r;
  applyPersona(r);
}

async function savePersona() {
  const area = $('personaText');
  const msg = $('personaMsg');
  if (!api || !area) return null;
  const text = area.value;
  // 空内容绝不写入：读取失败时编辑框是空的，此时保存会把整张角色卡清空。
  if (!text.trim()) {
    if (msg && $('personaPath').textContent) {
      msg.textContent = '角色卡内容是空的，已跳过保存';
      msg.dataset.tone = 'bad';
    }
    return null;
  }
  const original = await api.get_persona().catch(() => null);
  // 只有确认读到了原文、且内容没变，才跳过；读不到就照常写（否则用户改的会丢）
  if (original && original.ok && original.text === text) {
    personaOriginal = text;
    return null;
  }
  const r = await api.save_persona(text);
  if (msg) {
    msg.textContent = (r && r.message) || '';
    msg.dataset.tone = r && r.ok ? 'ok' : 'bad';
  }
  if (r && r.ok) {
    personaOriginal = text;
    // 同步缓存：否则切回设置页时 applyPersona 会用旧文本覆盖编辑框。
    personaCache = { ...(personaCache || original || {}), ok: true, text, exists: true };
  }
  appendLog(r && r.ok ? '人格卡已保存，下一句生效' : `人格卡保存失败：${(r && r.message) || ''}`,
            r && r.ok ? 'ok' : 'bad');
  return r;
}

/* ---------- 多模型端点列表 ---------- */


function epRowHtml(ep, idx) {
  // 「已设置」是状态，不该只在 placeholder 里活一次：提成 label 里的小字，输入后也还在
  const keyPh = ep.apiKeySet ? '留空则不修改' : '粘贴 Key';
  const keyBadge = ep.apiKeySet ? `<em class="hint">已设置 ${esc(ep.apiKeyTail || '')}</em>` : '';
  return `<div class="ep-row" data-idx="${idx}" data-endpoint-id="${esc(ep.id || '')}">
    <div class="ep-head">
      <span class="ep-index">${idx + 1}</span>
      <input class="ep-name" data-ep="name" value="${esc(ep.name || '')}" placeholder="备注名（自定义）">
      <button type="button" class="ghost-btn" data-ep-del>删除</button>
    </div>
    <div class="ep-fields">
      <label><span>接口地址</span><input type="text" data-ep="baseUrl" value="${esc(ep.baseUrl || '')}" placeholder="https://api.openai.com/v1"></label>
      <label><span>API Key${keyBadge}</span><input data-ep="apiKey" data-api-key-set="${Boolean(ep.apiKeySet)}" data-api-key-tail="${esc(ep.apiKeyTail || '')}" type="password" value="${esc(ep.apiKey || '')}" placeholder="${keyPh}" autocomplete="new-password"></label>
      <label><span>模型</span><input type="text" data-ep="model" value="${esc(ep.model || '')}" placeholder="gpt-4o-mini"></label>
    </div>
    ${goDesktop ? '' : '<div class="ep-actions"><button type="button" class="ghost-btn" data-ep-test>测试连通</button></div>'}
    <p class="ep-test" data-ep-result hidden></p>
  </div>`;
}

function renderEndpointList(items) {
  // 一个都没有时也放一行空表单：新用户打开设置就能直接填，
  // 不用先猜「+ 添加模型」才是入口。
  const list = items && items.length
    ? items
    : [{ name: '', baseUrl: '', model: '', apiKeySet: false, apiKeyTail: '' }];
  const rows = list.map((ep, i) => epRowHtml(ep, i)).join('');
  return `<div class="ep-list" id="epList">${rows}</div>
    <button type="button" class="ghost-btn ep-add" id="epAdd">+ 添加模型</button>
    <p class="ep-tip">按上面顺序依次尝试，某个限流或报错就自动换下一个。Key 留空表示不修改。</p>`;
}

/* 从 DOM 里读当前列表（保存和增删都以它为准） */
function readEndpoints() {
  return [...document.querySelectorAll('.ep-row')].map((row) => ({
    id: row.dataset.endpointId || '',
    apiKeySet: row.querySelector('[data-ep="apiKey"]').dataset.apiKeySet === 'true',
    apiKeyTail: row.querySelector('[data-ep="apiKey"]').dataset.apiKeyTail || '',
    name: row.querySelector('[data-ep="name"]').value.trim(),
    baseUrl: row.querySelector('[data-ep="baseUrl"]').value.trim(),
    apiKey: row.querySelector('[data-ep="apiKey"]').value.trim(),
    model: row.querySelector('[data-ep="model"]').value.trim(),
  }));
}

function renumberEndpoints() {
  document.querySelectorAll('.ep-row').forEach((row, i) => {
    row.dataset.idx = i;
    const badge = row.querySelector('.ep-index');
    if (badge) badge.textContent = i + 1;
  });
}

function bindEndpoints() {
  const add = $('epAdd');
  if (add) {
    add.addEventListener('click', () => {
      const list = $('epList');
      if (!list) return;
      const current = readEndpoints();
      current.push({ name: '', baseUrl: '', apiKey: '', model: '' });
      list.innerHTML = current.map((ep, i) => epRowHtml(ep, i)).join('');
      bindEndpointActions();
      const rows = list.querySelectorAll('.ep-row');
      const last = rows[rows.length - 1];
      if (last) last.querySelector('[data-ep="baseUrl"]').focus();
    });
  }
  bindEndpointActions();
}

function bindEndpointActions() {
  document.querySelectorAll('[data-ep-del]').forEach((btn) => {
    btn.onclick = () => {
      const row = btn.closest('.ep-row');
      if (!row) return;
      const list = $('epList');
      if (list.querySelectorAll('.ep-row').length <= 1) {
        appendLog('至少保留一个模型端点', 'bad');
        return;
      }
      const saved = readEndpoints();
      const idx = Number(row.dataset.idx);
      saved.splice(idx, 1);
      list.innerHTML = saved.map((ep, i) => epRowHtml(ep, i)).join('');
      bindEndpointActions();
    };
  });

  document.querySelectorAll('[data-ep-test]').forEach((btn) => {
    btn.onclick = async () => {
      const row = btn.closest('.ep-row');
      const out = row.querySelector('[data-ep-result]');
      const base = row.querySelector('[data-ep="baseUrl"]').value.trim();
      const key = row.querySelector('[data-ep="apiKey"]').value.trim();
      const model = row.querySelector('[data-ep="model"]').value.trim();
      if (!base || !model) {
        out.hidden = false;
        out.dataset.tone = 'bad';
        out.textContent = '先填接口地址和模型';
        return;
      }
      const label = btn.textContent;
      btn.disabled = true;
      btn.textContent = '测试中…';
      out.hidden = false;
      out.dataset.tone = 'idle';
      out.textContent = '正在请求…';
      try {
        // 直接打模型端点：不用先启动主播程序，改完模型名就能验
        const r = await api.test_llm(base, key, model);
        if (r && r.ok) {
          out.dataset.tone = 'ok';
          out.textContent = `${r.message}${r.reply ? '　回复：' + r.reply : ''}`;
        } else {
          out.dataset.tone = 'bad';
          out.textContent = (r && r.message) || '测试失败';
        }
      } catch (err) {
        out.dataset.tone = 'bad';
        out.textContent = String(err);
      } finally {
        btn.disabled = false;
        btn.textContent = label;
      }
    };
  });
}

function fieldHtml(f, scope) {
  const id = `set-${scope}-${f.key}`;
  const label = `<span>${esc(f.name)}${f.secret && f.set ? '<em class="hint">已设置 ' + esc(f.value) + '</em>' : ''}</span>`;

  if (f.kind === 'select') {
    // Go 已返回桌面默认值；被过滤的引擎不能冒充有效选项。Python 保留原缺省值。
    const selected = f.value || (!goDesktop && f.key === 'TTS_PROVIDER' ? 'elevenlabs' : '');
    const invalid = goDesktop && f.key === 'TTS_PROVIDER' && !selected
      ? '<option value="" selected disabled>引擎无效，请重新选择</option>' : '';
    // choices 可以是纯字符串，也可以是 {value,label}：协议要显示中文，存进去必须是 systemone。
    const opts = (f.choices || [])
      .map((c) => (typeof c === 'object'
        ? `<option value="${esc(c.value)}"${c.value === selected ? ' selected' : ''}>${esc(c.label)}</option>`
        : `<option value="${esc(c)}"${c === selected ? ' selected' : ''}>${esc(c)}</option>`))
      .join('');
    return `<label class="set-field" for="${id}">${label}<select id="${id}" data-scope="${scope}" data-key="${esc(f.key)}">${invalid}${opts}</select></label>`;
  }

  // 抖音直播间：允许整段分享文案粘贴，额外给个「验证」按钮即时看能否认出房间
  if (!goDesktop && f.key === 'DOUYIN_ROOM_ID') {
    return `<label class="set-field is-wide" for="${id}">${label}
      <div class="field-row">
        <input id="${id}" data-scope="${scope}" data-key="${esc(f.key)}" type="text"
               value="${esc(f.value)}" placeholder="粘贴直播间分享链接，或直接填房间号"
               autocomplete="off" spellcheck="false">
        <button type="button" class="ghost-btn" data-douyin-check>验证</button>
      </div>
      <em class="field-help" data-help>分享文案整段粘进来也行，会自动摘出链接</em>
    </label>`;
  }

  // 密钥框永远留空：提交空值表示「不修改」，避免一次保存把 key 抹掉
  const type = f.secret ? 'password' : 'text';
  const val = f.secret ? '' : esc(f.value);
  const ph = f.secret ? (f.set ? '留空则不修改' : '未设置，粘贴到这里') : '';
  return `<label class="set-field" for="${id}">${label}<input id="${id}" data-scope="${scope}" data-key="${esc(f.key)}" type="${type}" value="${val}" placeholder="${esc(ph)}" autocomplete="off" spellcheck="false"></label>`;
}

let settingsCache = null;   // { env } —— 上次成功读取的结果
let personaCache = null;    // { text, path, exists }
let envOriginal = {};       // 渲染时的字段值：保存时只提交真正改过的项
let settingsLoading = false;
let settingsLoadSeq = 0;
let settingsOriginalSignature = null;
let originalEndpoints = '';
let settingsEditVersion = 0;
let personaLoadSeq = 0;
let personaEditVersion = 0;
let personaOriginal = '';

function settingsDirty() {
  return (settingsOriginalSignature !== null && settingsFormSignature(false) !== settingsOriginalSignature)
    || ($('personaText') && $('personaText').value !== personaOriginal);
}

function setSettingsEditorVisible(visible) {
  const editor = $('settingsEditor');
  if (editor) editor.hidden = !visible;
  if (!visible) {
    const nav = $('settingsNav');
    if (nav) { nav.replaceChildren(); nav.hidden = true; }
  }
}

function renderSettingsNavigation(sections) {
  const nav = $('settingsNav');
  if (!nav) return;
  nav.replaceChildren();
  for (const [index, section] of sections.entries()) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = section.label;
    button.setAttribute('aria-controls', section.target);
    if (index === 0) button.setAttribute('aria-current', 'location');
    button.addEventListener('click', () => {
      const target = $(section.target);
      if (!target || target.closest('[hidden]')) return;
      nav.querySelectorAll('button').forEach((item) => item.removeAttribute('aria-current'));
      button.setAttribute('aria-current', 'location');
      const reducedMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      target.scrollIntoView({ behavior: reducedMotion ? 'auto' : 'smooth', block: 'start' });
      target.focus({ preventScroll: true });
    });
    nav.appendChild(button);
  }
  nav.hidden = sections.length === 0;
}

async function loadSettings(force = false, saved = false) {
  const body = $('settingsBody');
  if (!api) return;

  // 页面已经渲染过就直接返回。不能每次切页签都重建 DOM，
  // 否则用户没保存的修改会被服务端旧值覆盖。要刷新请点「重新读取」。
  if (!force && body.querySelector('.set-group')) return;
  if (!force && settingsLoading) return;   // 预取还没回来时不要再发一个请求
  if (!force && settingsCache) {
    setSettingsEditorVisible(true);
    renderSettingsBody(settingsCache.env);
    if (personaCache) applyPersona(personaCache);
    else loadPersona();
    return;
  }

  if (force && !saved && settingsDirty()
      && !window.confirm('设置有未保存的修改，重新读取会丢弃这些修改，继续？')) return;
  const beforeSignature = settingsFormSignature();
  const version = settingsEditVersion + personaEditVersion;
  const loadId = ++settingsLoadSeq;
  settingsLoading = true;
  $('btnSaveSettings').disabled = true;
  try {
    // 只在完全没有内容时才放占位。已经渲染过就保留旧内容，
    // 等新数据到了再整体替换——否则会出现「配置区被清空、人格卡还留着上次内容」
    // 这种半渲染状态，用户看到的就是闪一下。
    if (!body.querySelector('.set-group')) {
      body.innerHTML = '<p class="empty-note">正在读取配置…</p>';
    }

    const env = await api.get_env_config().catch(() => null);
    // 用户点了「重新读取」或又触发一次加载时，旧结果不能再覆盖新结果。
    if (loadId !== settingsLoadSeq || settingsFormSignature() !== beforeSignature
        || version !== settingsEditVersion + personaEditVersion) return;
    if (!env || !env.ok) {
      // 配置现在直接读文件，不依赖主播程序；走到这里说明 .env 真的读不出来。
      setSettingsEditorVisible(false);
      body.innerHTML = `<div class="empty">
          <p class="empty-title">读不到配置</p>
          <p class="empty-note">配置直接来自本地 .env / 人格卡文件，无需启动主播程序。当前读不出来，点重新读取重试；仍失败请检查 dafeiyu-vtuber 目录是否可读。</p>
          <button class="btn btn-primary" type="button" id="btnSettingsRetry">重新读取设置</button>
          <button class="ghost-btn" type="button" id="btnStartHere">去环境页</button>
        </div>`;
      $('btnStartHere').addEventListener('click', () => switchTab('env'));
      $('btnSettingsRetry').addEventListener('click', () => loadSettings(true));
      const saveBtn = $('btnSaveSettings');
      if (saveBtn) { saveBtn.disabled = true; saveBtn.title = '配置读不出来'; }
      settingsCache = null;
      return;
    }

    settingsCache = { env };
    setSettingsEditorVisible(true);

    renderSettingsBody(env);
    personaCache = null;   // 强制刷新一次人格卡
    loadPersona();
  } finally {
    if (loadId === settingsLoadSeq) {
      settingsLoading = false;
      $('btnSaveSettings').disabled = !body.querySelector('.set-group');
    }
  }
}

/* 语音组：Edge 和 ElevenLabs 的字段分开，选了哪个引擎才显示哪组 */
function ttsGroupHtml(fields) {
  const list = fields || [];
  const provider = list.find((f) => f.key === 'TTS_PROVIDER');
  const current = String(provider?.value || (goDesktop ? '' : 'edge')).toLowerCase();
  const edge = list.filter((f) => f.key.startsWith('EDGE_'));
  const eleven = list.filter((f) => f.key.startsWith('ELEVENLABS_'));
  const common = list.filter((f) => f !== provider && !f.key.startsWith('EDGE_') && !f.key.startsWith('ELEVENLABS_'));
  const group = (engine, title, items, hint) => (items.length ? `<div class="tts-sub" data-engine="${engine}"${current === engine ? '' : ' hidden'}>
      <span class="tts-sub-title">${title}<em>${hint}</em></span>
      <div class="tts-sub-fields">${items.map((f) => fieldHtml(f, 'env')).join('')}</div>
    </div>` : '');
  return [
    provider ? fieldHtml(provider, 'env') : '',
    ...common.map((f) => fieldHtml(f, 'env')),
    group('edge', 'Edge TTS', edge, '微软在线神经语音；需 Python 和网络，不用系统语音'),
    group('elevenlabs', 'ElevenLabs', eleven, goDesktop ? '按用量计费，桌面版仅保存配置，不提供试听' : '音色更自然，按字符计费'),
    ttsPreviewHtml(),
  ].join('');
}

function bindTtsProvider() {
  const select = document.querySelector('#settingsBody [data-key="TTS_PROVIDER"]');
  if (!select) return;
  const sync = () => {
    const value = String(select.value || '').toLowerCase();
    document.querySelectorAll('#settingsBody .tts-sub').forEach((node) => {
      node.hidden = node.dataset.engine !== value;
    });
  };
  select.addEventListener('change', sync);
  sync();
}

function renderSettingsBody(env) {
  const body = $('settingsBody');
  if (!body || !env) return;

  const saveBtn = $('btnSaveSettings');
  if (saveBtn) { saveBtn.disabled = false; saveBtn.title = ''; }

  let html = '';
  const sections = [];
  for (const g of env.groups || []) {
    sections.push({ target: `settingsGroup-${g.id}`, label: g.id === 'ai' ? '模型' : g.label });
    // 「主播 AI」整组换成可增删的模型列表；「语音」按引擎分块；其余照字段排
    const inner = g.id === 'ai'
      ? renderEndpointList(env.endpoints)
      : g.id === 'tts'
        ? ttsGroupHtml(g.fields)
        : (g.fields || []).map((f) => fieldHtml(f, 'env')).join('');
    html += `<div class="set-group" id="settingsGroup-${esc(g.id)}" tabindex="-1" role="region" aria-labelledby="settingsTitle-${esc(g.id)}">
      <div class="set-head"><h3 id="settingsTitle-${esc(g.id)}">${esc(g.label)}</h3><p>${esc(g.hint || '')}</p></div>
      <div class="set-fields">${inner}</div>
    </div>`;
  }

  body.innerHTML = html;
  if ($('settingsEditor') && !$('settingsEditor').hidden) {
    sections.push({ target: 'settingsEditor', label: '人格' });
  }
  renderSettingsNavigation(sections);
  bindEndpoints();
  bindTtsPreview();
  bindTtsProvider();
  if (!goDesktop) bindDouyinCheck();

  // 只提交用户改过的非密钥字段：打开设置页再点保存，
  // 不该把没填过的 TTS_PROVIDER 顺手写成一个隐式默认值。
  envOriginal = {};
  body.querySelectorAll('[data-scope="env"][data-key]').forEach((node) => {
    envOriginal[node.dataset.key] = node.type === 'password' ? null : node.value;
  });
  settingsOriginalSignature = settingsFormSignature(false);
  if (goDesktop) originalEndpoints = JSON.stringify(readEndpoints());
}

/* 抖音直播间的「验证」：粘贴完立刻试解析，不用等重启才发现连错房间 */
function bindDouyinCheck() {
  document.querySelectorAll('[data-douyin-check]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const input = btn.closest('.field-row')?.querySelector('input');
      const help = btn.closest('.set-field')?.querySelector('.field-help');
      if (!input || !api) return;

      const label = btn.textContent;
      btn.disabled = true;
      btn.textContent = '解析中…';
      if (help) { help.textContent = '正在请求抖音…'; delete help.dataset.tone; }

      try {
        const r = await api.check_douyin(input.value);
        if (r && r.ok) {
          btn.textContent = '识别成功';
          if (help) { help.textContent = `内部房间 ID：${r.roomId}`; help.dataset.tone = 'ok'; }
          appendLog(`直播间识别成功 → ${r.roomId}`, 'ok');
        } else {
          btn.textContent = '未识别';
          let msg = (r && r.message) || '识别失败';
          // 纯数字是外显房间号，得爬直播页才能换出内部 id，页面一改版就失效；
          // 分享链接走的是另一条路径，稳得多。
          if (/^\d+$/.test((input.value || '').trim())) {
            msg += '，建议改用分享链接';
          }
          if (help) { help.textContent = msg; help.dataset.tone = 'bad'; }
          appendLog(`直播间识别失败：${msg}`, 'bad');
        }
      } catch (err) {
        if (help) { help.textContent = String(err); help.dataset.tone = 'bad'; }
      } finally {
        btn.disabled = false;
        setTimeout(() => { btn.textContent = label; }, 2600);
      }
    });
  });
}

function settingsFormSignature(includePersona = true) {
  const fields = [...document.querySelectorAll('#settingsBody [data-scope][data-key]')]
    .map((node) => [node.dataset.scope, node.dataset.key, node.value]);
  const endpoints = [...document.querySelectorAll('.ep-row')].map((row) => {
    const get = (key) => {
      const node = row.querySelector(`[data-ep="${key}"]`);
      return node ? node.value : '';
    };
    return { name: get('name'), baseUrl: get('baseUrl'), model: get('model'), apiKey: get('apiKey') };
  });
  return JSON.stringify({
    fields,
    endpoints,
    persona: includePersona && $('personaText') ? $('personaText').value : '',
  });
}

async function saveSettings() {
  if (!api || settingsLoading) return;
  const btn = $('btnSaveSettings');
  btn.disabled = true;
  const env = {};

  document.querySelectorAll('#settingsBody [data-key]').forEach((el) => {
    const v = el.value.trim();
    const key = el.dataset.key;
    const secret = el.type === 'password';
    if (secret) { if (v) env[key] = v; return; }   // 密钥留空 = 不修改
    if (Object.prototype.hasOwnProperty.call(envOriginal, key) && envOriginal[key] === v) return;
    env[key] = v;                           // 非密钥空串 = 清除写错的值
  });

  // 模型端点列表：每一行单独校验。不能只看「整张表里有没有一个 key」——
  // 老端点有 key、新加的那行没填时，服务端会静默丢掉新端点。
  const epRows = [...document.querySelectorAll('.ep-row')];
  if (epRows.length) {
    const all = readEndpoints();
    const existingEndpoints = (settingsCache && settingsCache.env && settingsCache.env.endpoints) || [];
    const touched = all.some((item) => item.baseUrl || item.model || item.apiKey);
    // 还没有任何模型端点、用户也没碰这一段时，不要因为它是空的就
    // 挡住「只改直播间/语音」的保存。
    if ((touched || existingEndpoints.length) && (!goDesktop || JSON.stringify(all) !== originalEndpoints)) {
      const items = [];
      for (let i = 0; i < all.length; i += 1) {
        const item = all[i];
        if (!item.baseUrl || !item.model) {
          if (goDesktop && (item.id || item.name || item.baseUrl || item.apiKey || item.model)) {
            $('saveHint').textContent = `请补全第 ${i + 1} 个端点的地址和模型名，或删除这一行。`;
            btn.disabled = false;
            return;
          }
          continue;
        }
        const existing = item.apiKeySet;
        if (!item.apiKey && !existing) {
          if (goDesktop) $('saveHint').textContent = `第 ${i + 1} 个端点还没填 API Key`;
          appendLog(`第 ${i + 1} 个模型端点还没填 API Key`, 'bad');
          btn.disabled = false;
          return;
        }
        const { apiKeySet, apiKeyTail, ...payload } = item;
        items.push(payload);
      }
      if (!items.length) {
        if (goDesktop) $('saveHint').textContent = '请保留至少一个有效的端点。';
        appendLog('至少要有一个填好接口地址和模型的端点', 'bad');
        btn.disabled = false;
        return;
      }
      env.endpoints = items;
    }
  }

  const beforeSignature = settingsFormSignature();
  const done = [];
  let failed = false;
  let reloadAfterSave = false;
  try {
    if (Object.keys(env).length) {
      const r = await api.save_env_config(env);
      if (goDesktop && r.ok) {
        envFormLoaded = false;
        await refresh();
      }
      if (!r.ok) failed = true;
      done.push(r.ok ? '用户配置已保存' : `用户配置：${r.message}`);
      if (r.ok) appendLog(goDesktop ? r.message : '用户配置已保存，重启主播程序后生效', 'ok');
      else appendLog(`保存失败：${r.message}`, 'bad');
    }
    const persona = await savePersona();   // 人格卡单独保存，改了就立刻生效
    if (persona && !persona.ok) failed = true;
    if (goDesktop) {
      if (persona) done.push(persona.message || (persona.ok ? '人格卡已保存' : '人格卡保存失败'));
      $('saveHint').textContent = done.join('；') || '没有改动';
    }
    if (!done.length && !persona) appendLog('没有改动', '');
    if (failed) {
      appendLog('保存未全部成功，当前输入已保留', 'bad');
    } else {
      reloadAfterSave = settingsFormSignature() === beforeSignature;
      if (reloadAfterSave) {
        settingsCache = null;  // 全部成功且表单没再变，才让下次进入设置页重新读取
      } else {
        appendLog('保存期间表单有新改动，未自动刷新', 'warn');
      }
    }
  } catch (err) {
    failed = true;
    appendLog(`保存失败：${err}`, 'bad');
  } finally {
    btn.disabled = false;
    // 失败或保存期间又改了表单时不重读，避免清空当前输入。
    if (reloadAfterSave) loadSettings(true, true);
  }
}

/* ---------- 网络与服务 ---------- */

// 两个面板共用配置文件，但只能提交各自表单读取时的版本。
let networkRevision = '';
let networkLoadSeq = 0;

function setNetworkModeState() {
  const proxy = $('netMode').value === 'proxy';
  for (const id of ['netHost', 'netPort']) {
    const node = $(id);
    if (node) node.disabled = !proxy;
  }
  const custom = $('netPipSource') && $('netPipSource').value === 'custom';
  const url = $('netPipUrl');
  if (url) url.disabled = !custom;
}

function fillNetwork(data) {
  if (!data || !data.network) return;
  if (goDesktop) networkRevision = data.revision || '';
  $('netMode').value = data.network.mode || 'system';
  $('netHost').value = data.network.host || '127.0.0.1';
  $('netPort').value = data.network.port || 7897;
  if ($('netPipSource')) $('netPipSource').value = data.network.pip_source || 'tsinghua';
  if ($('netPipUrl')) $('netPipUrl').value = data.network.pip_url || '';
  $('serverPort').value = (data.server && data.server.port) || data.currentPort || 8765;
  setNetworkModeState();
  const hint = $('netHint');
  if (hint) {
    if (data.restartRequired) hint.textContent = `已保存服务端口 ${data.server.port}，重启主播程序后生效`;
    else if (data.hostRunning) hint.textContent = `当前服务端口 ${data.currentPort || ''}`;
    else hint.textContent = '保存后下次启动生效';
  }
}

async function loadNetwork() {
  if (!api) return;
  const hint = $('netHint');
  if (goDesktop) {
    $('btnTestNetwork').disabled = true;
    $('btnTestNetwork').title = 'Go 版暂不支持连通性测试';
    const note = document.querySelector('#envNetwork .set-head p');
    if (note) note.textContent = '网络设置下次启动主播程序时生效。更改服务端口后，请重新导出场景并在 OBS 中手动导入。';
  }
  const seq = ++networkLoadSeq;
  const before = JSON.stringify(readNetworkForm());
  try {
    const data = await api.get_runtime_config();
    if (seq !== networkLoadSeq) return;
    if (before !== JSON.stringify(readNetworkForm())) {
      hint.textContent = '读取期间有新修改，已保留输入。请重新读取后再保存。';
      return;
    }
    if (data && data.ok) fillNetwork(data);
    else if (hint) hint.textContent = (data && data.message) || '读不到网络设置';
  } catch (err) {
    if (hint && seq === networkLoadSeq) hint.textContent = `读不到网络设置：${err}`;
  }
}

function readNetworkForm() {
  return {
    server: { port: Number($('serverPort').value) },
    network: {
      mode: $('netMode').value,
      host: ($('netHost').value || '').trim(),
      port: Number($('netPort').value),
      ...(!goDesktop && {
        pip_source: $('netPipSource') ? $('netPipSource').value : 'tsinghua',
        pip_url: $('netPipUrl') ? ($('netPipUrl').value || '').trim() : '',
      }),
    },
  };
}

function validateNetworkForm(payload) {
  const mode = payload.network.mode;
  if (!['system', 'proxy', 'direct'].includes(mode)) return '代理模式不合法';
  if (mode === 'proxy') {
    if (!payload.network.host) return '手动代理需要填地址';
    if (!Number.isInteger(payload.network.port) || payload.network.port < 1 || payload.network.port > 65535) {
      return '代理端口要在 1~65535 之间';
    }
  }
  if (!Number.isInteger(payload.server.port) || payload.server.port < 1024 || payload.server.port > 65535) {
    return '服务端口要在 1024~65535 之间';
  }
  if (mode === 'proxy' && payload.network.port === payload.server.port) {
    return '代理端口不能和服务端口相同';
  }
  if (payload.network.pip_source === 'custom') {
    if (!payload.network.pip_url) return '自定义 pip 源需要填地址';
    if (!/^https?:\/\/\S+$/.test(payload.network.pip_url)) return 'pip 源要以 http:// 或 https:// 开头';
  }
  return '';
}

function setToolBusy(busy) {
  for (const id of ['btnGuideSetup', 'btnGuideSaveKey', 'btnGuideTestKey', 'btnChooseVenv', 'btnResetVenv',
                    'btnGuideSaveRoom', 'btnPrimary', 'btnRefresh', 'btnInstallDeps', 'btnNextStep',
                    'btnGuideObsAction', 'btnGuideObsSecondary', 'btnLoginBili', 'btnEditEnv',
                    'btnSaveNetwork', 'btnTestNetwork', 'btnReloadNetwork', 'btnRestartHost',
                    'btnStopHost', 'btnGuideBack', 'btnGuideSkip']) {
    const button = $(id);
    if (button) button.disabled = busy || (goDesktop && id === 'btnTestNetwork') || (id === 'btnPrimary' && previewUnavailable());
  }
  syncPluginControls();
  setObsReadBusy(obsLoading);
}

// 异步按钮统一加载态：禁用 + 转圈，结束还原，避免连点重复提交。
async function withBusy(button, fn) {
  if (!button || button.disabled) return;
  const label = button.textContent;
  button.disabled = true;
  button.classList.add('is-loading');
  try {
    return await fn();
  } finally {
    button.disabled = false;
    button.classList.remove('is-loading');
    button.textContent = label;
  }
}

// 字段旁就地报错（供导步骤/设置保存复用）。
function setFieldError(input, errorId, message) {
  const slot = $(errorId);
  const field = $(input);
  if (!slot) return;
  if (!message) {
    slot.textContent = '';
    slot.hidden = true;
    if (field) field.removeAttribute('aria-invalid');
    return;
  }
  slot.textContent = message;
  slot.hidden = false;
  if (field) field.setAttribute('aria-invalid', 'true');
}

async function saveNetwork() {
  if (!api || toolBusy) return;
  const payload = readNetworkForm();
  const hint = $('netHint');
  const error = goDesktop && !networkRevision ? '请先重新读取网络设置再保存。' : validateNetworkForm(payload);
  if (error) {
    if (goDesktop) hint.textContent = error;
    appendLog(error, 'bad');
    return;
  }
  networkLoadSeq += 1;
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnSaveNetwork');
  const label = button.textContent;
  button.textContent = '保存中…';
  try {
    const result = await api.save_runtime_config(goDesktop ? { ...payload, revision: networkRevision } : payload);
    if (goDesktop) {
      const message = result.conflict ? '网络设置保存冲突，已保留输入。请点「重新读取」后再修改并保存。'
        : result.message || (result.ok ? '网络设置已保存，下次启动生效' : '保存网络设置失败');
      if (result.ok) {
        networkRevision = result.revision || '';
        if (JSON.stringify(payload) === JSON.stringify(readNetworkForm())) fillNetwork(result);
        else hint.textContent = '网络设置已保存，保存期间的新修改尚未保存。';
      }
      appendLog(message, result.ok ? 'ok' : 'bad');
      if (!result.ok || JSON.stringify(payload) === JSON.stringify(readNetworkForm())) hint.textContent = message;
      return;
    }
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
    if (result.ok) {
      if (JSON.stringify(payload) === JSON.stringify(readNetworkForm())) {
        fillNetwork(result);
        if (hint) hint.textContent = result.hostRunning
          ? '网络设置已保存，重启主播程序后生效'
          : '网络设置已保存，下次启动生效';
      } else if (hint) hint.textContent = '网络设置已保存，保存期间的新修改尚未保存。';
    } else if (hint) hint.textContent = result.message || '保存网络设置失败';
  } catch (err) {
    if (hint) hint.textContent = `保存网络设置失败：${err}`;
    appendLog(`保存网络设置失败：${err}`, 'bad');
  } finally {
    button.textContent = label;
    toolBusy = false;
    setToolBusy(false);
  }
}

async function testNetwork() {
  if (!api || toolBusy) return;
  const payload = readNetworkForm();
  const error = validateNetworkForm(payload);
  if (error) {
    appendLog(error, 'bad');
    return;
  }
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnTestNetwork');
  const label = button.textContent;
  button.textContent = '测试中…';
  appendLog('正在测试 DeepSeek / ElevenLabs 连通性…', '');
  try {
    const result = await api.test_network({ network: payload.network });
    if (result && result.ok) {
      for (const item of result.results || []) {
        appendLog(`${item.label || item.name}：${item.message}`,
                  item.ok ? 'ok' : 'bad');
      }
      const hint = $('netHint');
      if (hint) hint.textContent = (result.results || []).every((item) => item.ok)
        ? '连通与鉴权正常'
        : '有目标失败（连不上 / Key 无效 / 地址不对），看日志';
    } else {
      appendLog((result && result.message) || '测试失败', 'bad');
    }
  } catch (err) {
    appendLog(`测试失败：${err}`, 'bad');
  } finally {
    button.textContent = label;
    toolBusy = false;
    setToolBusy(false);
  }
}

async function setupAll() {
  if (!api || toolBusy) return;
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnGuideSetup');
  const label = button ? button.querySelector('.btn-label') : null;
  if (button) button.classList.add('is-loading');
  resetSetupSteps();
  showSetupStages();
  renderEnvSettingUp();
  setProgress(1, '检查运行环境…', 'env');
  appendLog('开始一键配置环境：虚拟环境 → Python 依赖 → 外部程序', '');
  try {
    const result = await api.setup_environment();
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
    for (const warning of result.warnings || []) appendLog(`提示：${warning}`, 'warn');
    if (result.ok) {
      setProgress(100, '环境已配齐', 'env');
      hideProgress(1800);
    } else {
      hideProgress(0);
    }
  } catch (err) {
    appendLog(`配环境失败：${err}`, 'bad');
    hideProgress(0);
  } finally {
    if (button) button.classList.remove('is-loading');
    if (label) label.textContent = '一键配置环境';
    toolBusy = false;
    setToolBusy(false);
    guideAuto = true;
    refresh();
  }
}

function envMissingText(missing) {
  return missing && missing.length ? '还缺：' + missing.join(' / ') : '配置看起来已经齐全';
}

function setEnvEditorStatus(text, tone) {
  const node = $('envEditorStatus');
  if (!node) return;
  node.textContent = text || '';
  if (tone) node.dataset.tone = tone;
  else delete node.dataset.tone;
}

function closeEnvEditor() {
  envEditorSeq += 1;
  const modal = $('envEditor');
  envEditorLoaded = false;
  if (modal) closeModal(modal);
}

async function openEnvEditor(notice = '') {
  if (!api) return;
  const modal = $('envEditor');
  const textarea = $('envEditorText');
  if (!modal || !textarea) return;
  const seq = ++envEditorSeq;
  envEditorLoaded = false;
  openModal(modal, $('envEditorClose'));
  $('envEditorHint').textContent = notice
    || '填写模型接口（OpenAI 兼容）和直播间号后保存；修改会先备份为 .env.bak。';
  textarea.value = '';
  textarea.disabled = true;
  $('envEditorSave').disabled = true;
  setEnvEditorStatus('正在读取 .env…', '');
  try {
    const data = await api.get_env_text();
    if (seq !== envEditorSeq) return;
    if (!data || !data.ok) throw new Error((data && data.message) || '读取失败');
    envEditorLoaded = true;
    textarea.value = data.text || '';
    textarea.scrollTop = 0;
    textarea.setSelectionRange(0, 0);
    if (data.path) $('envEditorPath').textContent = data.path;
    setEnvEditorStatus(envMissingText(data.missing),
      data.missing && data.missing.length ? 'warn' : 'ok');
  } catch (err) {
    if (seq === envEditorSeq) setEnvEditorStatus(`读取失败：${err}`, 'bad');
  } finally {
    if (seq === envEditorSeq) {
      textarea.disabled = !envEditorLoaded;
      $('envEditorSave').disabled = !envEditorLoaded || envEditorBusy;
      if (envEditorLoaded && modal.contains(document.activeElement)) textarea.focus();
    }
  }
}

async function saveEnvEditor() {
  if (!api || envEditorBusy || !envEditorLoaded) return;
  if (!$('envEditorText').value.trim()
      && !window.confirm('确定清空 .env 配置？模型密钥和直播间等配置会被清除。')) return;
  const seq = envEditorSeq;
  const text = $('envEditorText').value;
  envEditorBusy = true;
  const button = $('envEditorSave');
  const label = button.textContent;
  button.disabled = true;
  button.textContent = '保存中…';
  try {
    const result = await api.save_env_text(text);
    if (!result || !result.ok) {
      const message = (result && result.message) || '保存失败';
      if (seq === envEditorSeq) setEnvEditorStatus(message, 'bad');
      appendLog(message, 'bad');
      return;
    }
    appendLog(result.message || '已保存 .env', 'ok');
    // Closing/reopening creates another session; completing this save must not
    // close that session or hide text entered after the submitted snapshot.
    if (seq === envEditorSeq) {
      const changed = $('envEditorText').value !== text;
      setEnvEditorStatus(changed ? '已保存提交时的内容，保存期间的新修改尚未保存。'
        : result.message || '已保存 .env', changed || result.missing?.length ? 'warn' : 'ok');
      if (!changed && !result.missing?.length) closeEnvEditor();
    }
    envFormLoaded = false;
    loadEnvForm(true);
    refresh();
  } catch (err) {
    if (seq === envEditorSeq) setEnvEditorStatus(`保存失败：${err}`, 'bad');
    appendLog(`保存 .env 失败：${err}`, 'bad');
  } finally {
    envEditorBusy = false;
    button.disabled = !envEditorLoaded;
    button.textContent = label;
  }
}

function toggleGuideKey() {
  const input = $('guideDeepseekKey');
  const button = $('guideToggleKey');
  if (!input || !button) return;
  const show = input.type === 'password';
  input.type = show ? 'text' : 'password';
  button.textContent = show ? '隐藏' : '显示';
}

async function loadEnvForm(force = false) {
  if (!api || (envFormLoaded && !force)) return;
  const seq = ++envFormLoadSeq;
  const fields = [
    ['guideDeepseekKey', 'deepseekKey'], ['guideDouyinRoom', 'douyinRoom'],
    ['guideLlmBaseUrl', 'llmBaseUrl'], ['guideLlmModel', 'llmModel'],
  ];
  const before = fields.map(([id]) => $(id)?.value);
  try {
    const data = await api.get_env_form();
    if (seq !== envFormLoadSeq || !data || !data.ok) return;
    fields.forEach(([id, name], index) => {
      const input = $(id);
      if (!input) return;
      if (name === 'deepseekKey' && goDesktop) {
        input.placeholder = data.deepseekKeySet ? '已设置，留空则保留；更换地址需重填' : 'API Key';
      } else if (input.value === before[index]) input.value = data[name] || '';
    });
    envFormLoaded = true;
  } catch {
    // 读不到就保留用户已经输入的内容
  }
}

/* 第 2 步的「测试连通」：直接打模型端点，不用先把主播程序跑起来 */
async function testGuideLlm() {
  if (!api || toolBusy) return;
  const base = ($('guideLlmBaseUrl') && $('guideLlmBaseUrl').value.trim()) || '';
  const key = ($('guideDeepseekKey') && $('guideDeepseekKey').value.trim()) || '';
  const model = ($('guideLlmModel') && $('guideLlmModel').value.trim()) || '';
  const out = $('guideKeyTest');
  const btn = $('btnGuideTestKey');
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = '测试中…';
  if (out) {
    out.hidden = false;
    out.dataset.tone = 'idle';
    out.textContent = '正在请求模型端点…';
  }
  try {
    const r = await api.test_llm(base, key, model);
    if (r && r.ok) {
      if (out) {
        out.dataset.tone = 'ok';
        out.textContent = `${r.message}${r.reply ? ` · 回复：${r.reply}` : ''}`;
      }
      appendLog(`模型端点连通（${r.model || '默认模型'}）`, 'ok');
      // 状态行讲下一步（还没写进 .env），结果行讲测试细节，别两处说同一句
      setGuideStatus('key', '接口已连通，点「保存接口」写入配置');
    } else {
      const message = (r && r.message) || '测试失败';
      if (out) { out.dataset.tone = 'bad'; out.textContent = message; }
      appendLog(`模型端点测试失败：${message}`, 'bad');
    }
  } catch (err) {
    if (out) { out.dataset.tone = 'bad'; out.textContent = String(err); }
    appendLog(`模型端点测试失败：${err}`, 'bad');
  } finally {
    btn.disabled = false;
    btn.textContent = label;
  }
}

function syncDesktopSettings(result) {
  state.hasDeepseek = Boolean(result.hasDeepseek);
  state.hasRoom = Boolean(result.hasRoom);
  if (settingsDirty()) {
    $('saveHint').textContent = '向导已更新配置，当前草稿已保留；请核对后再保存。';
  } else {
    loadSettings(true, true);
  }
}

async function saveGuideLlm() {
  if (!api || toolBusy) return;
  const baseInput = $('guideLlmBaseUrl'), keyInput = $('guideDeepseekKey'), modelInput = $('guideLlmModel');
  const payload = {
    llmBaseUrl: baseInput ? baseInput.value.trim() : '',
    deepseekKey: keyInput ? keyInput.value.trim() : '',
    llmModel: modelInput ? modelInput.value.trim() : '',
  };
  setFieldError('guideLlmBaseUrl', 'errLlmBaseUrl', '');
  setFieldError('guideDeepseekKey', 'errDeepseekKey', '');
  setFieldError('guideLlmModel', 'errLlmModel', '');
  if (!payload.deepseekKey && !payload.llmBaseUrl && !payload.llmModel) {
    setFieldError('guideDeepseekKey', 'errDeepseekKey', '先填 API Key（接口地址 / 模型名可选）');
    return;
  }
  // A save supersedes earlier reads; only the submitted snapshot was persisted.
  envFormLoadSeq += 1;
  const before = [baseInput?.value, keyInput?.value, modelInput?.value];
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnGuideSaveKey');
  const label = button.textContent;
  button.textContent = '保存中…';
  let result = null;
  try {
    result = await api.save_env_form(payload);
    appendLog((result && result.message) || '', result && result.ok ? 'ok' : 'bad');
    if (result && result.ok) {
      envFormLoaded = true;
      const unchanged = [baseInput?.value, keyInput?.value, modelInput?.value]
        .every((value, index) => value === before[index]);
      if (goDesktop) {
        if (keyInput.value.trim() === payload.deepseekKey) keyInput.value = '';
        keyInput.type = 'password';
        $('guideToggleKey').textContent = '显示';
        if (result.hasDeepseek) keyInput.placeholder = '已设置，留空则保留；更换地址需重填';
        syncDesktopSettings(result);
      } else if (payload.deepseekKey) state.hasDeepseek = true;
      setGuideStatus('key', !unchanged ? '已保存提交时的接口信息，保存期间的新修改尚未保存。'
        : goDesktop && !result.hasDeepseek ? '已保存，模型接口信息尚未填全。' : '已保存');
      if (!goDesktop && unchanged) activateGuideStep('room');
    } else {
      if (!goDesktop) setGuideStatus('key', result?.message || '保存失败');
      setFieldError('guideDeepseekKey', 'errDeepseekKey', result?.message || '保存失败');
    }
  } catch (err) {
    appendLog(`保存配置失败：${err}`, 'bad');
    if (!goDesktop) setGuideStatus('key', `保存失败：${err}`);
    setFieldError('guideDeepseekKey', 'errDeepseekKey', `保存失败：${err}`);
  } finally {
    button.textContent = label;
    toolBusy = false;
    setToolBusy(false);
  }
  if (result && result.ok) refresh();
}

async function saveGuideValue(field, inputId, buttonId, nextStep) {
  if (!api || toolBusy) return;
  const input = $(inputId);
  let value = input ? input.value.trim() : '';
  if (field === 'douyinRoom') {
    const match = value.match(/live\.douyin\.com\/([^/?#\s]+)/i);
    if (match) {
      value = match[1];
      if (input) input.value = value;
    }
    if (goDesktop && value && !/^\d{1,32}$/.test(value)) {
      setFieldError(inputId, 'errDouyinRoom', '请输入 1 至 32 位数字，或粘贴抖音直播间链接。');
      input.focus();
      return;
    }
  }
  envFormLoadSeq += 1;
  const before = input ? input.value : '';
  toolBusy = true;
  setToolBusy(true);
  const button = $(buttonId);
  const label = button.textContent;
  button.textContent = '保存中…';
  let result = null;
  try {
    const payload = {};
    payload[field] = value;
    result = await api.save_env_form(payload);
    appendLog((result && result.message) || '', result && result.ok ? 'ok' : 'bad');
    if (result && result.ok) {
      envFormLoaded = true;
      if (goDesktop) syncDesktopSettings(result);
      else if (field === 'deepseekKey') state.hasDeepseek = Boolean(value);
      else if (field === 'douyinRoom') state.hasRoom = Boolean(value);
      setFieldError(inputId, field === 'douyinRoom' ? 'errDouyinRoom' : 'errDeepseekKey', '');
      if (input && input.value !== before) {
        setGuideStatus(field === 'deepseekKey' ? 'key' : 'room', '已保存提交时的内容，保存期间的新修改尚未保存。');
      } else if (goDesktop) {
        setGuideStatus('room', value ? '抖音房间号已保存。' : '抖音房间号已清空。');
      } else if (value) {
        activateGuideStep(nextStep);
      } else {
        setGuideStatus(field === 'deepseekKey' ? 'key' : 'room', '已清空，请重新填写');
      }
    } else {
      const msg = (result && result.message) || '保存失败';
      if (!goDesktop) setGuideStatus(field === 'deepseekKey' ? 'key' : 'room', msg);
      setFieldError(inputId, field === 'douyinRoom' ? 'errDouyinRoom' : 'errDeepseekKey', msg);
    }
  } catch (err) {
    appendLog(`保存配置失败：${err}`, 'bad');
    if (!goDesktop) setGuideStatus(field === 'deepseekKey' ? 'key' : 'room', `保存失败：${err}`);
    setFieldError(inputId, field === 'douyinRoom' ? 'errDouyinRoom' : 'errDeepseekKey', `保存失败：${err}`);
  } finally {
    button.textContent = label;
    toolBusy = false;
    setToolBusy(false);
  }
  if (result && result.ok) refresh();
}

async function guideObsAction() {
  if (!api || toolBusy) return;
  if (state.obsOk) {
    const result = await makeObsScene();
    if (result && result.ok) {
      activateGuideStep('host');
      refresh();
    }
    return;
  }
  const result = await api.open_url('https://obsproject.com/download').catch(() => null);
  if (result && !result.ok) {
    appendLog(result.message || '打不开 OBS 下载页', 'bad');
  } else {
    appendLog('已打开 OBS 下载页；装好后回来点「重新检查」', '');
  }
}

async function guideObsSecondary() {
  if (!api || toolBusy) return;
  if (!goDesktop && state.obsOk) {
    await openObs();
    return;
  }
  const button = $('btnGuideObsSecondary');
  button.disabled = true;
  try {
    const result = await api.choose_folder('obs');
    if (result.ok) {
      appendLog(`已记住 OBS 路径：${result.path}`, 'ok');
      await loadPaths();
      refresh();
    } else if (!result.cancelled) {
      appendLog(result.message || '选择失败', 'bad');
    }
  } catch (err) {
    appendLog(`选择 OBS 目录失败：${err}`, 'bad');
  } finally {
    button.disabled = false;
  }
}

async function chooseVenvFolder() {
  if (!api || toolBusy) return;
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnChooseVenv');
  const label = button.textContent;
  button.textContent = '选择中…';
  let result = null;
  try {
    result = await api.choose_venv_folder();
    if (result && !result.cancelled) {
      appendLog(result.message || '', result && result.ok ? 'ok' : 'bad');
      if (result.ok) {
        $('venvPath').textContent = result.path || '';
        guideAuto = true;
      }
    }
  } catch (err) {
    appendLog(`更换环境目录失败：${err}`, 'bad');
  } finally {
    button.textContent = label;
    toolBusy = false;
    setToolBusy(false);
  }
  if (result && result.ok) refresh();
}

async function resetVenvFolder() {
  if (!api || toolBusy) return;
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnResetVenv');
  const label = button.textContent;
  button.textContent = '恢复中…';
  let result = null;
  try {
    result = await api.reset_venv_folder();
    appendLog((result && result.message) || '', result && result.ok ? 'ok' : 'bad');
    if (result && result.ok) {
      $('venvPath').textContent = result.path || '';
      guideAuto = true;
    }
  } catch (err) {
    appendLog(`恢复默认环境目录失败：${err}`, 'bad');
  } finally {
    button.textContent = label;
    toolBusy = false;
    setToolBusy(false);
  }
  if (result && result.ok) refresh();
}

async function installDependencies() {
  if (!api || toolBusy) return;
  toolBusy = true;
  setToolBusy(true);
  const button = $('btnInstallDeps');
  const label = button.textContent;
  button.textContent = '安装中…';
  resetSetupSteps();
  showSetupStages();
  renderEnvSettingUp();
  setProgress(2, '准备安装依赖…', 'env');
  appendLog('开始安装 / 修复 Python 依赖…', '');
  try {
    const result = await api.install_dependencies();
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
    if (result.ok) {
      setProgress(100, '依赖安装完成', 'env');
      hideProgress(1500);
    } else {
      hideProgress(0);
    }
  } catch (err) {
    appendLog(`安装依赖失败：${err}`, 'bad');
    hideProgress(0);
  } finally {
    button.textContent = label;
    toolBusy = false;
    setToolBusy(false);
    guideAuto = true;
    refresh();
  }
}

async function makeObsScene() {
  return saveObs(true);
}

async function openObs() {
  return openObsFromPage();
}

async function loginBilibili() {
  if (!api || toolBusy) return;
  try {
    const result = await api.login_bilibili();
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
  } catch (err) {
    appendLog(`打开登录窗口失败：${err}`, 'bad');
  }
}

async function stopHostAction() {
  if (!api || toolBusy) return;
  if (!window.confirm('停止主播程序？正在播放的语音会中断。')) return;
  toolBusy = true;
  setToolBusy(true);
  setObsBusy(true);
  try {
    const result = await api.stop_host();
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
    stopPolling();
  } catch (err) {
    appendLog(`停止失败：${err}`, 'bad');
  } finally {
    toolBusy = false;
    setToolBusy(false);
    setObsBusy(false);
    refresh();
  }
}

async function restartHostAction() {
  if (!api || toolBusy) return;
  let onlineRestart = false;
  if (goDesktop) {
    const current = await readHostStatus();
    const d = gameDiagnostics(current);
    if (!gameModeKnown(d)) return appendLog('模型与语音模式未知；请刷新诊断后再重启，不会暗中联网或切换模式。', 'bad');
    onlineRestart = d.online || d.voice_online;
    if (!confirmGameCost(d, '重启主播程序将取消当前彩排并中断语音。')) return;
  }
  if (!onlineRestart && (typeof window.confirm !== 'function' || !window.confirm('重启主播程序？正在播放的语音会中断，当前彩排会取消。'))) return;
  toolBusy = true;
  setToolBusy(true);
  setObsBusy(true);
  setProgress(5, '重启主播程序…');
  const restartingSignature = gameRuntimeSignature(gamesPersisted);
  try {
    const result = onlineRestart ? await api.restart_host('online', { confirm_online: true }) : await api.restart_host();
    const ok = result?.ok === true;
    if (ok && restartingSignature === gameRuntimeSignature(gamesPersisted)) gameConfigRestartRequired = false;
    const message = result?.message || (ok ? '主播程序重启完成' : '主播程序重启失败');
    appendLog(message, ok ? 'ok' : 'bad');
    setPluginFeedback(message, ok ? 'ok' : 'bad');
    if (ok) {
      pluginRestartRequired = false;
      await loadPlugins();
      avatarLoaded = false;
      loadAvatarPacks();
      loadNetwork();
      loadObs();
      hideProgress(1200);
    } else {
      hideProgress(0);
    }
  } catch (err) {
    appendLog(`重启失败：${err}`, 'bad');
    setPluginFeedback(`重启失败：${err}`, 'bad');
    hideProgress(0);
  } finally {
    toolBusy = false;
    setToolBusy(false);
    setObsBusy(false);
    refresh();
  }
}

/* ---------- OBS 预设 ---------- */

const OBS_PRESETS = {
  standard: {
    name: '标准横屏',
    canvas: { width: 1920, height: 1080 },
    game: { left: 456, top: 24, width: 1440, height: 810 },
    danmaku: { left: 24, top: 300, width: 408, height: 756 },
    components: {
      status: { left: 24, top: 24, width: 408, height: 258 },
      subtitle: { left: 456, top: 856, width: 1040, height: 200 },
      avatar: { left: 1320, top: 360, width: 600, height: 720 },
      music: { left: 660, top: 24, width: 600, height: 220 },
    },
    delay: 0,
    sources: { stage: true, status: true, danmaku: true, subtitle: true, avatar: true, music: true },
  },
  right: {
    name: '弹幕在右',
    canvas: { width: 1920, height: 1080 },
    game: { left: 24, top: 24, width: 1440, height: 810 },
    danmaku: { left: 1488, top: 24, width: 408, height: 330 },
    components: {
      status: { left: 1488, top: 24, width: 408, height: 258 },
      subtitle: { left: 24, top: 856, width: 1040, height: 200 },
      avatar: { left: 1320, top: 360, width: 600, height: 720 },
      music: { left: 24, top: 24, width: 600, height: 220 },
    },
    delay: 0,
    sources: { stage: true, status: false, danmaku: true, subtitle: true, avatar: true, music: true },
  },
  fullscreen: {
    name: '游戏全屏 + 浮层',
    canvas: { width: 1920, height: 1080 },
    game: { left: 0, top: 0, width: 1920, height: 1080 },
    danmaku: { left: 24, top: 330, width: 408, height: 510 },
    components: {
      status: { left: 24, top: 24, width: 408, height: 288 },
      subtitle: { left: 0, top: 890, width: 1520, height: 166 },
      avatar: { left: 1320, top: 360, width: 600, height: 720 },
      music: { left: 660, top: 24, width: 600, height: 220 },
    },
    delay: 0,
    sources: { stage: false, status: true, danmaku: true, subtitle: true, avatar: true, music: true },
  },
  minimal: {
    name: '极简',
    canvas: { width: 1920, height: 1080 },
    game: { left: 456, top: 24, width: 1440, height: 810 },
    danmaku: { left: 24, top: 300, width: 408, height: 756 },
    components: {
      status: { left: 24, top: 24, width: 408, height: 258 },
      subtitle: { left: 456, top: 856, width: 1040, height: 200 },
      avatar: { left: 1320, top: 360, width: 600, height: 720 },
      music: { left: 660, top: 24, width: 600, height: 220 },
    },
    delay: 0,
    sources: { stage: true, status: false, danmaku: false, subtitle: true, avatar: true, music: false },
  },
  portrait: {
    name: '竖屏直播 9:16',
    canvas: { width: 1080, height: 1920 },
    game: { left: 24, top: 270, width: 1032, height: 581 },
    danmaku: { left: 590, top: 870, width: 466, height: 750 },
    components: {
      status: { left: 24, top: 24, width: 520, height: 220 },
      subtitle: { left: 24, top: 1750, width: 1032, height: 140 },
      avatar: { left: 0, top: 860, width: 540, height: 870 },
      music: { left: 568, top: 24, width: 488, height: 220 },
    },
    delay: 0,
    sources: { stage: true, status: true, danmaku: true, subtitle: true, avatar: true, music: true },
  },
};

const OBS_COMPONENTS = ['status', 'subtitle', 'avatar', 'music'];
const OBS_SOURCES = ['stage', 'status', 'danmaku', 'subtitle', 'avatar', 'music'];
const OBS_PART_LABELS = {
  game: '游戏画面', danmaku: '弹幕', status: '状态卡',
  subtitle: '字幕', avatar: '形象', music: '点歌台',
};
let obsBusy = false;
let obsLoading = false;
let obsReadReady = false;
let obsRevision = ''; // 与网络表单独立，不能借用另一张表单刚保存的版本。
let obsReadAttempted = false;
let obsReadFinished = null;
let obsDirty = false;
let obsLoadSeq = 0;
let obsEditVersion = 0;
let obsApplying = false;
let obsCanvasState = { width: 1920, height: 1080 };
// 没有真实布局、用户也还没选预设时，预览区显示空状态而不是一块黑画布
let obsPreviewReady = false;

function obsInt(node, fallback) {
  const value = Number(node && node.value);
  return Number.isFinite(value) ? Math.round(value) : fallback;
}

function obsCanvasDims() {
  const [width, height] = String($('obsCanvas').value || '1920x1080').split('x').map(Number);
  return { width: width || 1920, height: height || 1080 };
}

function ensureObsCanvasOption(canvas) {
  const select = $('obsCanvas');
  if (!select) return;
  const value = `${canvas.width}x${canvas.height}`;
  if (![...select.options].some((option) => option.value === value)) {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = `${canvas.width} × ${canvas.height}（自定义）`;
    select.appendChild(option);
  }
  select.value = value;
}

function componentInputs(name) {
  const row = document.querySelector(`#obsComponents [data-component="${name}"]`);
  if (!row) return null;
  const out = {};
  row.querySelectorAll('[data-prop]').forEach((input) => { out[input.dataset.prop] = input; });
  return out;
}

function setObsFields(obs) {
  // WebView2 里给 select.value 赋值也可能触发 change；期间不能让“画布变化”逻辑
  // 把刚填好的预设当成用户手动修改。
  obsApplying = true;
  try {
    const canvas = obs.canvas || {};
    ensureObsCanvasOption({
      width: Number(canvas.width) || 1920,
      height: Number(canvas.height) || 1080,
    });
    const game = obs.game || {};
    const danmaku = obs.danmaku || {};
    $('ogL').value = game.left ?? 456;
    $('ogT').value = game.top ?? 24;
    $('ogW').value = game.width ?? 1440;
    $('ogH').value = game.height ?? 810;
    $('odL').value = danmaku.left ?? 24;
    $('odT').value = danmaku.top ?? 282;
    $('odW').value = danmaku.width ?? 408;
    $('odH').value = danmaku.height ?? 774;
    $('obsDelay').value = obs.delay ?? 0;
    const components = obs.components || {};
    for (const name of OBS_COMPONENTS) {
      const inputs = componentInputs(name);
      const rect = components[name] || {};
      if (!inputs) continue;
      for (const prop of ['left', 'top', 'width', 'height']) {
        inputs[prop].value = rect[prop] ?? 0;
      }
    }
    const sources = obs.sources || {};
    document.querySelectorAll('#obsSources [data-source]').forEach((input) => {
      input.checked = sources[input.dataset.source] !== false;
    });
    obsCanvasState = { ...obsCanvasDims() };
    renderObsPreview();
  } finally {
    obsApplying = false;
  }
}

function detectObsPreset(obs) {
  const sameRect = (a, b) => a && b
    && Number(a.left) === Number(b.left) && Number(a.top) === Number(b.top)
    && Number(a.width) === Number(b.width) && Number(a.height) === Number(b.height);
  const sameSize = (a, b) => a && b
    && Number(a.width) === Number(b.width) && Number(a.height) === Number(b.height);
  const sameSources = (a, b) => Object.entries(b).every(([key, value]) => Boolean(a && a[key]) === value);
  for (const [key, preset] of Object.entries(OBS_PRESETS)) {
    const sameComponents = OBS_COMPONENTS.every((name) => sameRect(
      obs.components && obs.components[name], preset.components[name]));
    if (sameSize(obs.canvas, preset.canvas) && sameRect(obs.game, preset.game)
        && sameRect(obs.danmaku, preset.danmaku) && sameComponents
        && Number(obs.delay || 0) === Number(preset.delay) && sameSources(obs.sources, preset.sources)) {
      return key;
    }
  }
  return '';
}

function fillObsForm(obs) {
  const preset = OBS_PRESETS[obs.preset] ? obs.preset : detectObsPreset(obs);
  document.querySelectorAll('input[name="obsPreset"]').forEach((radio) => {
    radio.checked = radio.value === preset;
  });
  setObsFields(obs);
  const hint = $('obsPresetHint');
  if (hint) hint.textContent = preset ? `当前预设：${OBS_PRESETS[preset].name}` : customObsHint();
}

function customObsHint() {
  return goDesktop ? '当前是自定义布局；修改后可保存或导出场景。' : '当前是自定义布局；修改后点「应用并生成场景」。';
}

function showObsPending() {
  $('obsSummaryDetail').textContent = goDesktop ? '布局已修改，导出后需在 OBS 中手动导入。' : '当前布局待应用；打开 OBS 时会先保存并生成场景。';
  $('obsSummaryDot').dataset.tone = 'warn';
  state.obsSceneOk = false;
}

function markObsCustom() {
  obsEditVersion += 1;
  obsDirty = true;
  showObsPending();
  document.querySelectorAll('input[name="obsPreset"]').forEach((radio) => { radio.checked = false; });
  const hint = $('obsPresetHint');
  if (hint) hint.textContent = customObsHint();
}

function selectObsPreset(name) {
  const preset = OBS_PRESETS[name];
  if (!preset) return;
  obsEditVersion += 1;
  obsDirty = true;
  showObsPending();
  // 选了预设就有布局可看，空状态该让位
  obsPreviewReady = true;
  setObsFields({ ...preset, preset });
  renderObsPreview();
  const hint = $('obsPresetHint');
  if (hint) hint.textContent = goDesktop ? `已选择「${preset.name}」，点「保存并导出场景」生成 JSON。`
    : `已选择「${preset.name}」，点「应用并生成场景」写入 OBS。`;
}

function readObsForm() {
  const checked = document.querySelector('input[name="obsPreset"]:checked');
  const sources = {};
  document.querySelectorAll('#obsSources [data-source]').forEach((input) => {
    sources[input.dataset.source] = input.checked;
  });
  const components = {};
  for (const name of OBS_COMPONENTS) {
    const inputs = componentInputs(name);
    components[name] = inputs ? {
      left: obsInt(inputs.left), top: obsInt(inputs.top),
      width: obsInt(inputs.width), height: obsInt(inputs.height),
    } : { left: 0, top: 0, width: 1, height: 1 };
  }
  return {
    preset: checked ? checked.value : 'custom',
    canvas: obsCanvasDims(),
    game: { left: obsInt($('ogL')), top: obsInt($('ogT')), width: obsInt($('ogW')), height: obsInt($('ogH')) },
    danmaku: { left: obsInt($('odL')), top: obsInt($('odT')), width: obsInt($('odW')), height: obsInt($('odH')) },
    components,
    delay: Number($('obsDelay').value),
    sources,
  };
}

function obsRectOf(obs, part) {
  if (part === 'game' || part === 'danmaku') return obs[part];
  return obs.components[part];
}

function writeObsRect(part, rect) {
  const clamp = (value, min, max) => Math.max(min, Math.min(max, Math.round(value)));
  const values = {
    left: clamp(rect.left, 0, 3840),
    top: clamp(rect.top, 0, 3840),
    width: clamp(rect.width, 1, 3840),
    height: clamp(rect.height, 1, 3840),
  };
  if (part === 'game') {
    $('ogL').value = values.left; $('ogT').value = values.top;
    $('ogW').value = values.width; $('ogH').value = values.height;
  } else if (part === 'danmaku') {
    $('odL').value = values.left; $('odT').value = values.top;
    $('odW').value = values.width; $('odH').value = values.height;
  } else {
    const inputs = componentInputs(part);
    if (inputs) {
      inputs.left.value = values.left; inputs.top.value = values.top;
      inputs.width.value = values.width; inputs.height.value = values.height;
    }
  }
}

function renderObsPreview() {
  const stage = $('obsPreview');
  const canvasEl = $('obsPreviewCanvas');
  if (!stage || !canvasEl) return;
  const empty = $('obsPreviewEmpty');
  const tip = $('obsPreviewTip');
  if (!obsPreviewReady) {
    canvasEl.hidden = true;
    if (empty) empty.hidden = false;
    if (tip) tip.hidden = true;   // 还没布局可拖，提示先收起来
    stage.style.height = 'auto';
    const dims = $('obsPreviewDims');
    if (dims) dims.textContent = '未检测';
    return;
  }
  // 页面隐藏时不做测量：最大化/拖动窗口会连续触发 resize，隐藏面板一起排版纯属浪费
  if (stage.closest('[hidden]') || stage.offsetParent === null) return;
  const stageWidth = stage.clientWidth;
  if (!stageWidth) return;
  canvasEl.hidden = false;
  if (empty) empty.hidden = true;
  if (tip) tip.hidden = false;
  const obs = readObsForm();
  const { width, height } = obs.canvas;
  const style = window.getComputedStyle(stage);
  const horizontal = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight);
  const vertical = parseFloat(style.paddingTop) + parseFloat(style.paddingBottom);
  const border = parseFloat(style.borderTopWidth) + parseFloat(style.borderBottomWidth);
  const maxWidth = Math.max(1, stageWidth - horizontal);
  const maxHeight = Math.max(1, Math.min(500, window.innerHeight * 0.52) - vertical);
  const scale = Math.min(maxWidth / width, maxHeight / height);
  const nextWidth = `${Math.round(width * scale)}px`;
  const nextHeight = `${Math.round(height * scale)}px`;
  // 尺寸没变就别重写样式，避免鼠标拖动时反复触发整页排版
  if (canvasEl.style.width !== nextWidth) canvasEl.style.width = nextWidth;
  if (canvasEl.style.height !== nextHeight) canvasEl.style.height = nextHeight;
  canvasEl.style.aspectRatio = `${width} / ${height}`;
  stage.style.height = `${Math.ceil(height * scale + vertical + border)}px`;
  const dims = $('obsPreviewDims');
  if (dims) dims.textContent = `${width}×${height}`;
  document.querySelectorAll('#obsPreviewCanvas [data-part]').forEach((node) => {
    const part = node.dataset.part;
    const rect = obsRectOf(obs, part);
    if (!rect) return;
    node.style.left = `${rect.left / width * 100}%`;
    node.style.top = `${rect.top / height * 100}%`;
    node.style.width = `${rect.width / width * 100}%`;
    node.style.height = `${rect.height / height * 100}%`;
    const off = part !== 'game' && obs.sources[part] === false;
    node.classList.toggle('is-off', off);
    const label = node.querySelector('span');
    if (label) {
      label.textContent = `${OBS_PART_LABELS[part]}${off ? '（未启用）' : ''}`;
    }
  });
}

function scaleObsRects(next) {
  const prev = obsCanvasState;
  if (prev.width === next.width && prev.height === next.height) return;
  const sx = next.width / prev.width;
  const sy = next.height / prev.height;
  const forms = readObsForm();
  const scaleRect = (rect) => {
    let left = Math.round(rect.left * sx);
    let top = Math.round(rect.top * sy);
    let width = Math.max(1, Math.round(rect.width * sx));
    let height = Math.max(1, Math.round(rect.height * sy));
    left = Math.min(left, next.width - 1);
    top = Math.min(top, next.height - 1);
    width = Math.min(width, next.width - left);
    height = Math.min(height, next.height - top);
    return { left, top, width, height };
  };
  for (const part of ['game', 'danmaku', ...OBS_COMPONENTS]) {
    writeObsRect(part, scaleRect(obsRectOf(forms, part)));
  }
  obsCanvasState = { ...next };
}

function validateObsForm(obs) {
  const { width, height } = obs.canvas;
  const checkRect = (rect, label) => {
    const values = [rect.left, rect.top, rect.width, rect.height];
    if (!values.every((value) => Number.isInteger(value) && value >= 0)) return `${label}的四个坐标都要是非负整数`;
    if (rect.width < 1 || rect.height < 1) return `${label}宽高要大于 0`;
    if (rect.left + rect.width > width || rect.top + rect.height > height) {
      return `${label}超出 ${width}×${height} 画布`;
    }
    return '';
  };
  return checkRect(obs.game, '游戏区域')
    || checkRect(obs.danmaku, '弹幕区域')
    || OBS_COMPONENTS.map((name) => checkRect(obs.components[name], `${OBS_PART_LABELS[name]}组件`)).find(Boolean)
    || (!Number.isFinite(obs.delay) || obs.delay < 0 || obs.delay > 30 ? '游戏延迟要在 0~30 秒之间' : '');
}

function bindObsPreview() {
  const stage = $('obsPreview');
  const canvasEl = $('obsPreviewCanvas');
  if (!stage || !canvasEl) return;
  let drag = null;
  canvasEl.addEventListener('pointerdown', (event) => {
    if (obsBusy) return;
    const partNode = event.target.closest('[data-part]');
    if (!partNode) return;
    const handle = Boolean(event.target.closest('.obs-preview-handle'));
    const part = partNode.dataset.part;
    const obs = readObsForm();
    const rect = obsRectOf(obs, part);
    if (!rect) return;
    const rectPx = canvasEl.getBoundingClientRect();
    const scale = rectPx.width / obs.canvas.width;
    drag = {
      part, handle, scale,
      startX: event.clientX, startY: event.clientY,
      rect: { ...rect },
      canvas: { ...obs.canvas },
    };
    event.preventDefault();
    event.stopPropagation();
    const move = (moveEvent) => {
      if (!drag) return;
      const dx = (moveEvent.clientX - drag.startX) / drag.scale;
      const dy = (moveEvent.clientY - drag.startY) / drag.scale;
      const { width, height } = drag.canvas;
      const next = { ...drag.rect };
      if (drag.handle) {
        next.width = Math.max(40, Math.min(width - next.left, drag.rect.width + dx));
        next.height = Math.max(30, Math.min(height - next.top, drag.rect.height + dy));
      } else {
        next.left = Math.max(0, Math.min(width - next.width, drag.rect.left + dx));
        next.top = Math.max(0, Math.min(height - next.height, drag.rect.top + dy));
      }
      writeObsRect(drag.part, next);
      markObsCustom();
      renderObsPreview();
    };
    const up = () => {
      drag = null;
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
      window.removeEventListener('pointercancel', up);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
    window.addEventListener('pointercancel', up);
  });
  // 窗口最大化/拖动会把 resize 打成几十次；压到一帧一次，且只在 OBS 页可见时排版
  let resizeFrame = 0;
  window.addEventListener('resize', () => {
    if (resizeFrame) return;
    resizeFrame = requestAnimationFrame(() => {
      resizeFrame = 0;
      const panel = $('panel-obs');
      if (!obsBusy && panel && panel.classList.contains('is-active')) renderObsPreview();
    });
  });
}

let relayVisible = false;
let relayState = null;
let relayBusy = false;
let relayTimer = 0;
let relayView = 0;
let relayKeyRequest = 0;

function hideRelayKey() {
  relayKeyRequest += 1;
  $('relayKey').value = '';
  $('btnRelayReveal').textContent = '显示';
  $('btnRelayReveal').setAttribute('aria-pressed', 'false');
}

function renderRelay(data) {
  relayState = data;
  let status = '检查中', action = '检查中', tone = '', hint = '仅读取本机中转状态。';
  if (data && !data.ok) {
    status = '不可用'; tone = 'bad'; action = '不可用'; hint = '请刷新或检查插件文件。';
  } else if (data?.supported === false) {
    status = '不支持'; action = '不可用'; hint = '此版本的 LiveGo 组件仅支持 Windows x64。';
  } else if (data?.downloading) {
    status = '下载中'; action = '取消下载'; hint = '正在获取并校验 GitHub 官方 LiveGo 0.0.20 组件。';
  } else if (data?.running) {
    status = data.message ? '状态未知' : data.receiving ? '正在接收' : '等待推流';
    tone = data.message ? 'bad' : data.receiving ? 'ok' : '';
    action = '停止中转';
    hint = '在 OBS「设置 → 直播」选择「自定义」，使用下方服务器和本次推流码。两种播放地址仅供本机使用。';
  } else if (data?.enabled) {
    status = data.prepared ? '中转未启动' : '需要组件';
    action = data.prepared ? '启动中转' : '下载组件';
    hint = data.prepared ? '按需启动，不需要先启动主播。' : '从 GitHub 下载并校验官方组件（约 3.4 MB），不会自动启动。';
    if (data.message) tone = 'bad';
  } else if (data?.ok) {
    status = data.installed ? '已停用' : '未安装'; action = '去插件市场';
    hint = '安装并启用可选插件后，可在本机接收 OBS 推流。';
  }
  const label = $('relayStatus');
  if (label.textContent !== status) label.textContent = status;
  label.dataset.tone = tone;
  const detail = data?.message || hint;
  if ($('relayHint').textContent !== detail) $('relayHint').textContent = detail;
  $('btnRelayRefresh').disabled = false;
  $('btnRelayAction').textContent = action;
  $('btnRelayAction').disabled = !data?.ok || data.supported === false;
  const running = data?.ok === true && data.running === true;
  $('relayDetails').hidden = !running;
  for (const [id, field] of [['relayServer', 'server'], ['relayFLV', 'flv'], ['relayHLS', 'hls']]) {
    const value = running ? data[field] || '' : '';
    if ($(id).value !== value) $(id).value = value;
  }
  if (!running) {
    hideRelayKey();
    $('relayFeedback').textContent = '';
  }
}

async function updateRelay(method = 'get_relay_status') {
  if (!api || !relayVisible || relayBusy) return;
  window.clearTimeout(relayTimer);
  relayBusy = true;
  const view = relayView;
  const changing = method !== 'get_relay_status';
  if (changing) {
    $('btnRelayAction').disabled = $('btnRelayRefresh').disabled = true;
    hideRelayKey();
    $('relayFeedback').textContent = '';
  }
  let data;
  try {
    data = await api[method]();
  } catch {
    data = {ok: false, message: '无法读取本机中转，请刷新重试。'};
  } finally {
    relayBusy = false;
  }
  if (!relayVisible) return;
  if (view !== relayView) return updateRelay();
  if (changing && data?.ok !== true && relayState?.ok) {
    data = {...relayState, message: data?.message || '中转操作未完成，请重试。'};
  }
  renderRelay(data || {ok: false});
  if (relayState?.downloading || relayState?.running) relayTimer = window.setTimeout(updateRelay, 2000);
}

function showRelay(visible) {
  if (relayVisible === visible) return;
  relayVisible = visible;
  relayView += 1;
  window.clearTimeout(relayTimer);
  renderRelay(null);
  if (visible) return updateRelay();
}

function relayAction() {
  if (!relayVisible || relayBusy || relayState?.ok !== true || relayState.supported === false) return;
  if (relayState.running || relayState.downloading) return updateRelay('stop_relay');
  if (relayState.enabled) return updateRelay(relayState.prepared ? 'start_relay' : 'download_relay');
  $('pluginType').value = 'relay';
  $('pluginSearch').value = '';
  $('pluginInstalledOnly').checked = $('pluginUpdatesOnly').checked = false;
  switchTab('plugins');
}

function relayFeedback(text, tone = '') {
  $('relayFeedback').textContent = text;
  $('relayFeedback').dataset.tone = tone;
}

async function toggleRelayKey() {
  if (!relayVisible || !relayState?.running) return;
  if ($('relayKey').value) return hideRelayKey();
  const seq = ++relayKeyRequest;
  const data = await api.get_relay_key().catch(() => null);
  if (seq !== relayKeyRequest || !relayState?.running) return;
  if (data?.ok !== true || !data.key) return relayFeedback('取不到当前推流码，请刷新。', 'bad');
  $('relayKey').value = data.key;
  $('btnRelayReveal').textContent = '隐藏';
  $('btnRelayReveal').setAttribute('aria-pressed', 'true');
  relayFeedback('');
}

async function copyRelayField(id) {
  if (!relayVisible || !relayState?.running) return;
  const seq = relayKeyRequest;
  const isKey = id === 'relayKey';
  const data = isKey ? await api.get_relay_key().catch(() => null) : null;
  if (seq !== relayKeyRequest || !relayState?.running) return;
  const field = $(id);
  const value = isKey ? data?.key : field.value;
  if (!value) return relayFeedback('没有可复制的内容，请刷新。', 'bad');
  try {
    await navigator.clipboard.writeText(value);
    if (seq === relayKeyRequest) relayFeedback(isKey ? '已复制本次推流码。' : '已复制地址。');
  } catch {
    if (seq !== relayKeyRequest) return;
    if (field.value) { field.focus(); field.select(); }
    relayFeedback(isKey && !field.value ? '无法访问剪贴板，请显示推流码后手动复制。' : '无法访问剪贴板，请按 Ctrl+C 复制选中的内容。', 'bad');
  }
}

function bindDesktopRelay() {
  $('relayCard').hidden = false;
  const option = document.createElement('option');
  option.value = 'relay';
  option.textContent = '本机中转';
  $('pluginType').append(option);
  $('btnRelayRefresh').addEventListener('click', () => updateRelay());
  $('btnRelayAction').addEventListener('click', relayAction);
  $('btnRelayReveal').addEventListener('click', toggleRelayKey);
  for (const button of $('relayDetails').querySelectorAll('[data-relay-copy]')) {
    button.addEventListener('click', () => copyRelayField(button.dataset.relayCopy));
  }
}

function setObsReadBusy(busy) {
  const disabled = busy || obsBusy || toolBusy || !obsReadAttempted;
  for (const id of ['btnObsOpen', 'btnObsRefresh']) {
    const button = $(id);
    if (button) button.disabled = disabled || (id === 'btnObsOpen' && (goDesktop || !obsReadReady));
  }
  if (goDesktop) {
    for (const id of ['btnObsApply', 'btnObsSave']) $(id).disabled = disabled || !obsRevision;
    $('btnObsPreview').disabled = disabled || !state.hostAlive;
  }
  const summary = document.querySelector('.obs-summary');
  if (summary) {
    summary.classList.toggle('is-loading', busy);
    summary.setAttribute('aria-busy', String(busy));
  }
}

function setObsBusy(busy) {
  for (const id of ['btnObsApply', 'btnObsSave', 'btnObsOpen', 'btnObsPreview', 'btnObsRestart', 'btnObsRefresh']) {
    const button = $(id);
    if (button) button.disabled = busy;
  }
  document.querySelectorAll('input[name="obsPreset"]').forEach((radio) => { radio.disabled = busy; });
  document.querySelectorAll('#obsCustom input, #obsCustom select').forEach((input) => { input.disabled = busy; });
  const preview = $('obsPreview');
  if (preview) preview.classList.toggle('is-busy', busy);
  setObsReadBusy(obsLoading);
}

async function loadObs(force = false, waitForRead = false) {
  if (!api) return;
  if (obsLoading) {
    if (!waitForRead) return;
    await obsReadFinished;
    return loadObs(force, waitForRead);
  }
  if (!force && obsDirty) return;   // 保留还没保存的布局修改
  if (force && obsDirty && !window.confirm('布局有未保存的修改，重新检测会丢弃这些修改，继续？')) return;
  const version = obsEditVersion;
  const signature = JSON.stringify(readObsForm());
  const seq = ++obsLoadSeq;
  obsLoading = true;
  if (goDesktop) obsRevision = '';
  let finishRead;
  obsReadFinished = new Promise((resolve) => { finishRead = resolve; });
  setObsReadBusy(true);
  try {
    const data = await api.get_obs_config();
    // OBS 探测可能要几秒；等待期间用户已经选预设/拖布局时，不能拿旧值盖掉。
    if (seq !== obsLoadSeq || version !== obsEditVersion
        || signature !== JSON.stringify(readObsForm())) return;
    if (!data || !data.ok) {
      const hint = $('obsHint');
      if (hint) hint.textContent = (data && data.message) || '读不到 OBS 配置';
      $('obsSummaryState').textContent = '读取 OBS 配置失败';
      $('obsSummaryDetail').textContent = goDesktop ? '请检查本地布局配置后重新检测。' : '确认 OBS 已安装，再点「重新检测」';
      $('obsSummaryDot').dataset.tone = 'warn';
      if (!obsPreviewReady) {
        const presetHint = $('obsPresetHint');
        if (presetHint) presetHint.textContent = '没读到 OBS 的当前布局；先选一套预设，或点「重新检测」。';
        renderObsPreview();
      }
      return;
    }
    obsReadReady = true;
    if (goDesktop) {
      obsRevision = data.revision || '';
      $('obsState').textContent = '未检测运行状态';
      $('obsStateRow').dataset.status = 'idle';
      $('obsScenePath').textContent = data.scenePath || '—';
      $('obsProfilePath').textContent = '不修改 OBS 配置文件';
      $('obsExePath').textContent = data.obsPath || '没找到 OBS（不影响导出）';
      $('obsSummaryState').textContent = data.sceneExists ? '已有场景文件' : '尚未导出场景';
      $('obsSummaryDetail').textContent = data.sceneReason;
      $('obsSummaryDot').dataset.tone = 'idle';
      $('obsHint').textContent = data.hostRunning ? '改动布局后请重启主播，并在 OBS 中重新导入场景。' : '预览画面前请先在「环境」页启动本地预览。';
      $('btnObsRestart').hidden = !data.hostRunning;
      state.hostAlive = Boolean(data.hostRunning);
    } else {
      const running = Boolean(data.obsRunning);
      $('obsState').textContent = running ? '运行中（生成前请先退出）' : '未运行';
      $('obsStateRow').dataset.status = running ? 'ok' : 'bad';
      $('obsScenePath').textContent = data.scenePath
        ? `${data.scenePath}${data.sceneReady ? ' · 当前布局已应用' : data.sceneExists ? ' · 文件存在，待更新' : ' · 还没生成'}`
        : '—';
      $('obsProfilePath').textContent = data.profilePath || '—';
      $('obsExePath').textContent = data.obsPath || '没找到 OBS';
      $('obsSummaryState').textContent = running ? 'OBS 正在运行' : 'OBS 未运行';
      let summary = data.sceneReady
        ? '当前布局已应用，打开时不会重复生成场景'
        : data.sceneExists ? '当前布局待应用，旧场景需要更新' : '场景还没生成，打开时会先应用当前布局';
      if (!data.sceneReady && running) summary += '；请先退出 OBS';
      $('obsSummaryDetail').textContent = summary;
      $('obsSummaryDot').dataset.tone = data.sceneReady ? 'ok' : 'warn';
      state.obsSceneOk = Boolean(data.sceneReady);
    }
    fillObsForm(data.obs || {});
    obsDirty = false;
    obsPreviewReady = true;
    renderObsPreview();
    const hint = $('obsHint');
    if (hint && !goDesktop) {
      hint.textContent = data.hostRunning
        ? '布局改动要重启主播程序才会应用；生成场景前先退出 OBS。'
        : '主播程序未启动；布局和场景保存后，下次启动生效。生成场景前先退出 OBS。';
    }
  } catch (err) {
    if (seq !== obsLoadSeq || version !== obsEditVersion
        || signature !== JSON.stringify(readObsForm())) return;
    const hint = $('obsHint');
    if (hint) hint.textContent = `读取 OBS 配置失败：${err}`;
    $('obsSummaryState').textContent = '读取 OBS 配置失败';
    $('obsSummaryDetail').textContent = goDesktop ? '请检查本地布局配置后重新检测。' : '确认 OBS 已安装，再点「重新检测」';
    $('obsSummaryDot').dataset.tone = 'warn';
  } finally {
    // 保存布局可以让读取结果过期，释放读取锁后才允许操作补读。
    obsLoading = false;
    obsReadAttempted = true;
    obsReadFinished = null;
    setObsReadBusy(false);
    finishRead();
  }
}

async function saveObs(generate = false, openAfter = false) {
  if (!api || obsBusy || toolBusy) return { ok: false };
  obsBusy = true;
  toolBusy = true;
  if (generate) obsLoadSeq += 1;
  setObsBusy(true);
  setToolBusy(true);
  const button = openAfter ? $('btnObsOpen') : generate ? $('btnObsApply') : $('btnObsSave');
  const label = button.textContent;
  button.textContent = openAfter ? '准备场景并打开…' : generate ? (goDesktop ? '正在导出…' : '应用并生成中…') : '保存中…';
  const fail = (message) => {
    $('obsHint').textContent = message;
    appendLog(message, 'bad');
    hideProgress(0);
    return { ok: false, message };
  };
  try {
    if (goDesktop) {
      if (openAfter || obsLoading || !obsRevision) return fail('请先重新检测布局后再保存。');
      const obs = readObsForm();
      const error = validateObsForm(obs);
      if (error) return fail(error);
      const saved = await api.save_obs_config({obs, revision: obsRevision});
      if (!saved.ok) return fail(saved.conflict ? '设置已变化，草稿已保留。请重新检测后再修改并保存。' : saved.message);
      obsDirty = false;
      obsRevision = saved.revision;
      const result = generate ? await api.make_obs_scene(obsRevision) : saved;
      if (!result.ok) return fail('布局已保存。' + result.message);
      await loadObs(false, true);
      $('obsHint').textContent = result.message;
      appendLog(result.message, 'ok');
      await refresh();
      return result;
    }
    let current = null;
    if (generate) {
      current = await api.get_obs_config();
      if (!current || !current.ok) return fail(current?.message || '读取 OBS 配置失败，未打开 OBS');
      if (current.obsRunning) {
        if (openAfter && current.sceneReady && !obsDirty) {
          const message = 'OBS 已在运行，当前布局已应用，无需重复打开。';
          $('obsHint').textContent = message;
          appendLog(message, 'ok');
          return { ok: true, alreadyRunning: true, message };
        }
        return fail('OBS 正在运行；请先完全退出 OBS，再应用布局或打开。');
      }
      if (openAfter && obsDirty && !window.confirm('当前布局有待应用的修改，保存并生成场景后打开 OBS？')) {
        $('obsHint').textContent = '已取消打开 OBS，布局修改已保留。';
        return { ok: false, cancelled: true };
      }
      if (!obsDirty) {
        fillObsForm(current.obs || {});
        obsPreviewReady = true;
        renderObsPreview();
      }
    }
    const obs = readObsForm();
    const error = validateObsForm(obs);
    if (error) return fail(error);
    if (!generate) obsLoadSeq += 1;
    const needsApply = !openAfter || obsDirty || !current.sceneReady;
    let result = { ok: true };
    let hostRunning = Boolean(current?.hostRunning);
    if (needsApply) {
      const saved = await api.save_obs_config({ obs });
      if (!saved || !saved.ok) return fail(saved?.message || '保存 OBS 布局失败');
      appendLog(saved.message || 'OBS 布局已保存', 'ok');
      hostRunning = Boolean(saved.hostRunning);
      showObsPending();
      if (!generate) {
        obsDirty = false;
        await loadObs(false, true);
        $('obsHint').textContent = saved.hostRunning
          ? '只保存了布局，OBS 场景尚未更新；先退出 OBS，点「应用并生成场景」，再重启主播程序。'
          : '只保存了布局，OBS 场景尚未更新；先退出 OBS，点「应用并生成场景」，再启动主播程序。';
        return saved;
      }
      if (saved.obsRunning) return fail('布局已保存，但 OBS 正在运行；先完全退出 OBS 再应用场景。');
      setProgress(3, '生成 OBS 场景…', 'obs');
      result = await api.make_obs_scene();
      if (!result || !result.ok) return fail(result?.message || '生成 OBS 场景失败，未打开 OBS');
      appendLog(result.message || 'OBS 场景已生成', 'ok');
      setProgress(100, 'OBS 场景已生成', 'obs');
      hideProgress(1400);
      obsDirty = false;
      await loadObs(false, true);
    }
    if (openAfter) {
      button.textContent = '正在打开 OBS…';
      result = await api.open_obs();
      if (!result || !result.ok) return fail(result?.message || '打开 OBS 失败');
      appendLog(result.message || '正在打开 OBS', 'ok');
      $('obsHint').textContent = (result.message || '正在打开 OBS')
        + (hostRunning ? '；布局有改动时，重启主播程序后生效。' : '；启动主播程序后可查看直播画面。');
    } else {
      $('obsHint').textContent = hostRunning
        ? '场景已生成；点「重启主播程序」后布局生效。'
        : '场景已生成；启动主播程序后布局生效。';
    }
    return result;
  } catch (err) {
    return fail(`OBS 操作失败：${err}`);
  } finally {
    button.textContent = label;
    obsBusy = false;
    toolBusy = false;
    setObsBusy(false);
    setToolBusy(false);
  }
}

async function openObsFromPage() {
  if (obsLoading || !obsReadReady) return { ok: false };
  return saveObs(true, true);
}

async function previewObs() {
  if (!api || obsBusy || toolBusy) return;
  obsBusy = true;
  setObsBusy(true);
  try {
    const result = await api.open_preview();
    appendLog(result.message || '', result.ok ? 'ok' : 'bad');
    $('obsHint').textContent = result.message || '';
  } catch (err) {
    $('obsHint').textContent = `打开预览失败：${err}`;
  } finally {
    obsBusy = false;
    setObsBusy(false);
  }
}

/* ---------- 启动器主题（只改颜色，不重建设置表单） ---------- */
const THEME_TOKENS = ['bg', 'sidebar', 'surface', 'sunk', 'sunk-2', 'line', 'line-soft', 'line-strong',
  'text', 'text-2', 'text-3', 'accent', 'accent-hover', 'accent-soft', 'accent-line',
  'ok', 'ok-soft', 'ok-line', 'warn', 'warn-soft', 'warn-line', 'bad', 'bad-soft', 'bad-line'];
let launcherThemeId = '';
let themeSelectionDirty = false;
let themeLoadSeq = 0;
let themeBusy = false;

function applyLauncherTheme(data) {
  const tokens = data?.tokens;
  if (!tokens || typeof tokens !== 'object' || Array.isArray(tokens)
      || Object.entries(tokens).some(([key, value]) => !THEME_TOKENS.includes(key)
        || typeof value !== 'string' || !/^#[0-9a-f]{6}$/i.test(value))) return false;
  const root = document.documentElement;
  if (!root?.style?.setProperty) return false;
  for (const key of THEME_TOKENS) {
    if (tokens[key]) root.style.setProperty(`--${key}`, tokens[key]);
    else root.style.removeProperty(`--${key}`);
  }
  for (const [key, fallback] of [['accent', '#2b5cd9'], ['ok', '#0d7a52']]) {
    const color = tokens[key] || fallback;
    const linear = [1, 3, 5].map(index => parseInt(color.slice(index, index + 2), 16) / 255)
      .map(value => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4);
    const luminance = linear.reduce((sum, value, index) => sum + value * [0.2126, 0.7152, 0.0722][index], 0);
    root.style.setProperty(`--on-${key}`, (luminance + 0.05) / 0.05 >= 1.05 / (luminance + 0.05) ? '#000000' : '#ffffff');
  }
  return true;
}

function renderThemeChoices() {
  const select = $('launcherTheme');
  if (!select) return;
  const draft = select.value;
  select.replaceChildren(new Option('默认主题', ''));
  for (const item of pluginItems) {
    if (item.installed && item.enabled && item.installedCompatible !== false
        && (item.installedType || item.type) === 'theme') {
      select.appendChild(new Option(item.installedManifest?.name || item.name || item.id, item.id));
    }
  }
  const target = themeSelectionDirty ? draft : launcherThemeId;
  select.value = [...select.options].some(option => option.value === target) ? target : '';
}

async function loadLauncherTheme() {
  if (!api?.get_launcher_theme || themeBusy) return;
  const seq = ++themeLoadSeq;
  try {
    const result = await api.get_launcher_theme();
    if (seq !== themeLoadSeq || !result?.ok || !applyLauncherTheme(result)) return;
    launcherThemeId = result.pluginId || '';
    renderThemeChoices();
    if ($('themeStatus')) $('themeStatus').textContent = result.message || `当前：${result.name || '默认主题'}`;
  } catch (err) {
    if (seq === themeLoadSeq && $('themeStatus')) $('themeStatus').textContent = `主题读取失败：${err}`;
  }
}

async function changeLauncherTheme(pluginId, preview = false) {
  if (!api || themeBusy || toolBusy || pluginBusy) return;
  const method = preview ? api.preview_launcher_theme : api.set_launcher_theme;
  if (!method) return;
  themeBusy = true; toolBusy = true; themeLoadSeq += 1; setToolBusy(true);
  try {
    const result = await method.call(api, pluginId);
    if (!result?.ok || !applyLauncherTheme(result)) throw new Error(result?.message || '主题响应无效');
    if (!preview) { launcherThemeId = result.pluginId || ''; themeSelectionDirty = false; }
    $('launcherTheme').value = result.pluginId || '';
    $('themeStatus').textContent = preview ? '临时预览中；点击应用保存，或恢复默认。' : (result.message || '主题已应用');
  } catch (err) {
    $('themeStatus').textContent = `主题操作失败：${err}`;
  } finally {
    themeBusy = false; toolBusy = false; setToolBusy(false);
  }
}

/* ---------- 插件市场 ---------- */

let pluginItems = [];
let pluginRemote = '';
let pluginBusy = false;
let pluginDetailId = '';
let pluginLoadSeq = 0;
let pluginListLoaded = false;
let pluginListLoading = false;
let pluginListError = '';
let pluginLocal = '';
let pluginSourceKind = '';
let pluginRestartRequired = false;
let pluginFeedback = { text: '', tone: '', id: '' };
let pluginReturnTarget = null;
const PLUGIN_ACTION_LABELS = { install: '安装', update: '更新', uninstall: '卸载', enable: '启用', disable: '停用', rollback: '回滚', deps: '补装依赖', apply: '应用主题', startup: goDesktop ? '查看预设' : '执行预设' };

function pluginRuntime(item) {
  if (!item.installed) return ['未安装', ''];
  const runtime = { loaded: ['已加载', 'ok'], failed: ['加载失败', 'bad'], disabled: ['未加载（已停用）', ''],
    pending: ['待重启生效', 'warn'], stopped: ['主播程序未运行', ''], unknown: ['加载状态未知', ''],
    launcher: ['启动器可用', 'ok'], loading: ['正在加载', 'warn'], host: ['宿主适配器可用', 'ok'], limited: ['达到运行限额', 'warn'] };
  return runtime[item.runtimeStatus] || runtime.unknown;
}

function pluginActionBlocked(item, action) {
  if (action === 'detail') return false;
  if (pluginBusy || toolBusy) return true;
  if (['install', 'update'].includes(action)) return item.compatible === false;
  if (action === 'enable') return item.installedCompatible === false;
  if (['apply', 'startup'].includes(action)) return !item.installed || !item.enabled || item.installedCompatible === false;
  return false;
}

function pluginFocusKey(node) {
  const card = node?.closest('.plugin-card');
  return card ? { id: card.dataset.pluginId, action: node.dataset.pluginAction || '' } : null;
}

function restorePluginFocus(key) {
  if (!key) return;
  const card = [...$('pluginGrid').querySelectorAll('.plugin-card')].find(node => node.dataset.pluginId === key.id);
  const action = card && [...card.querySelectorAll('[data-plugin-action]')].find(node => node.dataset.pluginAction === key.action && !node.disabled);
  (action || card || $('btnPluginRefresh')).focus({ preventScroll: true });
}

function setPluginFeedback(text, tone = '', id = '') {
  pluginFeedback = { text, tone, id };
  for (const slot of [$('pluginHint'), $('pdStatus')]) {
    if (!slot) continue;
    slot.textContent = text;
    slot.dataset.tone = tone;
    slot.title = text;
  }
}

function syncPluginControls() {
  const busy = pluginBusy || toolBusy || themeBusy;
  for (const id of ['btnPreviewTheme', 'btnApplyTheme', 'btnResetTheme', 'launcherTheme', 'btnLoadPluginSource', 'btnClearPluginSource', 'btnChoosePluginSource',
    'btnPluginRestart', 'btnPluginRestartNow', 'btnPluginRefresh', 'btnObsRestart']) {
    const node = $(id); if (node) node.disabled = busy;
  }
  if ($('btnRefreshLocalPluginSource')) $('btnRefreshLocalPluginSource').disabled = busy || !pluginLocal;
  for (const button of document.querySelectorAll('[data-plugin-action]')) {
    const item = pluginItems.find(entry => entry.id === button.dataset.pluginId) || {};
    button.disabled = pluginActionBlocked(item, button.dataset.pluginAction);
  }
  $('pluginDetail')?.setAttribute('aria-busy', String(busy));
  if ($('pluginRestartNotice')) $('pluginRestartNotice').hidden = !pluginRestartRequired;
}

function beginPluginOperation(text, id = '') {
  pluginBusy = true;
  toolBusy = true;
  pluginLoadSeq += 1;
  pluginListLoading = false;
  setPluginFeedback(text, 'idle', id);
  setToolBusy(true);
  renderPlugins();
}

function endPluginOperation() {
  pluginBusy = false;
  toolBusy = false;
  setToolBusy(false);
  renderPlugins();
  if (pluginDetailId) {
    const fresh = pluginItems.find(entry => entry.id === pluginDetailId);
    if (fresh) openPluginDetail(fresh);
    else closePluginDetail();
  }
}

function pluginTypeName(type) {
  return { python: '运行时', wasm: 'WASM 沙箱', persona: '人设', game: '游戏', theme: '主题', startup: '启动预设', relay: '本机中转' }[type] || type;
}

function pluginSourceName(item) {
  if (item.source === 'local') return '本地市场';
  if (item.builtin) return '内置';
  if (item.source === 'remote') return '社区源';
  return '已安装';
}

function mdInline(text) {
  return esc(text)
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,
      (_, label, url) => `<a href="${url.replace(/"/g, '&quot;')}" data-ext="1">${label}</a>`);
}

function markdown(text) {
  const lines = String(text || '').replace(/\r\n?/g, '\n').split('\n');
  const out = [];
  let inCode = false;
  let code = [];
  let list = '';
  const closeList = () => { if (list) { out.push(`</${list}>`); list = ''; } };
  for (const raw of lines) {
    const line = raw.replace(/\s+$/, '');
    if (/^```/.test(line)) {
      closeList();
      if (inCode) { out.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`); code = []; inCode = false; }
      else inCode = true;
      continue;
    }
    if (inCode) { code.push(raw); continue; }
    if (!line.trim()) { closeList(); continue; }
    const heading = /^(#{1,3})\s+(.+)$/.exec(line);
    if (heading) { closeList(); const n = heading[1].length; out.push(`<h${n}>${mdInline(heading[2])}</h${n}>`); continue; }
    const bullet = /^\s*[-*+]\s+(.+)$/.exec(line);
    if (bullet) { if (list !== 'ul') { closeList(); out.push('<ul>'); list = 'ul'; } out.push(`<li>${mdInline(bullet[1])}</li>`); continue; }
    const ordered = /^\s*\d+[.)]\s+(.+)$/.exec(line);
    if (ordered) { if (list !== 'ol') { closeList(); out.push('<ol>'); list = 'ol'; } out.push(`<li>${mdInline(ordered[1])}</li>`); continue; }
    const quote = /^>\s?(.*)$/.exec(line);
    if (quote) { closeList(); out.push(`<blockquote>${mdInline(quote[1])}</blockquote>`); continue; }
    closeList();
    out.push(`<p>${mdInline(line)}</p>`);
  }
  closeList();
  if (inCode) out.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`);
  return out.join('');
}

// 没有可用图片时沿用名称首字 / ID / 中点字标。
function pluginIcon(item) {
  const name = String(item.name || item.id || '').trim();
  return name ? name.slice(0, 1) : '·';
}

function pluginIconData(item) {
  // icon 是 manifest 文件名，不是 URL；只接受 API 提供的受限 PNG 数据。
  const data = item.icon_data;
  const prefix = 'data:image/png;base64,';
  const maxBytes = 128 * 1024;
  if (typeof data !== 'string' || !data.startsWith(prefix)
    || data.length > prefix.length + Math.ceil(maxBytes / 3) * 4) return '';
  const encoded = data.slice(prefix.length);
  if (!encoded || encoded.length % 4 || !/^[A-Za-z0-9+/]+={0,2}$/.test(encoded)) return '';
  try {
    const png = atob(encoded);
    if (png.length < 33 || png.length > maxBytes
      || !png.startsWith('\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR')) return '';
    const uint32 = offset => png.charCodeAt(offset) * 0x1000000
      + png.charCodeAt(offset + 1) * 0x10000 + png.charCodeAt(offset + 2) * 0x100 + png.charCodeAt(offset + 3);
    const width = uint32(16), height = uint32(20);
    return width > 0 && width <= 512 && height > 0 && height <= 512 ? data : '';
  } catch (_) {
    return '';
  }
}

function renderPluginIcon(box, item) {
  const fallback = pluginIcon(item);
  box.textContent = fallback;
  box.setAttribute('aria-hidden', 'true');
  const data = pluginIconData(item);
  if (!data) return;
  const image = document.createElement('img');
  image.setAttribute('alt', '');
  image.addEventListener('error', () => {
    // 详情可能已经切换到另一插件；旧图片的迟到事件不得覆盖新内容。
    if (image.parentElement === box) box.textContent = fallback;
  });
  box.replaceChildren(image);
  image.setAttribute('src', data);
}

function pluginFact(box, label, value) {
  if (!value) return;
  const fact = document.createElement('div');
  fact.className = 'pd-fact';
  const key = document.createElement('span');
  key.className = 'k';
  key.textContent = label;
  const text = document.createElement('span');
  text.className = 'v';
  text.textContent = value;
  fact.append(key, text);
  box.appendChild(fact);
}

function pluginPermissionLabel(perm) {
  return { speak: '发言', memory: '记忆', status: '读取状态' }[perm] || perm;
}

const modalStack = [];
const modalReturnFocus = new Map();

function modalFocusables(modal) {
  return [...modal.querySelectorAll('button, a[href], input, select, textarea, [tabindex]')]
    .filter((node) => !node.disabled && node.getAttribute('tabindex') !== '-1'
      && !node.closest('[hidden]') && node.getClientRects().length);
}

function openModal(modal, initial) {
  if (modal.hidden) {
    modalReturnFocus.set(modal, document.activeElement);
    modalStack.push(modal);
  }
  modal.hidden = false;
  document.body.classList.add('modal-open');
  if (initial) initial.focus();
}

function closeModal(modal) {
  if (modal.hidden) return;
  modal.hidden = true;
  const index = modalStack.indexOf(modal);
  if (index >= 0) modalStack.splice(index, 1);
  document.body.classList.toggle('modal-open', modalStack.length > 0);
  const opener = modalReturnFocus.get(modal);
  modalReturnFocus.delete(modal);
  if (opener && document.contains(opener)) opener.focus();
}

function openPluginDetail(item) {
  if (!item) return;
  pluginDetailId = item.id;
  const modal = $('pluginDetail');
  if (!modal) return;
  const opening = modal.hidden;
  if (opening) pluginReturnTarget = pluginFocusKey(document.activeElement);
  $('pdStatus').textContent = pluginFeedback.text;
  $('pdStatus').dataset.tone = pluginFeedback.tone;
  renderPluginIcon($('pdIcon'), item);
  $('pdName').textContent = item.name || item.id;
  $('pdMeta').textContent = [item.author || '未知作者', pluginTypeName(item.type),
    pluginSourceName(item), `v${item.version || '0.0.0'}`].join(' · ');
  $('pdDesc').textContent = item.description || '这个插件没有填写说明。';
  const facts = $('pdFacts');
  facts.replaceChildren();
  pluginFact(facts, '版本', `v${item.version || '0.0.0'}`);
  pluginFact(facts, '安装版本', item.installed ? (item.installedVersion ? `v${item.installedVersion}` : '已安装') : '未安装');
  pluginFact(facts, '插件 ID', item.id);
  pluginFact(facts, '配置', item.installed ? (item.enabled ? '已启用（不代表已加载）' : '已停用') : '未安装');
  pluginFact(facts, '运行状态', pluginRuntime(item)[0]);
  pluginFact(facts, '运行错误', item.runtimeError);
  if (goDesktop) {
    pluginFact(facts, '实际加载版本', item.loadedVersion);
    pluginFact(facts, '包 SHA256', item.sha256);
    pluginFact(facts, '权限', (item.permissions || []).join('、') || '无');
    pluginFact(facts, '来源签名', item.signatureStatus || (item.builtin ? '随主程序提供' : '未签名'));
  }
  pluginFact(facts, '市场版本兼容性', item.compatible === false ? (item.compatibilityReason || `apiVersion ${item.apiVersion || '未知'} 不兼容`) : '未发现兼容性限制');
  if (item.installed) {
    pluginFact(facts, '安装版本兼容性', item.installedCompatible === false ? (item.installedCompatibilityReason || `apiVersion ${item.installedApiVersion || '未知'} 不兼容`) : '未发现兼容性限制');
    pluginFact(facts, '安装类型', pluginTypeName(item.installedType || item.type));
    pluginFact(facts, '安装适配器', item.installedGame?.kind);
  }
  const settings = $('pdSettings');
  settings.replaceChildren();
  if ((item.installedType || item.type) === 'game' || item.type === 'game') {
    const button = document.createElement('button');
    button.type = 'button'; button.className = 'ghost-btn'; button.textContent = '前往游戏设置';
    button.addEventListener('click', () => openPluginGameSettings(item));
    settings.appendChild(button);
  } else {
    settings.textContent = item.type === 'game' ? '安装后可在游戏页配置适配器与运行环境。' : '此类插件没有独立设置页；使用说明见下方 README。';
  }
  pluginFact(facts, '类型', pluginTypeName(item.type));
  pluginFact(facts, '来源', pluginSourceName(item));
  pluginFact(facts, '作者', item.author || '未知作者');
  if (item.license) pluginFact(facts, '许可证', item.license);
  if (item.game && item.game.kind) pluginFact(facts, '游戏适配器', item.game.kind);
  if (item.game && (item.game.capabilities || []).length) pluginFact(facts, '能力', item.game.capabilities.join('、'));
  if ((item.permissions || []).length) pluginFact(facts, '权限', item.permissions.map(pluginPermissionLabel).join('、'));
  else if (item.type === 'python') pluginFact(facts, '权限', '未声明（按本机可信代码完整访问）');
  if ((item.requirements || []).length) pluginFact(facts, '额外依赖', item.requirements.join('、'));
  if ((item.tags || []).length) pluginFact(facts, '标签', item.tags.join('、'));

  const links = $('pdLinks');
  links.replaceChildren();
  const addLink = (label, url) => {
    if (goDesktop) return;
    if (!url || !/^https?:\/\//i.test(url)) return;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'pd-link';
    button.textContent = label;
    button.addEventListener('click', async () => {
      const result = await api.open_url(url).catch(() => null);
      if (result && !result.ok) appendLog(result.message || '打不开链接', 'bad');
    });
    links.appendChild(button);
  };
  addLink('GitHub', item.repository);
  if (item.homepage && item.homepage !== item.repository) addLink('主页', item.homepage);
  if (item.game && item.game.kind) addLink('插件市场', 'https://github.com/cv-superding/OpenLiveGo-plugin-market');

  const readme = $('pdReadme');
  if (goDesktop) { readme.textContent = item.readme || '这个插件没有 README。'; readme.style.whiteSpace = 'pre-wrap'; }
  else readme.innerHTML = item.readme
    ? markdown(item.readme)
    : '<p class="note">这个插件没有 README；如果有 GitHub 链接，可以打开仓库查看。</p>';
  for (const anchor of readme.querySelectorAll('a[data-ext]')) {
    if (goDesktop) { anchor.replaceWith(anchor.textContent); continue; }
    anchor.addEventListener('click', (event) => {
      event.preventDefault();
      api.open_url(anchor.href).catch(() => {});
    });
  }

  const actions = $('pdActions');
  actions.replaceChildren();
  const addAction = (label, action, primary = false) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = primary ? 'btn btn-primary' : 'ghost-btn';
    if (action === 'uninstall') button.dataset.danger = '1';
    button.textContent = label;
    button.dataset.pluginId = item.id;
    button.dataset.pluginAction = action;
    button.disabled = pluginActionBlocked(item, action);
    button.addEventListener('click', () => {
      if (action === 'detail') openPluginDetail(item);
      else runPluginAction(item, action);
    });
    actions.appendChild(button);
  };
  if (!item.installed) addAction('安装', 'install', true);
  else {
    addAction(item.enabled ? '停用' : '启用', item.enabled ? 'disable' : 'enable');
    if (item.updateAvailable) addAction('更新', 'update', true);
    if (item.rollbackAvailable) addAction('回滚', 'rollback');
    if (goDesktop && item.goRuntime) {
      if (item.enabled) addAction('热重载', 'reload');
      if (item.enabled && item.goRuntime.role === 'game') addAction('游戏数据源', 'game-source');
      if (Object.keys(item.configSchema || {}).length) addAction('插件设置', 'config');
    }
    const installedType = item.installedType || item.type;
    if (installedType === 'theme') addAction('应用主题', 'apply', true);
    if (installedType === 'startup') addAction(goDesktop ? '查看预设' : '预览并执行', 'startup', true);
    if (goDesktop && installedType === 'relay' && item.enabled) addAction('管理中转', 'relay', true);
    if (!goDesktop && !['theme', 'startup'].includes(installedType) && (item.installedManifest?.requirements || item.requirements || []).length) addAction('补装依赖', 'deps');
    addAction('卸载', 'uninstall');
  }
  syncPluginControls();
  openModal(modal, opening ? $('pdClose') : null);
}

function closePluginDetail() {
  pluginDetailId = '';
  const modal = $('pluginDetail');
  if (modal) closeModal(modal);
  if (pluginReturnTarget) restorePluginFocus(pluginReturnTarget);
  pluginReturnTarget = null;
}

function renderPlugins() {
  const grid = $('pluginGrid');
  if (!grid) return;
  const focus = $('pluginDetail').hidden ? pluginFocusKey(document.activeElement) : null;
  grid.replaceChildren();
  grid.setAttribute('aria-busy', String(pluginListLoading || pluginBusy));
  const listStatus = $('pluginListStatus');
  listStatus.textContent = pluginListError
    ? `读取失败：${pluginListError}${pluginListLoaded ? '；保留上次列表，状态可能过时。' : '；尚未读到可信列表，请刷新重试。'}`
    : pluginListLoading ? '正在读取插件列表…' : pluginListLoaded ? '插件列表已读取' : '插件列表尚未读取';
  listStatus.dataset.tone = pluginListError ? 'bad' : 'idle';
  syncPluginControls();
  const search = ($('pluginSearch').value || '').trim().toLowerCase();
  const type = $('pluginType').value;
  const installedOnly = Boolean($('pluginInstalledOnly') && $('pluginInstalledOnly').checked);
  const items = pluginItems.filter((item) => {
    if (installedOnly && !item.installed) return false;
    if ($('pluginUpdatesOnly').checked && !(item.installed && item.updateAvailable)) return false;
    if (type && item.type !== type && item.installedType !== type) return false;
    if (!search) return true;
    const haystack = [item.id, item.name, item.description, item.author, item.game?.kind, item.installedGame?.kind, ...(item.tags || [])].join(' ').toLowerCase();
    return haystack.includes(search);
  });
  const count = $('pluginCount');
  if (count) {
    const installed = items.filter((item) => item.installed).length;
    count.textContent = `${items.length} / ${pluginItems.length} 个插件 · ${installed} 个已安装${pluginListError ? '（上次列表）' : ''}`;
  }
  if (!items.length) {
    const empty = document.createElement('div');
    empty.className = 'empty-note';
    empty.textContent = !pluginListLoaded ? (pluginListLoading ? '正在读取…' : '尚未读到插件列表，请刷新重试')
      : pluginItems.length ? '没有匹配的插件' : '当前插件源里还没有插件';
    if (search || type || installedOnly || $('pluginUpdatesOnly').checked) {
      const reset = document.createElement('button');
      reset.type = 'button'; reset.className = 'ghost-btn'; reset.dataset.pluginReset = '1'; reset.textContent = '清除搜索与筛选';
      reset.addEventListener('click', () => {
        $('pluginSearch').value = ''; $('pluginType').value = '';
        $('pluginInstalledOnly').checked = false; $('pluginUpdatesOnly').checked = false;
        renderPlugins(); $('pluginSearch').focus();
      });
      empty.appendChild(reset);
    }
    grid.appendChild(empty);
    if (focus) restorePluginFocus(focus);
    return;
  }
  for (const item of items) {
    const card = document.createElement('article');
    card.className = `plugin-card is-clickable${item.installed ? ' is-installed' : ''}${item.enabled ? ' is-enabled' : ''}`;
    card.tabIndex = 0;
    card.dataset.pluginId = item.id;
    card.setAttribute('aria-label', `${item.name || item.id}，查看插件详情`);
    card.addEventListener('click', (event) => { if (!event.target.closest('button, a')) openPluginDetail(item); });
    card.addEventListener('keydown', (event) => {
      if (event.target.closest('button, a')) return;
      if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); openPluginDetail(item); }
    });

    // 卡片头：类型图标 + 名称/元信息 + 状态徽章，一眼看出「这是什么、装没装」
    const top = document.createElement('div');
    top.className = 'plugin-top';

    const icon = document.createElement('span');
    icon.className = 'plugin-icon';
    renderPluginIcon(icon, item);

    const title = document.createElement('div');
    title.className = 'plugin-title';
    const name = document.createElement('span');
    name.className = 'plugin-name';
    name.textContent = item.name;
    const meta = document.createElement('span');
    meta.className = 'plugin-meta';
    // 内置插件不必反复标「内置」，只有社区源才值得提示
    meta.textContent = [item.author || '未知作者', pluginTypeName(item.type),
      item.builtin ? '' : pluginSourceName(item), `v${item.version || '0.0.0'}`]
      .filter(Boolean).join(' · ');
    meta.title = meta.textContent;
    title.append(name, meta);

    const status = document.createElement('span');
    status.className = 'plugin-status';
    const [runtimeLabel, runtimeTone] = pluginRuntime(item);
    status.textContent = runtimeLabel;
    status.dataset.tone = runtimeTone;
    top.append(icon, title, status);
    card.appendChild(top);
    const badges = document.createElement('div'); badges.className = 'plugin-badges';
    if (item.installed) badges.appendChild(Object.assign(document.createElement('span'), {
      textContent: `${item.enabled ? '配置已启用' : '已停用'} · 安装 v${item.installedVersion || '未知'}`,
    }));
    if (item.installed && item.updateAvailable) {
      const badge = document.createElement('span'); badge.className = 'plugin-status'; badge.dataset.tone = 'warn';
      badge.textContent = `可更新 v${item.version || '未知'}`; badges.appendChild(badge);
    }
    if (item.compatible === false || (item.installed && item.installedCompatible === false)) {
      const warning = document.createElement('span'); warning.className = 'plugin-status'; warning.dataset.tone = 'bad';
      warning.textContent = item.compatible === false ? (item.compatibilityReason || '市场版本 apiVersion 不兼容')
        : (item.installedCompatibilityReason || '安装版本 apiVersion 不兼容');
      badges.appendChild(warning);
    }
    card.appendChild(badges);

    const desc = document.createElement('p');
    desc.className = 'plugin-desc';
    desc.textContent = item.description || '没有说明';
    card.appendChild(desc);

    if ((item.tags || []).length) {
      const tags = document.createElement('div');
      tags.className = 'plugin-tags';
      for (const tag of item.tags) {
        const chip = document.createElement('span');
        chip.className = 'tag';
        chip.textContent = tag;
        tags.appendChild(chip);
      }
      card.appendChild(tags);
    }

    if ((item.permissions || []).length) {
      const perms = document.createElement('div');
      perms.className = 'plugin-perms';
      perms.textContent = `权限：${item.permissions.map(pluginPermissionLabel).join('、')}`;
      card.appendChild(perms);
    }

    // 卡片上只留一个主操作 + 一个安静的「详情」；GitHub / 卸载 放进详情抽屉，
    // 免得每张卡都排一墙同权重的按钮
    const actions = document.createElement('div');
    actions.className = 'plugin-actions';
    const addAction = (label, action, kind = 'ghost') => {
      const button = document.createElement('button');
      button.type = 'button';
      // 列表里不放实心按钮：一屏五张卡五个蓝块，页面就没有主操作了。
      // 该显眼的那一个用强调色文字区分，hover 再填充。
      button.className = kind === 'quiet' ? 'link-btn' : 'ghost-btn';
      if (kind === 'primary') button.dataset.accent = '1';
      button.textContent = label;
      button.dataset.pluginId = item.id;
      button.dataset.pluginAction = action;
      button.disabled = pluginActionBlocked(item, action);
      button.addEventListener('click', (event) => {
        event.stopPropagation();
        if (action === 'detail') openPluginDetail(item);
        else runPluginAction(item, action);
      });
      actions.appendChild(button);
    };
    if (!item.installed) {
      addAction('安装', 'install', 'primary');
    } else {
      if (item.updateAvailable) addAction('更新', 'update', 'primary');
      const installedType = item.installedType || item.type;
      if (installedType === 'theme') addAction('应用主题', 'apply', 'primary');
      if (installedType === 'startup') addAction(goDesktop ? '查看预设' : '预览并执行', 'startup', 'primary');
      if (goDesktop && installedType === 'relay' && item.enabled) addAction('管理中转', 'relay', 'primary');
      addAction(item.enabled ? '停用' : '启用', item.enabled ? 'disable' : 'enable');
      if (item.rollbackAvailable) addAction('回滚', 'rollback');
    if (goDesktop && item.goRuntime) {
      if (item.enabled) addAction('热重载', 'reload');
      if (item.enabled && item.goRuntime.role === 'game') addAction('游戏数据源', 'game-source');
      if (Object.keys(item.configSchema || {}).length) addAction('插件设置', 'config');
    }
    }
    addAction('详情', 'detail', 'quiet');
    // 操作反馈放在按钮行右侧的固定槽位里：槽位常驻、只占一行，
    // 点「安装」前后卡片高度不变，同一行其它卡片不会被顶下去
    const feedback = document.createElement('p');
    feedback.className = 'plugin-feedback';
    feedback.dataset.tone = pluginFeedback.id === item.id ? pluginFeedback.tone : '';
    feedback.textContent = pluginFeedback.id === item.id ? pluginFeedback.text : '';
    feedback.title = feedback.textContent;
    if (feedback.textContent) { feedback.setAttribute('role', 'status'); feedback.setAttribute('aria-live', 'polite'); }
    actions.appendChild(feedback);
    card.appendChild(actions);
    grid.appendChild(card);
  }
  syncPluginControls();
  if (focus) restorePluginFocus(focus);
}

async function loadPlugins() {
  if (!api) return;
  const seq = ++pluginLoadSeq;
  const sourceBefore = $('pluginSource').value;
  const sourceClean = sourceBefore === pluginRemote;
  pluginListLoading = true;
  renderPlugins();
  try {
    const data = await api.list_plugins();
    if (seq !== pluginLoadSeq) return;
    if (!data || data.ok !== true || !Array.isArray(data.items)) {
      pluginListError = data?.message || '读不到插件列表或响应无效';
      return;
    }
    pluginItems = data.items;
    renderThemeChoices();
    pluginListLoaded = true;
    pluginListError = '';
    pluginRemote = data.remoteSource || '';
    pluginLocal = data.localSource || '';
    pluginSourceKind = data.sourceKind || (pluginLocal ? 'local' : pluginRemote ? 'remote' : 'builtin');
    if (typeof data.hostRunning === 'boolean') state.hostAlive = data.hostRunning;
    if (data.restartRequired || pluginItems.some(item => item.runtimeStatus === 'pending')) pluginRestartRequired = true;
    const sourceInput = $('pluginSource');
    if (sourceInput && sourceClean && sourceInput.value === sourceBefore) sourceInput.value = pluginRemote;
    const hint = $('pluginSourceHint');
    if (hint) hint.textContent = pluginSourceKind === 'local' ? `当前：本地市场 ${pluginLocal}`
      : pluginSourceKind === 'remote' ? `当前：远程插件源 ${pluginRemote}` : '当前：内置插件源';
    syncGameNav();
    if (pluginDetailId) {
      const fresh = pluginItems.find(entry => entry.id === pluginDetailId);
      if (fresh) openPluginDetail(fresh);
    }
    return data;
  } catch (err) {
    if (seq !== pluginLoadSeq) return;
    pluginListError = String(err);
    appendLog(`读取插件列表失败：${err}`, 'bad');
  } finally {
    if (seq === pluginLoadSeq) { pluginListLoading = false; renderPlugins(); }
  }
}

async function syncGameAdapters() {
  const seq = ++gamesMetaSeq;
  const data = await api.get_games().catch(() => null);
  if (seq !== gamesMetaSeq || !data || !data.ok || !Array.isArray(data.games)) return;
  captureGameDraft();
  if (gamesCache) {
    // The catalogue owns metadata only; it must never replace drafts on hidden pages.
    gamesCache = { ...gamesCache, kinds: data.kinds || {}, gameKinds: data.gameKinds || {} };
    renderGames(gamesCache);
  } else {
    acceptGames(data);
    if (goDesktop) gamesReadReady = true;
  }
  if (goDesktop) syncGameWriteControls();
  await loadGameEnvironment();
}

function startupActionFeedback(plan, result) {
  const text = (value, limit = 1000) => typeof value === 'string' ? value.trim().slice(0, limit) : '';
  const steps = Array.isArray(plan?.steps) ? plan.steps : [];
  const valid = result && !Array.isArray(result) && typeof result.ok === 'boolean';
  const cancelled = valid && result.cancelled === true;
  const needsConfirmation = valid && result.needsConfirmation === true;
  const completed = new Set();
  if (valid && !cancelled && !needsConfirmation && Array.isArray(result.completed)) {
    // Only this plan's ordered prefix can establish completed actions.
    for (const [index, step] of steps.entries()) {
      if (result.completed[index]?.id !== step.id || result.failedStep === step.id) break;
      completed.add(step.id);
    }
  }
  const failed = !cancelled && !needsConfirmation && steps.find(step => step.id === result?.failedStep);
  const ok = valid && result.ok === true && !cancelled && !needsConfirmation && !result.failedStep
    && result.partial !== true && Array.isArray(result.completed)
    && result.completed.length === steps.length && completed.size === steps.length;
  const invalid = !valid || (result.ok === true && !ok && !cancelled && !needsConfirmation);
  const lines = [cancelled ? '已取消，未执行启动动作'
    : needsConfirmation ? text(result.message) || '确认已过期，请重新预览并确认'
    : invalid ? '启动预设返回无效结果，未确认执行完成'
    : text(result.message) || (ok ? '启动预设已执行完成' : '启动预设未完成')];
  if (!ok && completed.size) lines.push('部分完成；已启动的程序会保留，不自动关闭、回滚或重试。');
  for (const step of steps) {
    const status = completed.has(step.id) ? '已完成' : failed?.id === step.id ? '失败' : '未执行';
    lines.push(`${status}：${text(step.label) || step.id}`);
  }
  if (!ok && !cancelled && !needsConfirmation && valid) {
    if (result.needsConfig === true) lines.push('需要配置：请补全主播配置后再手动执行预设。');
    const detail = text(result.detail, 8000), logPath = text(result.logPath, 2048);
    if (detail) lines.push(`详情：${detail}`);
    if (logPath) lines.push(`日志：${logPath}`);
  }
  return { text: lines.join('\n'), tone: cancelled ? '' : needsConfirmation ? 'warn' : ok ? 'ok' : 'bad' };
}

function showStartupActionFeedback(item, plan, result) {
  const feedback = startupActionFeedback(plan, result);
  setPluginFeedback(feedback.text, feedback.tone, item.id);
  appendLog(feedback.text, feedback.tone);
  if (feedback.tone === 'bad' && typeof result?.detail === 'string') appendHostDetail(result.detail);
}

async function authorizeGoPlugin(item) {
  const permissions = item.permissions || [];
  if (!window.confirm(`授权「${item.name || item.id}」？\n来源：${item.source || '本地上传'}\nSHA256：${item.sha256}\n能力：${permissions.join('、') || '无'}\n\n仅向此包开放上述能力；不同摘要或新增能力需重新检查。取消将保持停用。`)) return false;
  const result = await api.plugin_control({action:'authorize', id:item.id, sha256:item.sha256, grants:permissions});
  if (!result?.ok) setPluginFeedback(result?.message || '授权未完成', 'bad', item.id);
  return result?.ok === true;
}

async function configureGoPlugin(item) {
  const values = {...item.config};
  for (const [key, rule] of Object.entries(item.configSchema || {})) {
    const value = window.prompt(`${rule.label || key}${rule.description ? '\n' + rule.description : ''}\n类型：${rule.type}${rule.enum ? '，选项：' + rule.enum.join('、') : ''}`, String(values[key] ?? rule.default ?? ''));
    if (value === null) return {ok:true,cancelled:true,message:'已取消设置，未保存'};
    if (rule.type === 'boolean' && !['true','false'].includes(value)) return {ok:false,message:'布尔值必须为 true 或 false'};
    values[key] = rule.type === 'integer' ? Number(value) : rule.type === 'boolean' ? value === 'true' : value;
  }
  return api.plugin_control({action:'config',id:item.id,config:values});
}

async function importGoPluginPackage() {
  const check = await api.choose_plugin_package();
  if (check?.cancelled || !check?.ok) return check;
  const confirmed = window.confirm(`安装「${check.manifest.name}」v${check.ref.version}？\nSHA256：${check.ref.sha256}\n来源：本地上传（未签名）\n能力：${check.manifest.goRuntime?.capabilities?.join('、') || '数据包'}\n安装不会启用或运行。`);
  if (!confirmed) {
    const cancelled = await api.cancel_plugin_package(check.uploadToken);
    return cancelled?.ok === true ? {cancelled: true} : cancelled;
  }
  return api.import_plugin_package(check.uploadToken, check.ref);
}

function bindGoPluginMarket() {
  const option = document.createElement('option'); option.value = 'wasm'; option.textContent = 'WASM 沙箱'; $('pluginType').append(option);
  const button = document.createElement('button'); button.type = 'button'; button.className = 'btn btn-ghost'; button.textContent = '导入 ZIP';
  button.onclick = () => { if (!pluginBusy) void runPluginSourceOperation('导入插件', importGoPluginPackage); };
  $('btnChoosePluginSource').parentElement.append(button);
  $('pluginSource').placeholder = 'HTTPS catalog-go.json 地址';
}

async function runPluginAction(item, action) {
  if (!api || !item || pluginActionBlocked(item, action)) return;
  if (goDesktop && action === 'relay' && item.id === 'livego' && item.enabled) {
    if (pluginDetailId) closePluginDetail();
    switchTab('obs');
    $('btnRelayAction').focus({preventScroll: true});
    return;
  }
  if (action === 'install' || action === 'update') {
    if (!item.builtin) {
      const source = item.source || item.download || '未确认来源';
      const boundary = goDesktop ? 'WASM 只获得已授权能力；摘要不代表作者身份认证。安装不会启用。' : '插件会以本机权限运行。';
      if (!window.confirm(`「${item.name}」来自：${source}\n${boundary}\n确定安装？`)) return;
    }
  }
  if (goDesktop && action === 'enable' && item.needsAuthorization && !await authorizeGoPlugin(item)) return;
  if (action === 'uninstall' && !window.confirm(`卸载「${item.name}」？`)) return;
  if (action === 'rollback' && !window.confirm(`把「${item.name}」回滚到上一个备份版本？`)) return;

  const label = PLUGIN_ACTION_LABELS[action] || '操作';
  beginPluginOperation(`${item.name || item.id}：正在${label}…`, item.id);
  try {
    let result;
    if (action === 'install') result = await api.install_plugin(item.id);
    else if (action === 'update') result = await api.update_plugin(item.id);
    else if (action === 'rollback') result = await api.rollback_plugin(item.id);
    else if (action === 'deps') result = await api.setup_plugin_environment(item.id);
    else if (action === 'uninstall') result = await api.uninstall_plugin(item.id);
    else if (action === 'reload') result = await api.reload_plugin(item.id);
    else if (action === 'config') result = await configureGoPlugin(item);
    else if (action === 'game-source') {
      const endpoint = window.prompt('本机 HTTP JSON 完整地址，或 demo；不会自动启动游戏和服务', 'demo');
      if (endpoint === null) return;
      result = await api.plugin_control({action:'game-source',id:item.id,endpoint});
    }
    else if (action === 'apply') {
      themeLoadSeq += 1;
      result = await api.set_launcher_theme(item.id);
      if (result?.ok && applyLauncherTheme(result)) launcherThemeId = result.pluginId || '';
    } else if (action === 'startup') {
      const plan = await api.prepare_startup_plugin(item.id);
      if (plan?.ok !== true) result = plan;
      else if (goDesktop) {
        const steps = (plan.steps || []).map(step => step.label).join('、');
        setPluginFeedback([steps, plan.message].filter(Boolean).join('。'), '', item.id);
        return;
      } else {
        if (!Array.isArray(plan.steps) || typeof plan.revision !== 'string' || !plan.revision
            || plan.steps.some(step => !step || !['host', 'obs', 'preview'].includes(step.id) || typeof step.label !== 'string')
            || new Set(plan.steps.map(step => step.id)).size !== plan.steps.length) {
          showStartupActionFeedback(item, null, null);
          return;
        }
        if (!window.confirm(`执行「${item.name || item.id}」？\n\n${plan.steps.map((step, index) => `${index + 1}. ${step.label}`).join('\n')}\n\n失败时停止后续步骤，已经启动的程序会保留。`)) {
          try {
            await api.run_startup_plugin(item.id, plan.revision, false);
          } finally {
            showStartupActionFeedback(item, plan, {ok: false, cancelled: true});
          }
          return;
        }
        result = await api.run_startup_plugin(item.id, plan.revision, true);
        showStartupActionFeedback(item, plan, result);
        return;
      }
    } else result = await api.set_plugin_enabled(item.id, action === 'enable');
    const ok = result?.ok === true;
    const text = result?.message || `${item.name || item.id}：${label}${ok ? '完成' : '失败'}`;
    setPluginFeedback(text, ok ? 'ok' : 'bad', item.id);
    appendLog(text, ok ? 'ok' : 'bad');
    if (ok && !['theme', 'startup', 'relay'].includes(item.installedType || item.type)
        && (result.restartRequired === true || (result.restartRequired === undefined && state.hostAlive && action !== 'deps'))) {
      pluginRestartRequired = true;
    }
  } catch (err) {
    setPluginFeedback(`插件${label}失败：${err}`, 'bad', item.id);
    appendLog(`插件操作失败：${err}`, 'bad');
  } finally {
    try {
      await loadPlugins();
      await loadLauncherTheme();
      if (!['theme', 'startup', 'relay'].includes(item.installedType || item.type)) await syncGameAdapters();
    } finally {
      endPluginOperation();
    }
  }
}

async function runPluginSourceOperation(label, operation) {
  if (!api || pluginBusy || toolBusy) return;
  const previous = { ...pluginFeedback, text: $('pluginHint').textContent };
  beginPluginOperation(`正在${label}…`);
  try {
    const result = await operation();
    if (result?.cancelled) {
      setPluginFeedback(previous.text, previous.tone, previous.id);
      return;
    }
    const ok = result?.ok === true;
    const text = result?.message || `${label}${ok ? '完成' : '失败'}`;
    setPluginFeedback(text, ok ? 'ok' : 'bad');
    appendLog(text, ok ? 'ok' : 'bad');
    if (ok) await loadPlugins();
  } catch (err) {
    setPluginFeedback(`${label}失败：${err}`, 'bad');
    appendLog(`${label}失败：${err}`, 'bad');
  } finally {
    endPluginOperation();
  }
}

async function loadPluginSource() {
  const url = ($('pluginSource').value || '').trim();
  if (!url) { setPluginFeedback('先填插件源地址', 'bad'); return; }
  await runPluginSourceOperation('加载远程插件源', () => api.refresh_plugin_catalog(url));
}

async function clearPluginSource() {
  await runPluginSourceOperation('恢复内置插件源', () => api.clear_plugin_source());
}

async function choosePluginSource() {
  await runPluginSourceOperation('选择本地市场', () => api.choose_plugin_source());
}

async function refreshLocalPluginSource() {
  if (!pluginLocal) { setPluginFeedback('先选择本地市场目录', 'bad'); return; }
  await runPluginSourceOperation('重新读取本地源', () => api.refresh_local_plugin_source());
}

async function openPluginDir() {
  if (!api) return;
  const result = await api.open_plugin_dir().catch(() => null);
  if (result && !result.ok) appendLog(result.message || '打不开插件目录', 'bad');
}

/* ---------- 启动 ---------- */

// 欢迎动画默认播放。切页、滚出概览或隐藏窗口只临时暂停，不重置手动选择。
function bindPreviewMotion() {
  const banner = $('previewBanner');
  const toggle = $('btnPreviewMotion');
  const portrait = $('previewPortrait');
  if (!goDesktop || !banner || !toggle || !portrait || !window.IntersectionObserver) return;
  let visible = false;
  let paused = false;
  let canBlink = false;
  function sync() {
    const running = visible && !document.hidden && !paused;
    banner.dataset.motion = running ? 'running' : 'paused';
    if (canBlink) banner.dataset.blink = running ? 'true' : 'paused';
    else delete banner.dataset.blink;
    toggle.title = paused ? '恢复欢迎动画' : '暂停欢迎动画';
    toggle.setAttribute('aria-label', toggle.title);
  }
  // 源码净化包使用方形替代图，只有原尺寸立绘可使用这套眼皮坐标。
  function checkPortrait(event) {
    canBlink = event?.type !== 'error' && portrait.naturalWidth === 734 && portrait.naturalHeight === 748;
    sync();
  }
  portrait.addEventListener('load', checkPortrait);
  portrait.addEventListener('error', checkPortrait);
  if (portrait.complete) checkPortrait();
  toggle.addEventListener('click', () => { paused = !paused; sync(); });
  document.addEventListener('visibilitychange', sync);
  new window.IntersectionObserver(entries => {
    visible = entries[entries.length - 1].isIntersecting;
    sync();
  }).observe(banner);
  sync();
  toggle.hidden = false;
}

// 使用原表单本身，折叠、切页和重新检查都不重建输入框。
function bindDesktopPrep() {
  $('desktopPrep').hidden = false;
  bindPreviewMotion();
  $('previewActions').prepend($('btnPrimary'));
  $('btnPrimary').disabled = true;
  $('btnVoiceCheck').addEventListener('click', previewSavedVoice);
  $('btnGuideSaveKey').className = 'btn btn-primary';
  for (const id of ['envGuideBadge', 'btnGuideSkip', 'envNext', 'setupStepper', 'healthFoot']) $(id).hidden = true;
  for (const node of document.querySelectorAll('#envSectionGuide > .health-strip, .env-guide-foot, .guide-panels')) node.hidden = true;
  for (const [id, label] of Object.entries({guideLlmBaseUrl: '接口地址', guideDeepseekKey: 'API Key', guideLlmModel: '模型名称', guideDouyinRoom: '抖音房间号'})) {
    const input = $(id);
    const caption = document.createElement('label');
    caption.htmlFor = id;
    caption.textContent = label;
    (input.closest('.guide-input-row') || input).before(caption);
  }
  const options = document.querySelectorAll('.prep-option');
  for (const toggle of options) {
    const key = toggle.dataset.option;
    const panel = document.querySelector(`.guide-panel[data-guide-panel="${key}"]`);
    panel.id = toggle.getAttribute('aria-controls');
    const status = panel.querySelector('[data-guide-status]');
    status.textContent = '';
    status.setAttribute('role', 'status');
    panel.addEventListener('input', () => { status.textContent = ''; });
    panel.hidden = true;
    toggle.after(panel);
    toggle.addEventListener('click', () => {
      const open = panel.hidden;
      for (const button of options) {
        const expanded = open && button === toggle;
        button.setAttribute('aria-expanded', String(expanded));
        $(button.getAttribute('aria-controls')).hidden = !expanded;
      }
      if (!open) return;
      if (key === 'key' || key === 'room') loadEnvForm();
      // 把按钮与表单一起滚入视口，小窗口保留顶部的收起入口。
      const area = $('envBody');
      const excess = panel.getBoundingClientRect().bottom - area.getBoundingClientRect().bottom + 12;
      const offset = toggle.getBoundingClientRect().top - area.getBoundingClientRect().top;
      area.scrollTop += Math.min(offset, Math.max(0, excess));
    });
    panel.addEventListener('keydown', event => {
      if (event.key !== 'Escape' || event.isComposing) return;
      toggle.click();
      toggle.focus();
    });
  }
}

function bindDesktopPluginSources() {
  const local = document.querySelector('.plugin-local-source');
  const advanced = document.querySelector('.plugin-advanced');
  if (local) local.hidden = false;
  if (advanced) advanced.hidden = true;
}

function bindDesktop() {
  const text = (selector, value) => {
    const el = document.querySelector(selector);
    if (el) el.textContent = value;
  };
  bindDesktopPrep();
  bindDesktopRelay();
  bindGoPluginMarket();
  text('.titlebar-root', '大肥鱼直播助手');
  text('.env-head h1', '运行环境');
  text('#envTabGuide > span', '概览');
  text('#guideKeyTitle + p', '填写 OpenAI 兼容接口。更换地址时，请重新填写密钥。');
  text('#guideRoomTitle + p', '填写抖音直播间地址末尾的数字。B 站房间号可在「设置」中填写。');
  text('#guideObsTitle + p', '选择预设或调整布局，将导出的 JSON 文件手动导入 OBS。');
  text('#btnGuideObsAction', '前往 OBS 预设');
  text('#btnGuideObsSecondary', '选择 OBS 目录');
  text('#panel-console .page-head p', '离线彩排不会向直播平台推流。');
  text('#workTest .test-tip', '按 Enter 发送测试弹幕。形象就位后，才能听到语音回复。');
  text('#btnStopHost', '停止主播');
  text('#btnRestartHost', '重启主播');
  text('#btnBack', '前往运行环境');
  $('btnTestChat').className = 'btn btn-primary';
  document.querySelector('.service-icon').removeAttribute('hidden');
  document.querySelector('.service-name').hidden = false;
  // 把不常用的进程操作放到页头，避免和开始彩排挤在一起。
  const tools = document.createElement('div');
  tools.className = 'host-tools';
  tools.append($('btnRestartHost'), $('btnStopHost'));
  document.querySelector('#panel-console .page-head').append(tools);
  document.querySelector('.live-card').append($('liveHint'));
  $('liveHint').setAttribute('role', 'status');
  text('#tabCreation', '形象素材');
  text('#panel-games .page-head p', '先看当前联动，再决定下一步。刷新不会开始彩排或调用模型。');
  text('#panel-plugins .page-head p', '管理内置与本地插件。WASM 需授权后启用；导入不会运行 ZIP 中的 Python 代码。');
  text('#panel-obs .page-head p', '调整画面布局，导出场景集合后在 OBS 中手动导入。');
  text('#btnObsApply', '保存并导出场景');
  text('#btnObsPreview', '打开形象预览');
  text('#obsHint', '请在 OBS 中手动导入导出的 JSON 文件。');
  text('#obsPresetHint', '选择预设后可继续微调布局。');
  text('#panel-obs > .test-tip:last-child', '端口或布局变化后需重新导出场景并导入 OBS。打开形象预览前请先启动主播。');
  text('#settingsEditor .set-head p', '保存的人格设定将在下一次在线模型回复时使用。离线预览使用固定台词。');
  $('navGames').hidden = false;
  bindDesktopPluginSources();
  $('pluginUpdatesOnly').closest('label').hidden = true;
  for (const id of ['netPipSource', 'netPipUrl']) $(id).closest('label').hidden = true;
  text('#btnHideMedia', '收起素材');
  const media = $('mediaPrompt').closest('.console-block');
  media.querySelector('h2').textContent = '画面素材';
  media.querySelector('.test-tip').textContent = '点击下方本地素材展示，25 秒后自动收起。';
  $('mediaCount').parentElement.firstChild.textContent = '本地素材';
  for (const id of ['btnInstallDeps', 'btnGuideTestKey', 'btnEditEnv', 'btnLoginBili', 'guideDeepseekLink', 'btnGameEnv', 'btnObsOpen', 'btnTestNetwork', 'btnGenImage', 'btnGenVideo', 'mediaPrompt']) {
    $(id).hidden = true;
  }
  for (const step of ['env', 'room']) document.querySelector(`[data-guide-panel="${step}"] details`).hidden = true;
  const preview = document.createElement('button');
  preview.type = 'button';
  preview.className = 'btn btn-ghost';
  preview.textContent = '打开形象预览';
  preview.addEventListener('click', () => withBusy(preview, async () => {
    const result = await api.open_preview();
    appendLog(result.message, result.ok ? 'ok' : 'bad');
    if (!result.ok) {
      $('liveHint').hidden = false;
      $('liveHint').textContent = result.message;
    }
  }));
  $('btnLive').after(preview);
}

function bind() {
  if (goDesktop) bindDesktop();
  document.addEventListener('focusin', (event) => {
    const modal = modalStack[modalStack.length - 1];
    if (modal && !modal.contains(event.target)) {
      const first = modalFocusables(modal)[0];
      if (first) first.focus();
    }
  });
  for (const event of ['input', 'change']) {
    $('settingsBody').addEventListener(event, () => { settingsEditVersion += 1; });
    $('personaText').addEventListener(event, () => { personaEditVersion += 1; });
  }
  document.querySelectorAll('.nav-item').forEach((btn) => {
    btn.addEventListener('click', () => switchTab(btn.dataset.tab));
  });
  bindEnvNav();
  $('btnPrimary').addEventListener('click', onPrimary);
  $('btnRefresh').addEventListener('click', () => refresh(true));
  $('btnNextStep').addEventListener('click', async () => {
    const jump = $('btnNextStep');
    const target = jump.dataset.guideTarget;
    // 第 1 步已经在当前页：按钮直接开跑配置，而不是「前往这一步」
    if (jump.dataset.guideAction === 'setup') {
      activateGuideStep('env');
      await setupAll();
      return;
    }
    if (target) activateGuideStep(target);
  });
  $('btnBack').addEventListener('click', () => switchTab('env'));
  $('btnLive').addEventListener('click', toggleLive);
  $('btnSaveNetwork').addEventListener('click', saveNetwork);
  $('btnTestNetwork').addEventListener('click', testNetwork);
  $('btnObsApply').addEventListener('click', () => saveObs(true));
  $('btnObsSave').addEventListener('click', () => saveObs(false));
  $('btnObsOpen').addEventListener('click', openObsFromPage);
  $('btnObsPreview').addEventListener('click', previewObs);
  $('btnObsRestart').addEventListener('click', restartHostAction);
  $('btnObsRefresh').addEventListener('click', () => {
    if (!obsBusy && !toolBusy) return loadObs(true);
  });
  $('btnGameEnv').addEventListener('click', setupGameEnvironment);
  $('btnGameMarket').addEventListener('click', openGameMarket);
  $('btnGamePluginDetail').addEventListener('click', openActiveGamePluginDetail);
  $('btnLoadPluginSource').addEventListener('click', (e) => withBusy(e.currentTarget, loadPluginSource));
  $('btnClearPluginSource').addEventListener('click', (e) => withBusy(e.currentTarget, clearPluginSource));
  $('btnPluginRefresh').addEventListener('click', () => { if (!toolBusy && !pluginBusy) loadPlugins(); });
  $('btnChoosePluginSource').addEventListener('click', choosePluginSource);
  $('btnRefreshLocalPluginSource').addEventListener('click', refreshLocalPluginSource);
  $('btnPluginRestartNow').addEventListener('click', restartHostAction);
  $('pluginUpdatesOnly').addEventListener('change', renderPlugins);
  $('btnPluginOpenDir').addEventListener('click', openPluginDir);
  $('btnPluginRestart').addEventListener('click', restartHostAction);
  $('pluginSearch').addEventListener('input', renderPlugins);
  $('pluginType').addEventListener('change', renderPlugins);
  $('pluginInstalledOnly').addEventListener('change', renderPlugins);
  $('pdClose').addEventListener('click', closePluginDetail);
  $('pluginDetail').addEventListener('click', (event) => {
    if (event.target === $('pluginDetail')) closePluginDetail();
  });
  $('envEditorClose').addEventListener('click', closeEnvEditor);
  $('envEditorCancel').addEventListener('click', closeEnvEditor);
  $('envEditorSave').addEventListener('click', saveEnvEditor);
  $('envEditor').addEventListener('click', (event) => {
    if (event.target === $('envEditor')) closeEnvEditor();
  });
  document.addEventListener('keydown', (event) => {
    const modal = modalStack[modalStack.length - 1];
    if (modal && event.key === 'Tab') {
      const nodes = modalFocusables(modal);
      const first = nodes[0];
      const last = nodes[nodes.length - 1];
      if (first && ((event.shiftKey ? document.activeElement === first : document.activeElement === last)
          || !modal.contains(document.activeElement))) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      }
    }
    if (modal && event.key === 'Escape') {
      event.preventDefault();
      if (modal.id === 'pluginDetail') closePluginDetail();
      else closeEnvEditor();
    }
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's'
        && !$('envEditor').hidden) {
      event.preventDefault();
      saveEnvEditor();
    }
  });
  document.querySelectorAll('input[name="obsPreset"]').forEach((radio) => {
    radio.addEventListener('change', () => {
      if (!obsApplying && radio.checked) selectObsPreset(radio.value);
    });
  });
  document.querySelectorAll('#obsCustom input, #obsCustom select').forEach((input) => {
    const event = input.tagName === 'SELECT' ? 'change' : 'input';
    input.addEventListener(event, () => {
      if (obsBusy || obsApplying) return;
      if (input.id === 'obsCanvas') {
        const next = obsCanvasDims();
        scaleObsRects(next);
      }
      markObsCustom();
      renderObsPreview();
    });
  });
  bindObsPreview();
  $('btnReloadNetwork').addEventListener('click', loadNetwork);
  $('netMode').addEventListener('change', setNetworkModeState);
  if ($('netPipSource')) $('netPipSource').addEventListener('change', setNetworkModeState);
  $('btnGuideSetup').addEventListener('click', goDesktop ? () => refresh(true) : setupAll);
  $('btnChooseVenv').addEventListener('click', chooseVenvFolder);
  $('btnResetVenv').addEventListener('click', resetVenvFolder);
  $('btnGuideTestKey').addEventListener('click', testGuideLlm);
  $('btnGuideSaveKey').addEventListener('click', saveGuideLlm);
  $('btnGuideSaveRoom').addEventListener('click', () =>
    saveGuideValue('douyinRoom', 'guideDouyinRoom', 'btnGuideSaveRoom', 'obs'));
  $('guideToggleKey').addEventListener('click', toggleGuideKey);
  $('guideDeepseekLink').addEventListener('click', async () => {
    const result = await api.open_url('https://platform.openai.com/api-keys').catch(() => null);
    if (result && !result.ok) appendLog(result.message || '打不开 OpenAI 平台（可用任意兼容服务商）', 'bad');
  });
  $('btnInstallDeps').addEventListener('click', installDependencies);
  $('btnGuideObsAction').addEventListener('click', goDesktop ? () => switchTab('obs') : guideObsAction);
  $('btnGuideObsSecondary').addEventListener('click', guideObsSecondary);
  document.querySelectorAll('.stepper-item[data-guide-step]').forEach((item) => {
    item.addEventListener('click', () => activateGuideStep(item.dataset.guideStep));
  });
  const GUIDE_ORDER = ['env', 'key', 'room', 'obs', 'host'];
  $('btnGuideBack').addEventListener('click', () => {
    const cur = GUIDE_ORDER.includes(guideActive) ? guideActive : 'env';
    const i = GUIDE_ORDER.indexOf(cur);
    if (i > 0) activateGuideStep(GUIDE_ORDER[i - 1]);
  });
  $('btnGuideSkip').addEventListener('click', () => {
    guideAuto = false;
    activateGuideStep('host');
    appendLog('已跳过引导；点步骤条可随时回看。', '');
  });
  ['guideLlmBaseUrl', 'guideDeepseekKey', 'guideLlmModel', 'guideDouyinRoom'].forEach((id) => {
    const el = $(id);
    if (el) el.addEventListener('input', () => setFieldError(id, {
      guideLlmBaseUrl: 'errLlmBaseUrl', guideDeepseekKey: 'errDeepseekKey',
      guideLlmModel: 'errLlmModel', guideDouyinRoom: 'errDouyinRoom',
    }[id], ''));
  });
  $('guideDeepseekKey').addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.isComposing) {
      saveGuideLlm();
    }
  });
  $('guideDouyinRoom').addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.isComposing) {
      saveGuideValue('douyinRoom', 'guideDouyinRoom', 'btnGuideSaveRoom', 'obs');
    }
  });
  $('btnLoginBili').addEventListener('click', loginBilibili);
  $('btnEditEnv').addEventListener('click', () => openEnvEditor());
  $('btnRestartHost').addEventListener('click', restartHostAction);
  $('btnStopHost').addEventListener('click', stopHostAction);
  $('btnReloadAvatars').addEventListener('click', (e) => withBusy(e.currentTarget, () => {
    avatarLoaded = false;
    avatarRetryAt = 0;
    return loadAvatarPacks();
  }));
  $('btnTestChat').addEventListener('click', () => sendTestChat('danmaku'));
  $('btnTestEnter').addEventListener('click', () => sendTestChat('enter'));
  $('btnTestGift').addEventListener('click', () => sendTestChat('gift'));
  $('btnTestLike').addEventListener('click', () => sendTestChat('like'));
  $('testText').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.isComposing) sendTestChat('danmaku');
  });
  bindGames();
  bindAvatarPicker();
  bindMediaGen();
  bindMusic();
  bindConsoleTabs();
  loadAvatarPacks();
  loadEnvForm();
  // 回车直接发，少点一次
  $('btnSaveSettings').addEventListener('click', saveSettings);
  // 人格卡单独存：改完一大段角色卡，不该翻到页底去找「保存设置」
  $('btnSavePersona').addEventListener('click', (e) => withBusy(e.currentTarget, savePersona));
  $('btnReloadSettings').addEventListener('click', (e) => withBusy(e.currentTarget, () => loadSettings(true)));

  // 启动就预取配置：等用户点开设置页时缓存已经就绪，连第一次都不会闪。
  // 放在 setTimeout 里避免和首屏渲染抢时间。
  setTimeout(() => { loadSettings().catch(() => {}); }, 400);
  bindPaths();
  loadPaths();
  loadNetwork();
  loadPlugins();
  loadLauncherTheme();
  $('launcherTheme').addEventListener('change', () => { themeSelectionDirty = true; });
  $('btnPreviewTheme').addEventListener('click', () => changeLauncherTheme($('launcherTheme').value, true));
  $('btnApplyTheme').addEventListener('click', () => changeLauncherTheme($('launcherTheme').value));
  $('btnResetTheme').addEventListener('click', () => changeLauncherTheme(''));
  $('btnFindThemes').addEventListener('click', () => { $('pluginType').value = 'theme'; switchTab('plugins'); });
  initTitlebar();
  syncGuideNav();
  refresh();
}

/* ---------- 一体化标题栏 ---------- */

function setWindowState(state) {
  const bar = $('titlebar');
  if (!bar) return;
  const maximized = state === 'maximized';
  bar.classList.toggle('is-maximized', maximized);
  document.body.classList.toggle('is-maximized', maximized);   // 最大化后边缘不能再缩放
  const max = $('btnWinMax');
  if (max) {
    max.title = maximized ? '向下还原' : '最大化';
    max.setAttribute('aria-label', max.title);
  }
}

function syncTitlebarPage(name) {
  const page = $('titlebarPage');
  const label = document.querySelector(`.nav-item[data-tab="${name}"] span`);
  if (page && label) page.textContent = label.textContent.trim();
}

function initTitlebar() {
  const bar = $('titlebar');
  if (!bar || !api) return;
  // 标题栏高度和右侧按钮区宽度交给 Python，用来判定哪块算标题栏（拖动、双击最大化）
  const report = () => {
    const controls = $('titlebarControls');
    const height = bar.getBoundingClientRect().height || 40;
    const inset = controls ? controls.getBoundingClientRect().width : 0;
    if (goDesktop) return; // Win32 uses the original drag and resize events directly.
    const call = api.window_set_metrics?.(window.devicePixelRatio || 1, height, inset, window.innerWidth || 0);
    if (call && typeof call.catch === 'function') call.catch(() => {});
  };
  $('btnWinMin')?.addEventListener('click', () => api.window_command?.('minimize'));
  $('btnWinMax')?.addEventListener('click', () => api.window_command?.('toggle-maximize'));
  $('btnWinClose')?.addEventListener('click', () => api.window_command?.('close'));
  // 页面盖满整个窗口，系统收不到标题栏和边框上的鼠标消息：转过去之后，
  // 拖动、贴边吸附、双击最大化、边缘缩放全是系统行为。
  // 标题栏按下先记着，鼠标移出 4px 才让系统开始拖动；原地点击不拖，双击照常触发。
  const fire = (name, arg) => {
    const call = arg === undefined ? api[name]?.() : api[name]?.(arg);
    if (call && typeof call.catch === 'function') call.catch(() => {});
  };
  const controls = $('titlebarControls');
  const onControls = (event) => Boolean(controls && controls.contains(event.target));
  let press = null;
  bar.addEventListener('mousedown', (event) => {
    if (event.button !== 0 || onControls(event)) return;
    event.preventDefault();   // 不选文字、不拖图片
    press = { x: event.screenX, y: event.screenY };
  });
  window.addEventListener('mousemove', (event) => {
    if (!press) return;
    if (event.buttons !== 1 || Math.abs(event.screenX - press.x) + Math.abs(event.screenY - press.y) < 4) return;
    press = null;
    fire('window_drag');
  });
  window.addEventListener('mouseup', () => { press = null; });
  bar.addEventListener('dblclick', (event) => {
    if (onControls(event)) return;
    fire('window_dblclick');
  });
  document.querySelectorAll('.resize-layer i').forEach((strip) => {
    strip.addEventListener('mousedown', (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      event.stopPropagation();
      fire('window_resize', strip.dataset.edge);
    });
  });
  window.addEventListener('resize', report);
  report();
  if (typeof api.window_state === 'function') {
    api.window_state()
      .then((state) => { if (state && state.ok) setWindowState(state.maximized ? 'maximized' : 'normal'); })
      .catch(() => {});
  }
}

window.addEventListener('pywebviewready', () => {
  api = window.pywebview.api;
  appendLog('启动器已就绪');
  bind();
  if (goDesktop) api.launcher_ready();
});

/* 下面三个由 Python 用 evaluate_js 调用 */
window.setProgress = setProgress;
window.setSetupStep = setSetupStep;
window.appendLog = appendLog;
window.appendLogs = appendLogs;
window.applyCheck = renderCheck;
window.setWindowState = setWindowState;
window.switchTab = switchTab;   // 便于用 URL hash 直接定位到某个页签

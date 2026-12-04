"""Read-only STS2 integration: hard allowlist, SSE + coalesced snapshots."""
import asyncio
import json
import logging
import re
import time
import aiohttp
from host.scheduler import Gate

log = logging.getLogger('host.game')
ALLOWED_PATHS = {'/health', '/state', '/decisions', '/events/stream', '/data/monsters'}


def normalize_keys(value):
    if isinstance(value, list):
        return [normalize_keys(v) for v in value]
    if isinstance(value, dict):
        return {re.sub(r'(?<!^)(?=[A-Z])', '_', k).lower() if '_' not in k and not k.islower() else k.lower(): normalize_keys(v) for k, v in value.items()}
    return value


async def sse_frames(content, on_activity=None):
    """Multi-line data, CRLF, comments; bounded frame. Bytes from aiohttp stream."""
    event, data, size = '', [], 0
    async for raw in content:
        if on_activity is not None:
            await on_activity()
        line = raw.decode('utf-8-sig', errors='replace').rstrip('\r\n')
        if not line:
            if data:
                try:
                    payload = json.loads('\n'.join(data))
                    if isinstance(payload, dict):
                        yield event or payload.get('type', ''), payload
                except json.JSONDecodeError:
                    pass
            event, data, size = '', [], 0
        elif line.startswith('event:'):
            event = line[6:].strip()
        elif line.startswith('data:'):
            size += len(line)
            if size > 262144:
                raise ValueError('SSE frame too large')
            data.append(line[5:].lstrip(' '))


def state_payload(value):
    """Normalize optional containers; unknown fields stay available to existing topics."""
    if not isinstance(value, dict) or not isinstance(value.get('screen'), str) or not value['screen']:
        raise ValueError('Invalid state payload')
    state = dict(value)
    for key in ('run', 'combat', 'map', 'reward', 'game_over', 'event', 'agent_view'):
        state[key] = dict(state[key]) if isinstance(state.get(key), dict) else {}
    for parent in (state, state['agent_view']):
        for key in ('run', 'combat'):
            parent[key] = dict(parent[key]) if isinstance(parent.get(key), dict) else {}
    blocks = [state['run'], state['combat'], state['map'], state['reward'],
              state['agent_view']['run'], state['agent_view']['combat']]
    for block in blocks:
        for key in ('players', 'enemies', 'hand', 'relics', 'potions', 'powers', 'nodes', 'card_options', 'deck'):
            if key in block:
                block[key] = [dict(x) for x in block[key] if isinstance(x, dict)] if isinstance(block[key], list) else []
        for key in ('player', 'current_node', 'piles'):
            if key in block:
                block[key] = dict(block[key]) if isinstance(block[key], dict) else {}
    for player in [state['combat'].get('player', {}), *state['combat'].get('enemies', [])]:
        for key in ('powers', 'intents'):
            if key in player:
                player[key] = [x for x in player[key] if isinstance(x, dict)] if isinstance(player[key], list) else []
    return state


def project_state(state, health=None):
    state = state_payload(normalize_keys(state))
    run, combat = state.get('run') or {}, state.get('combat') or {}
    players = run.get('players') or combat.get('players') or []
    local = next((p for p in players if p.get('is_local')), {})
    player = combat.get('player') or local or run
    hp = player.get('current_hp', run.get('current_hp'))
    mhp = player.get('max_hp', run.get('max_hp'))
    h = health or {}
    return {
        'run_id': state.get('run_id'), 'screen': state.get('screen', 'UNKNOWN'),
        'floor': run.get('floor'), 'character': local.get('character_name') or run.get('character_name') or local.get('character_id') or run.get('character_id'),
        'hp': hp, 'max_hp': mhp, 'turn': state.get('turn'),
        'teammate_online': bool(h.get('companion_process_alive')) or any(not p.get('is_local') and p.get('is_connected') for p in players),
        'play_running': bool(h.get('play_running')),
    }


SCREEN_NAMES = {
    'COMBAT': '战斗', 'MAP': '地图选路', 'REWARD': '战后奖励', 'SHOP': '商店', 'FAKE_MERCHANT': '商店', 'EVENT': '事件',
    'REST': '篝火', 'REST_SITE': '篝火', 'TREASURE': '宝箱', 'CHEST': '宝箱', 'CARD_SELECTION': '选牌',
    'GAME_OVER': '本局结束', 'MAIN_MENU': '主菜单', 'CHARACTER_SELECT': '选角色',
    'FARMING': '农场',
}
INTENTS = {'Attack': '攻击', 'Defend': '防御', 'Buff': '强化自己', 'Debuff': '给你上减益', 'StatusCard': '塞状态牌',
           'Heal': '回血', 'Escape': '逃跑', 'Sleep': '睡觉', 'Stun': '眩晕', 'Unknown': '意图不明'}


def _markup(text):
    # 游戏文本里的 [gold]…[/gold] 之类颜色标记对说话没用。
    return re.sub(r'\[/?[a-z_]+\]', '', str(text or '')).strip()


def _intent(i):
    kind = INTENTS.get(str(i.get('intent_type')), str(i.get('intent_type') or '?'))
    if i.get('damage') is not None:
        hits = i.get('hits') or 1
        return f'{kind}{i["damage"]}' + (f'×{hits}' if hits > 1 else '')
    if i.get('status_card_count'):
        return f'{kind}{i["status_card_count"]}张'
    return kind


# 保底解说没有新事件可说时，轮流挑一个角度看局面卡。
FILLER = {
    'COMBAT': ['手里这几张牌', '敌人这回合要干什么', '自己的血量和格挡', '这一仗打算怎么打', '卡组里哪张牌最想抽到'],
    'MAP': ['接下来想走哪条路', '现在这套卡组成型了没有', '这一幕还剩什么难关'],
}
FILLER_DEFAULT = ['现在这套卡组', '身上的遗物或药水', '这局到目前为止的感觉', '接下来最缺什么']
# 值得开口的动作；Mod 的先说后打和事后解说共用。
NARRATED = ('play_card', 'use_potion', 'choose_map_node', 'choose_reward_card', 'skip_reward_cards', 'select_deck_card',
            'buy_card', 'buy_relic', 'remove_card_at_shop', 'choose_event_option', 'choose_treasure_relic',
            # 战斗交给外部求解器时，Mod 没有具体出牌可讲，改为每回合一句局面解说。
            'combat_situation')
MOVES = {'use_potion': '用一瓶药水', 'choose_map_node': '选下一个房间', 'choose_reward_card': '从奖励里拿一张牌',
         'skip_reward_cards': '跳过这次的卡牌奖励', 'select_deck_card': '从卡组里挑一张牌', 'buy_card': '买一张牌',
         'buy_relic': '买一个遗物', 'remove_card_at_shop': '在商店删一张牌', 'choose_event_option': '选事件选项',
         'choose_treasure_relic': '拿宝箱里的遗物'}
# 关键操作。游戏 AI 的思路多半是英文。斩杀是一场战斗最该说的一句，不受战斗台词间隔限制；
# “打不死”“can't kill”这种否定说法不算。
# 只认明确的说法：单独一个 kill（“要尽快 kill 它”）或“打死”（“别被打死”）都太含糊。
LETHAL = re.compile(r'斩杀|收掉|\b(lethal|kills (it|him|her|them)|finish(es)? (it|him|her|them) off)\b', re.I)
NOT_LETHAL = re.compile(r"(打不死|杀不掉|\b(can'?t|cannot|won'?t|not|no|isn'?t)\s+(\w+\s+){0,2}(lethal|kill))", re.I)
KEY_MOVE = re.compile(r'致命|关键|保命|\b(surviv\w*|dying|would die)\b', re.I)
GATE_START, GATE_TOTAL = 5, 10  # 秒：多久内得开始想这句（前面有话在说就等着），整步最多让游戏等多久；Mod 那边上限 20 秒
GATE_FRESH = 600  # 这么久内 Mod 来问过，就认为先说后打在工作，不再做事后解说

NO_RUN = ('', 'UNKNOWN', 'MAIN_MENU', 'CHARACTER_SELECT', 'GAME_OVER')


class GameTopics:
    def __init__(self, scheduler, safety, config, clock=time.monotonic):
        self.scheduler, self.safety, self.c, self.clock = scheduler, safety, config, clock
        self.previous = {}
        self.last_decision = float('-inf')
        self.decision_ids = set()
        self.event_ids = set()
        self.process_id = None
        self.received_at = None
        self.stale_seconds = None
        self.last_map = {}
        self.current_state = {}
        self.monsters = {}
        self.filler_turn = 0
        self.last_gate = float('-inf')
        self.last_combat_line = float('-inf')
        self.planned_turn = None
        self.guidance = None                    # 观众建议板（app 接上）；思路里点了名就说一句听没听
        self.answered = set()
        self.viewer = None
        self.hook = lambda kind, **data: None   # lifecycle 接上后：心情 + 当场记事
        self.overlap_active = {}
        self.overlap_pending = None
        self.overlap_lock = asyncio.Lock()

    @staticmethod
    def _overlap_reply(status, action_id):
        return {'status': status, 'action_id': action_id}

    def _overlap_identity(self, payload):
        action_id, run_id = payload.get('action_id'), payload.get('run_id')
        if not isinstance(action_id, str) or not action_id or not isinstance(run_id, str) or not run_id:
            return None, None
        return action_id, run_id

    @staticmethod
    def _overlap_expired(payload):
        try:
            return float(payload.get('expires_at_utc_ms')) <= time.time() * 1000
        except (TypeError, ValueError):
            return True

    def _cancel_overlap(self, action_id, run_id, status='cancelled'):
        for topic in list(self.scheduler.queue):
            gate = topic.gate
            if gate and gate.overlap and gate.action_id == action_id and gate.run_id == run_id:
                self.scheduler.cancel(gate)
                gate.status = status
                return gate
        gate = self.overlap_active.get((run_id, action_id))
        if gate:
            gate.cancel(status)
            return gate
        return None

    def _drop_pending_overlap(self):
        """新一步来了：还没被取走的上一句让位（已经开播的那句不打断）。"""
        gate, self.overlap_pending = self.overlap_pending, None
        if gate is None or gate.started.is_set() or gate.done.is_set():
            return
        self.scheduler.cancel(gate)
        gate.cancel('cancelled')

    def _release_overlap(self, gate):
        if self.overlap_pending is gate:
            self.overlap_pending = None
        key = (gate.run_id, gate.action_id)
        if self.overlap_active.get(key) is gate:
            self.overlap_active.pop(key, None)

    def _overlap_cancel(self, payload):
        action_id, run_id = self._overlap_identity(payload)
        if action_id is None:
            return self._overlap_reply('skipped', payload.get('action_id'))
        gate = self._cancel_overlap(action_id, run_id)
        return self._overlap_reply('cancelled' if gate else 'skipped', action_id)

    def _overlap_text(self, worth, what, reason):
        if worth == 'situation':
            return (f'局面是这样：{reason}用第一人称说一句这回合的打算，像主播开打前顺口说一句：'
                    f'先防还是先打、为什么。不点具体牌名，不预言下回合，也不断言敌人这回合一定死。'
                    f'一句就够，说完就继续打。')
        if worth == 'viewer':
            return (f'你正要{what}，你的思路是：{reason}。这一步和观众{self.viewer}的建议有关：用第一人称说一句，'
                    f'叫出{self.viewer}的名字，说你听了他的还是没听。说一句就出手，语音会接着往下播。'
                    f'只基于这段思路，不补充没出现的卡名。')
        if worth == 'plan':
            return (f'新的回合，你已经想好这回合整套怎么打：{reason}。第一步是{what}。用第一人称说一句这回合的打算'
                    f'（先防还是先打、为什么），说一句就出手，别把话说死：只说这回合，不预言下回合，'
                    f'也不断言敌人这回合死不了。只基于这段思路和局面卡，不补充没出现的卡名。')
        if worth == 'lethal':
            return (f'你正要{what}，这一下就能把它打死，你的思路是：{reason}。用第一人称说一句收掉它的话，'
                    f'干脆、带点得意，说一句就出手，语音会接着往下播。只基于这段思路，不补充没出现的卡名。')
        return (f'你正要{what}，你的思路是：{reason}。用第一人称说一句你要干什么、为什么，'
                f'说一句就出手，语音会接着往下播。只基于这段思路，不补充没出现的卡名。')

    async def _await_onset(self, gate, action_id):
        """等真实起播回执，到点就放行动作。返回给 Mod 的扁平回执。

        起播窗口的起点是「开始合成」，不是入队：窗口在 begin_speaking() 里才收紧，所以这里
        必须每轮重算剩余时间，不能一次性算死——一次算死会让宽窗口把整段等待拉长到想台词的
        时间都算进去，短窗口则永远等不到收紧的那一刻。
        """
        onset = asyncio.ensure_future(gate.audio_started.wait())
        cancelled = asyncio.ensure_future(gate.cancel_event.wait())
        try:
            while True:
                if gate.cancel_event.is_set() or gate.audio_started.is_set():
                    break
                remaining = gate.start_deadline - time.monotonic()
                if remaining <= 0:
                    break
                # 0.01 的上限只是轮询粒度：窗口被 begin_speaking 收紧后要在下一轮立刻生效。
                await asyncio.wait([onset, cancelled], timeout=min(remaining, 0.01),
                                   return_when=asyncio.FIRST_COMPLETED)
        finally:
            for waiter in (onset, cancelled):
                waiter.cancel()
        if gate.cancel_event.is_set():
            return self._overlap_reply(gate.status or 'cancelled', action_id)
        if gate.audio_started.is_set():
            at = gate.audio_start_utc_ms or int(time.time() * 1000)
            return {**self._overlap_reply('started', action_id), 'audio_start_utc_ms': at}
        # 起播窗口内没有出声：撤掉这句未开播的台词，动作照常走，绝不再重放。
        self.scheduler.cancel(gate)
        gate.cancel('expired')
        return self._overlap_reply('expired', action_id)

    async def _narrate_overlap(self, payload):
        """边说边打：只等真实起播回执（有上限），语音继续播，动作立刻执行。"""
        action_id, run_id = self._overlap_identity(payload)
        # 到达即记一条：没有这行就分不清「Mod 没发请求」和「发了但没出声」。
        import logging
        log = logging.getLogger('sts2.narrate')
        log.info('overlap arrived action=%s id=%s budget=%s', payload.get('action'), action_id,
                 payload.get('start_budget_ms'))
        if action_id is None:
            return self._overlap_reply('skipped', payload.get('action_id'))
        if self._overlap_expired(payload):
            log.info('overlap expired before generation id=%s', action_id)
            return self._overlap_reply('expired', action_id)
        action, reason = str(payload.get('action') or ''), str(payload.get('reason') or '')[:450]
        turn = self.turn_key()
        turn_start = action in ('play_card', 'use_potion') and turn != self.planned_turn
        if turn_start:
            self.planned_turn = turn  # 同一回合只说一次打算，普通牌不逐张建队列
        worth = self.worth(action, reason, turn_start)
        log.info('overlap worth=%s action=%s', worth, action)
        if not worth:
            return self._overlap_reply('skipped', action_id)
        text = self._overlap_text(worth, self.overlap_move(payload, action), reason)
        if self.safety.classify(text) != 'safe':
            return self._overlap_reply('skipped', action_id)
        screen = self.current_state.get('screen')
        stale = [t for t in self.scheduler.queue if t.kind == 'game' and not t.gate and t.priority > 7 and t.screen == screen]
        if stale:
            import heapq
            self.scheduler.queue = [t for t in self.scheduler.queue if t not in stale]
            heapq.heapify(self.scheduler.queue)
        gate = Gate(action_id=action_id, run_id=run_id,
                    start_budget_ms=payload.get('start_budget_ms', 300),
                    expires_at_utc_ms=payload.get('expires_at_utc_ms'))
        self._drop_pending_overlap()
        self.overlap_pending = gate
        self.overlap_active[(run_id, action_id)] = gate
        if not self.scheduler.offer(text, 'game', 1, f'overlap:{action_id}', ttl=GATE_START, gate=gate, screen=screen):
            self._release_overlap(gate)
            return self._overlap_reply('skipped', action_id)
        try:
            return await self._await_onset(gate, action_id)
        except asyncio.CancelledError:
            # Mod 断了或换局：未开播的这句直接撤掉，不留给下一场。
            self.scheduler.cancel(gate)
            gate.cancel('cancelled')
            raise
        finally:
            self._release_overlap(gate)

    def offer(self, text, priority=25, key=None):
        # 牌局话题要趁热说：排队太久就作废；关键时刻（优先级≤7）用常规时效。
        if self.safety.classify(text) == 'safe':
            self.scheduler.offer(text, 'game', priority, key, None if priority <= 7 else self.c['topic_ttl_seconds'],
                                 screen=str(self.current_state.get('screen') or '') or None)

    def update(self, state):
        state = state_payload(normalize_keys(state))
        self.received_at = self.clock()
        old = self.previous
        current = project_state(state)
        run_id = current['run_id']
        if run_id != old.get('run_id'):
            self.last_map = {}
            self.decision_ids.clear()
            # Never narrate queued events from a previous run after a restart/menu transition.
            import heapq
            self.scheduler.queue = [t for t in self.scheduler.queue if t.kind != 'game']
            heapq.heapify(self.scheduler.queue)
            if run_id:
                self.hook('run', character=current['character'])
        self.current_state = state
        if state.get('map'):
            self.last_map = state['map']
        floor = current['floor']
        if floor is not None and (floor, run_id) != (old.get('floor'), old.get('run_id')):
            self.hook('floor', floor=floor)  # 上一层不单独说，开打时自然会提
        screen = current['screen']
        old_screen = old.get('screen')
        if screen != old_screen:
            if screen == 'COMBAT':
                self.combat_start(state)
            elif old_screen == 'COMBAT' and screen == 'MAP':
                self.offer('你这场战斗打完了，进入战后阶段。只有明确看到奖励才能判断胜利，不要编造战果。', 12, f'combat-end:{run_id}:{floor}')
            if old_screen == 'COMBAT':
                self.hook('combat_end', floor=floor)
            if screen in ('SHOP', 'FAKE_MERCHANT'):
                gold = (state.get('run') or {}).get('gold', '未知')
                self.offer(f'你进了商店，手里有 {gold} 金币。', 30, f'shop:{run_id}:{floor}')
            if screen == 'EVENT':
                title = self.safety.public_text((state.get('event') or {}).get('title', '未知事件'), 60, '未知事件')
                self.offer(f'你走进事件房，事件名：{title}。没有结果前不要预言选项收益。', 30, f'event:{run_id}:{floor}')
        # 战后结算是一个画面一句话：打完了、奖励、选卡候选合成一条，选卡时先说后打那句再讲选了什么。
        reward = state.get('reward') or {}
        cards = tuple(str(card.get('name') or card.get('card_id') or '未知卡') for card in reward.get('card_options', []))
        if screen == 'REWARD' and screen != old_screen:
            ended = '这场仗打完了，' if old_screen == 'COMBAT' else ''
            picks = f'选卡候选：{"、".join(cards[:6])}，还没选定。' if cards else ''
            self.offer(f'{ended}你到了战后奖励阶段。可见奖励：' + self.safety.public_text(json.dumps(reward, ensure_ascii=False), 450, '待选择')
                       + f'。{picks}说一句反应就行，别编造选择结果和战果。', 12 if ended else 25, f'reward:{run_id}:{floor}')
        # Reward card-choice is a substate of REWARD, not necessarily a screen change.
        elif cards and (cards != old.get('_reward_cards') or run_id != old.get('run_id')):
            self.offer('你在挑卡牌奖励，当前候选：' + '、'.join(cards[:6]) + '。还没选定，不要编造选择结果。',
                       23, f'reward-cards:{run_id}:{floor}:{cards}')
        current['_reward_cards'] = cards
        # game_over may become populated one snapshot after screen transition.
        over = state.get('game_over') or {}
        ended = screen == 'GAME_OVER' and 'is_victory' in over
        if ended:
            won = over['is_victory']
            self.offer('你这把通关成功了！' if won else '这把你打输了，角色倒下了。可以不甘心、可以嘴硬，但别甩锅给观众，也别自暴自弃。', 0,
                       f'over:{run_id}:{won}')
            if not old.get('_over'):
                self.hook('over', won=bool(won), floor=floor)
        current['_over'] = ended
        hp, maximum = current['hp'], current['max_hp']
        low = isinstance(hp, (int, float)) and isinstance(maximum, (int, float)) and maximum > 0 and 0 < hp / maximum <= self.c['low_hp_ratio']
        prev_low = old.get('_low', False)
        if low and (not prev_low or run_id != old.get('run_id')):
            self.offer(f'你残血了！生命只剩 {hp}/{maximum}，紧张一下，但别乱了阵脚。', 5, f'low:{run_id}:{floor}')
            self.hook('low', hp=hp, max_hp=maximum, floor=floor)
        current['_low'] = low
        self.previous = current
        return {k: v for k, v in current.items() if not k.startswith('_')}

    def brief(self):
        """她说话时看到的“局面卡”：从最新快照里挑说牌需要的东西，控制长度。只读、只给模型看。"""
        state = self.current_state
        if not state:
            return {'画面': '还没连上游戏'}
        if self.expired():
            return {'画面': '游戏状态已过期，等待新快照'}
        view = state.get('agent_view') or {}
        run, vrun = state.get('run') or {}, view.get('run') or {}
        combat, vcombat = state.get('combat') or {}, view.get('combat') or {}
        clean = lambda text, limit=90: self.safety.public_text(_markup(text), limit)
        card = {'画面': SCREEN_NAMES.get(str(state.get('screen')), str(state.get('screen') or '未知'))}
        if run:
            card['第几层'] = run.get('floor')
            card['我'] = (f'{run.get("character_name") or "?"}，{run.get("current_hp")}/{run.get("max_hp")}血，'
                         f'{run.get("gold", "?")}金币' + (f'，进阶{run["ascension"]}' if run.get('ascension') else ''))
        if combat:
            me = combat.get('player') or {}
            powers = '、'.join(f'{x.get("name")}{x.get("amount") or ""}' for x in me.get('powers') or [] if x.get('name'))
            card['回合'] = state.get('turn')
            card['我这回合'] = (f'{me.get("current_hp")}/{me.get("max_hp")}血，格挡{me.get("block", 0)}，'
                              f'能量{me.get("energy")}/{run.get("max_energy", "?")}' + (f'，状态：{powers}' if powers else ''))
            hand = vcombat.get('hand') or []
            cards = [clean(c.get('line') or c.get('name')) for c in hand[:10]] if hand else \
                [clean(f'{c.get("name")} [{c.get("energy_cost")}费]：{c.get("resolved_rules_text") or ""}') for c in (combat.get('hand') or [])[:10]]
            if cards:  # 开打那一瞬间快照里手牌还是空的（游戏正在自动发牌）：不给空列表，免得她说“还没摸牌”
                card['手牌'] = cards
            foes = []
            for e in combat.get('enemies') or []:
                if not e.get('is_alive', True):
                    continue
                plan = '、'.join(_intent(i) for i in e.get('intents') or []) or '未知'
                buffs = '、'.join(f'{x.get("name")}{x.get("amount") or ""}' for x in e.get('powers') or [] if x.get('name'))
                hp, top = e.get('current_hp'), e.get('max_hp')
                dying = isinstance(hp, int) and isinstance(top, int) and hp <= max(10, top // 10)
                foes.append(clean(f'{e.get("name")} {hp}/{top}血' + ('（快死了）' if dying else '') + f'，格挡{e.get("block", 0)}，'
                                  f'这回合要{plan}' + (f'，状态：{buffs}' if buffs else ''), 120))
            card['敌人'] = foes
            piles = vrun.get('piles') or {}
            card['牌堆'] = f'抽牌堆{len(piles.get("draw") or vcombat.get("draw") or [])}张，弃牌堆{len(piles.get("discard") or vcombat.get("discard") or [])}张'
            if combat.get('end_turn_will_kill_player'):
                card['危险'] = '现在直接结束回合会死'
        relics = [_markup(r.get('name')) for r in run.get('relics') or [] if r.get('name')]
        if relics:
            card['遗物'] = '、'.join(relics[:15])
        potions = [p.get('name') for p in run.get('potions') or [] if p.get('name')]
        card['药水'] = '、'.join(potions) or '没有'
        deck = vrun.get('deck') or []
        if deck:
            card['卡组'] = clean('、'.join(_markup(str(c.get('line', '')).split(' [')[0]) for c in deck[:25]), 400)
        event = state.get('event') or {}
        if event.get('title'):
            card['事件'] = clean(event['title'], 40)
        return card

    def filler(self):
        """保底解说的话题：在一局里才有，按画面轮换角度；不在局里返回 None。"""
        state = self.current_state or {}
        screen = str(state.get('screen') or '')
        if not state.get('run') or screen in NO_RUN or self.expired():
            return None
        if screen == 'COMBAT' and self.clock() - self.last_gate < GATE_FRESH:
            return None  # 先说后打在工作时，战斗里每回合开头已经会说打算，不再硬凑
        aspects = FILLER.get(screen, FILLER_DEFAULT)
        aspect = aspects[self.filler_turn % len(aspects)]
        self.filler_turn += 1
        return f'边打边自言自语一句，说说{aspect}。从局面卡里挑一个具体的点，带点态度；别报一串数字，别重复刚才说过的话。'

    def combat_start(self, state):
        run = state.get('run') or {}
        combat = state.get('combat') or {}
        enemies = [str(e.get('name') or e.get('enemy_id') or '未知敌人') for e in combat.get('enemies', [])]
        room_type = combat.get('room_type') or run.get('room_type') or ''
        # Cached MAP current_node is the PREVIOUS room, not the new encounter.
        game_map = state.get('map') or {}
        node = game_map.get('current_node') or {}
        for n in game_map.get('nodes', []):
            if node and n.get('row') == node.get('row') and n.get('col') == node.get('col'):
                room_type = n.get('node_type', room_type)
        boss = run.get('boss_id')
        if boss and any(e.get('enemy_id') == boss for e in combat.get('enemies', [])):
            room_type = 'Boss'
        classified = False
        if not room_type:
            enemy_types = [self.monsters.get(e.get('enemy_id'), '').lower() for e in combat.get('enemies', [])]
            if 'boss' in enemy_types or 'elite' in enemy_types:
                room_type = 'Boss' if 'boss' in enemy_types else 'Elite'
                classified = True
        special = room_type.lower() in ('boss', 'elite')
        label = {'boss': 'Boss 战', 'elite': '精英战'}.get(room_type.lower(), '战斗（类型未确认，不要猜成精英或Boss）')
        if classified:
            label = f'遇到了游戏怪物资料标为 {room_type} 级的敌人（依据怪物类型，不是房间的直接标记）'
        self.offer(f'你开战了：{label}，对面是{"、".join(enemies[:3]) or "还没看清的敌人"}。说一句开打时的反应就行，不用报敌人的数据，也别提手牌（开打时游戏会自动发好牌）。', 7 if special else 20,
                   f'combat:{state.get("run_id")}:{run.get("floor")}')
        self.hook('combat', room=room_type if special else '', floor=run.get('floor'), enemies='、'.join(enemies[:4]))

    def event(self, kind, envelope):
        if not isinstance(envelope, dict):
            return
        data = normalize_keys(envelope.get('data') or {})
        if not isinstance(data, dict):
            return
        # Keep the existing accepted-decision ID dedupe, shared with /decisions.
        if kind == 'decision_made':
            self.decision(data)
            return
        event_id = envelope.get('event_id')
        if event_id is None:
            event_id = envelope.get('id')
        if event_id is not None:
            event_id = str(event_id)
            if event_id in self.event_ids:
                return
            self.event_ids.add(event_id)
            if len(self.event_ids) > 512:
                self.event_ids = {event_id}
        if kind == 'event_state_changed' and self.clock() - self.last_gate >= GATE_FRESH:
            # 先说后打在工作时，事件里每个选择出手前已经说过了，不再补一句“有新进展”。
            self.offer('事件出现了新的进展，等待当前画面确认具体结果，不编造。', 35,
                       f'event-change:{self.current_state.get("run_id")}:{(self.current_state.get("run") or {}).get("floor")}')

    def expired(self):
        return (self.stale_seconds is not None and self.received_at is not None
                and self.clock() - self.received_at > self.stale_seconds)

    def reset_state(self):
        """Invalidate display data, preserving same-process/run dedupe on reconnect."""
        import heapq
        self.current_state = {}
        self.last_map = {}
        self.received_at = None
        # Do not cancel narration gates or change the real agent's action policy.
        self.scheduler.queue = [t for t in self.scheduler.queue if t.kind != 'game' or t.gate]
        heapq.heapify(self.scheduler.queue)

    def turn_key(self):
        state = self.current_state or {}
        return (state.get('run_id'), (state.get('run') or {}).get('floor'), state.get('turn'))

    def worth(self, action, reason, turn_start=False):
        """这一步值不值得说：'lethal' 斩杀 / 'key' 保命这类关键操作 / 'plan' 回合开头的打算 / 'normal' 普通决定 / None 不说。

        战斗里像真人主播：每回合第一张牌前说一句打算，保命这种关键操作再说一句，其余出牌不说；
        两句战斗台词至少隔 combat_gap 秒，只有斩杀不受这个限制。选卡、选路、买东西、选事件这类决定按 decision_cooldown_seconds 冷却。
        游戏 AI 的思路常常是英文，关键词中英都认。
        """
        if action not in NARRATED or not reason or self.safety.classify(reason) != 'safe':
            return None
        now = self.clock()
        # 打牌的她回应了观众建议（思路里点了名）：说一句听没听，让观众知道自己的话有用。每条建议只说一次。
        self.viewer = None
        board = self.guidance.snapshot()['items'] if self.guidance else []
        for item in board:
            key = (item['name'], item['text'])
            if item['name'] in reason and key not in self.answered:
                self.answered.add(key)
                self.viewer = item['name']
                self.last_combat_line = now
                return 'viewer'
        if action == 'combat_situation':
            # 每回合一句，和「每回合第一张牌前说打算」同一个节拍；不受 combat_gap 限制，因为这里
            # 本来就没有逐张牌的碎句需要压。
            self.last_combat_line = now
            return 'situation'
        if action in ('play_card', 'use_potion'):
            if LETHAL.search(reason) and not NOT_LETHAL.search(reason):
                self.last_combat_line = now
                return 'lethal'
            kind = 'key' if KEY_MOVE.search(reason) else 'plan' if turn_start else None
            if not kind or now - self.last_combat_line < self.c.get('combat_gap_seconds', 20):
                return None
            self.last_combat_line = now
            return kind
        if now - self.last_decision < self.c['decision_cooldown_seconds']:
            return None
        self.last_decision = now
        return 'normal'

    def decision(self, data):
        """事后解说（Mod 没开先说后打时的退路）：从 /decisions 读到已经执行的操作。"""
        if not isinstance(data, dict):
            return
        key = data.get('id')
        if not isinstance(key, (str, int)) or isinstance(key, bool):
            return
        if key in self.decision_ids:
            return
        self.decision_ids.add(key)
        if len(self.decision_ids) > 1000:
            self.decision_ids = {key}
        if self.clock() - self.last_gate < GATE_FRESH:
            return  # 先说后打在工作，这一步出手前已经问过了
        action, reason = data.get('action', ''), data.get('reason') or ''
        worth = self.worth(action, reason)
        if worth:
            self.offer(f'你刚刚执行了 {action}，你当时记下的思路是：{reason[:450]}。用第一人称一句话讲这一步的想法，只基于这段思路，不补充没出现的卡名。',
                       22 if worth == 'key' else 38, f'decision:{self.process_id}:{self.current_state.get("run_id")}:{key}')

    def move(self, action, card_index=None, target_index=None):
        """把 Mod 发来的动作翻成人话；出牌时从当前快照里找牌名和目标。"""
        combat = self.current_state.get('combat') or {}
        hand = combat.get('hand') or []
        if action == 'play_card' and isinstance(card_index, int) and 0 <= card_index < len(hand):
            text = f'打出「{_markup(hand[card_index].get("name") or "这张牌")}」'
            foes = combat.get('enemies') or []
            if isinstance(target_index, int) and 0 <= target_index < len(foes) and foes[target_index].get('name'):
                text += f'，打{_markup(foes[target_index]["name"])}'
            return self.safety.public_text(text, 60)
        return MOVES.get(action, action)

    def overlap_move(self, payload, action):
        """重叠模式的台词只用 Mod 已验证快照里的卡名/目标名，绝不用此刻可能已经变了的当前手牌。"""
        card_name = _markup(payload.get('card_name') or '')
        target_name = _markup(payload.get('target_name') or '')
        if action == 'play_card' and card_name:
            text = f'打出「{card_name}」'
            if target_name:
                text += f'，打{target_name}'
            return self.safety.public_text(text, 60)
        return self.move(action, payload.get('card_index'), payload.get('target_index'))

    async def narrate(self, payload):
        """先说后打：Mod 执行一步前来问。值得说就排到最前面，等她说完再回；否则立刻回。返回她说没说。"""
        self.last_gate = self.clock()
        mode = payload.get('mode') if isinstance(payload, dict) else None
        if mode == 'cancel':
            return self._overlap_cancel(payload)
        if mode == 'overlap':
            return await self._narrate_overlap(payload)
        action, reason = str(payload.get('action') or ''), str(payload.get('reason') or '')[:450]
        turn = self.turn_key()
        turn_start = action in ('play_card', 'use_potion') and turn != self.planned_turn
        if turn_start:
            self.planned_turn = turn  # 这回合的第一步：说不说都算过了，同一回合不再说打算
        worth = self.worth(action, reason, turn_start)
        if not worth:
            return False
        what = self.move(action, payload.get('card_index'), payload.get('target_index'))
        if worth == 'situation':
            text = (f'局面是这样：{reason}用第一人称说一句这回合的打算，像主播开打前顺口说一句：'
                    f'先防还是先打、为什么。不点具体牌名，不预言下回合。一句就够，说完就出手。')
        elif worth == 'viewer':
            text = (f'你正要{what}，你的思路是：{reason}。这一步和观众{self.viewer}的建议有关：动手之前用第一人称说一句，'
                    f'叫出{self.viewer}的名字，说你听了他的还是没听，说完就出手。只基于这段思路，不补充没出现的卡名。')
        elif worth == 'plan':
            text = (f'新的回合，你已经想好这回合整套怎么打：{reason}。第一步是{what}。动手之前用第一人称说一句这回合的打算'
                    f'（先防还是先打、为什么），说完就出手。中途抽到新牌你会重新想，所以别把话说死：'
                    f'只说这回合，不预言下回合会怎样，也不断言敌人这回合死不了。只基于这段思路和局面卡，不补充没出现的卡名。')
        elif worth == 'lethal':
            text = (f'你正要{what}，这一下就能把它打死，你的思路是：{reason}。动手之前用第一人称说一句收掉它的话，'
                    f'干脆、带点得意，说完就出手。只基于这段思路，不补充没出现的卡名。')
        else:
            text = (f'你正要{what}，你的思路是：{reason}。动手之前先用第一人称说一句你要干什么、为什么，'
                    f'像边想边说出口，说完就出手。只基于这段思路，不补充没出现的卡名。')
        if self.safety.classify(text) != 'safe':
            return False
        screen = self.current_state.get('screen')
        stale = [t for t in self.scheduler.queue if t.kind == 'game' and not t.gate and t.priority > 7 and t.screen == screen]
        if stale:
            # 她马上要讲这一步：排着队的、讲同一个画面的旧话题就不念了，免得一件事说好几遍。
            import heapq
            self.scheduler.queue = [t for t in self.scheduler.queue if t not in stale]
            heapq.heapify(self.scheduler.queue)
        gate = Gate()
        if not self.scheduler.offer(text, 'game', 1, f'gate:{time.monotonic()}', ttl=GATE_START, gate=gate, screen=screen):
            return False
        started = time.monotonic()
        try:
            await asyncio.wait_for(gate.started.wait(), GATE_START)
        except asyncio.TimeoutError:
            self.scheduler.cancel(gate)  # 前面那句太长、或者限额满了：这一步不说，别让游戏干等
            log.info('Narrate %s skipped: not started within %ss', action, GATE_START)
            return False
        try:
            await asyncio.wait_for(gate.done.wait(), max(1, GATE_TOTAL - (time.monotonic() - started)))
        except asyncio.TimeoutError:
            pass
        log.info('Narrate %s: game held %.1fs', action, time.monotonic() - started)
        return True


READER_ERRORS = (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, TypeError, RecursionError)


class GameReader:
    def __init__(self, session, base_url, topics, hub, config):
        self.session, self.url, self.topics, self.hub, self.c = session, base_url.rstrip('/'), topics, hub, config
        self.refresh = asyncio.Event()
        self.last_process = None
        self.identity_verified = False
        self.first_decisions = True
        self.last_decision_poll = float('-inf')
        self.last_state_at = None
        self.projection = project_state({'screen': 'UNKNOWN'})
        self.http_diagnostic = {'status': 'pending', 'health': 'pending', 'state': 'pending',
                                'decisions': 'pending', 'monsters': 'pending',
                                'updated_at': None, 'last_error': None}
        self.sse_diagnostic = {'status': 'never_connected', 'updated_at': None,
                               'last_event_at': None, 'last_error': None}
        # /state has no source capture timestamp. This is local RECEIVE age only.
        self.stale_seconds = max(15.0, float(config.get('snapshot_seconds', 8)) * 2)
        if self.topics is not None:
            self.topics.stale_seconds = self.stale_seconds

    async def get(self, path, params=None):
        if path not in ALLOWED_PATHS or path == '/events/stream':
            raise ValueError('Read-only game allowlist violation')
        async with self.session.get(self.url + path, params=params, timeout=aiohttp.ClientTimeout(total=5), allow_redirects=False) as r:
            r.raise_for_status()
            if r.status != 200:
                raise ValueError('Unexpected HTTP status')
            body = await r.json()
            if not isinstance(body, dict) or body.get('ok') is not True or 'data' not in body:
                raise ValueError('Game API not ready')
            return normalize_keys(body['data'])

    async def _health(self):
        health = await self.get('/health')
        if not isinstance(health, dict) or health.get('service') != 'sts2-ai-agent':
            raise ValueError('Wrong local game service')
        process = health.get('process_id')
        if self.last_process != process:
            self.first_decisions = True
            self.last_decision_poll = float('-inf')
            self.topics.decision_ids.clear()
            self.topics.event_ids.clear()
            self.topics.monsters = {}
            self.http_diagnostic['monsters'] = 'pending'
            if self.last_process is not None:
                self.topics.reset_state()
                self.topics.previous = {}
                self.http_diagnostic.update(status='pending', state='pending')
                self.last_state_at = None
                self.projection = project_state({'screen': 'UNKNOWN'})
        self.last_process = process
        self.topics.process_id = process
        self.identity_verified = True
        return health

    async def _publish(self):
        age = None if self.last_state_at is None else max(0, time.monotonic() - self.last_state_at)
        fresh = (self.http_diagnostic['status'] == 'ok' and age is not None and age <= self.stale_seconds)
        await self.hub.status_update(
            game_online=fresh, game_stream=self.sse_diagnostic['status'] == 'connected',
            game=self.projection if fresh else project_state({'screen': 'UNKNOWN'}),
            sts2_diagnostics={'http': dict(self.http_diagnostic), 'sse': dict(self.sse_diagnostic),
                              'fresh': fresh, 'age_seconds': None if age is None else round(age, 3),
                              'freshness_basis': 'local_receive_time'})

    async def poll_once(self):
        phase = 'health'
        try:
            health = await self._health()
            self.http_diagnostic['health'] = 'ok'
            # Load classification metadata before topics sees a new encounter,
            # preserving the existing monster-based combat classification.
            if self.http_diagnostic['monsters'] == 'pending':
                try:
                    monsters = await self.get('/data/monsters')
                    if not isinstance(monsters, list):
                        raise ValueError('Invalid monster metadata')
                    self.topics.monsters = {m['id']: m.get('type', '') for m in monsters
                                            if isinstance(m, dict) and isinstance(m.get('id'), str)
                                            and isinstance(m.get('type', ''), str)}
                    self.http_diagnostic['monsters'] = 'ok'
                except READER_ERRORS:
                    self.topics.monsters = {}
                    self.http_diagnostic['monsters'] = 'error'
            phase = 'state'
            process = self.last_process
            state = state_payload(await self.get('/state'))
            if process != self.last_process:
                raise ValueError('Service changed during snapshot')
            self.topics.update(state)
            self.projection = project_state(state, health)
            for key, value in self.projection.items():
                if isinstance(value, str):
                    self.projection[key] = self.topics.safety.public_text(value, 80, '未知')
            self.last_state_at = time.monotonic()
            self.http_diagnostic.update(status='ok', state='ok', updated_at=time.time(), last_error=None)
            await self._publish()
        except READER_ERRORS as exc:
            self.http_diagnostic.update(status='error', last_error=type(exc).__name__)
            self.http_diagnostic[phase] = 'error'
            if phase == 'health':
                self.identity_verified = False
                self.http_diagnostic['state'] = 'unavailable'
            self.topics.reset_state()
            self.projection = project_state({'screen': 'UNKNOWN'})
            await self._publish()
            log.warning('Game snapshot unavailable (%s); reconnecting', type(exc).__name__)
            return None
        # Optional metadata/log endpoints cannot invalidate a good /state.
        if time.monotonic() - self.last_decision_poll > 20:
            try:
                rows = await self.get('/decisions', {'limit': 10})
                if not isinstance(rows, list):
                    raise ValueError('Invalid decisions payload')
                rows = [row for row in rows if isinstance(row, dict)
                        and type(row.get('id')) in (str, int)]
                if self.first_decisions:
                    self.topics.decision_ids.update(row['id'] for row in rows)
                    self.first_decisions = False
                else:
                    for row in rows:
                        if row.get('run_id') == state.get('run_id'):
                            self.topics.decision(row)
                self.http_diagnostic['decisions'] = 'ok'
            except READER_ERRORS:
                self.http_diagnostic['decisions'] = 'error'
            self.last_decision_poll = time.monotonic()
        await self._publish()
        return state

    async def snapshots(self):
        while True:
            # Clear BEFORE poll so an event arriving during HTTP is not lost.
            self.refresh.clear()
            await self.poll_once()
            try:
                await asyncio.wait_for(self.refresh.wait(), self.c['snapshot_seconds'])
                await asyncio.sleep(0.6)  # retain existing coalescing, not one state per card
            except asyncio.TimeoutError:
                pass

    async def _stream_activity(self):
        previous = self.sse_diagnostic.get('last_received_at')
        self.sse_diagnostic['last_received_at'] = time.time()
        # Comments count as liveness, never state freshness. Avoid a hub broadcast
        # per data line in a multi-line envelope.
        if previous is None or self.sse_diagnostic['last_received_at'] - previous > 1:
            await self._publish()

    async def stream_once(self):
        try:
            # Reuse the same service identity boundary, including on SSE-only starts.
            await self._health()
            process = self.last_process
            async with self.session.get(self.url + '/events/stream', timeout=aiohttp.ClientTimeout(total=None, sock_read=40), allow_redirects=False) as response:
                response.raise_for_status()
                if response.status != 200 or 'text/event-stream' not in response.headers.get('Content-Type', ''):
                    raise ValueError('Expected SSE')
                self.sse_diagnostic.update(status='connected', updated_at=time.time(), last_error=None)
                await self._publish()
                self.refresh.set()
                async for kind, envelope in sse_frames(response.content, self._stream_activity):
                    self.sse_diagnostic['last_event_at'] = time.time()
                    data = envelope.get('data')
                    # Events without a current HTTP snapshot are only refresh hints.
                    # decision_made lacks run_id upstream; never invent one across a reconnect.
                    if (process == self.last_process and self.topics.current_state and not self.topics.expired()
                            and isinstance(data, dict)
                            and (data.get('run_id') is None or data.get('run_id') == self.topics.current_state.get('run_id'))):
                        self.topics.event(kind, envelope)
                    if kind in ('stream_ready', 'session_started', 'combat_started', 'combat_ended', 'screen_changed', 'reward_decision_required'):
                        self.refresh.set()
                    await self._publish()
                self.sse_diagnostic.update(status='disconnected', last_error='eof')
        except READER_ERRORS as exc:
            self.sse_diagnostic.update(status='error', last_error=type(exc).__name__)
            log.warning('Game SSE disconnected (%s)', type(exc).__name__)
        except asyncio.CancelledError:
            self.sse_diagnostic.update(status='cancelled', last_error=None)
            raise
        finally:
            if self.sse_diagnostic['status'] == 'connected':
                self.sse_diagnostic['status'] = 'disconnected'
            await self._publish()

    async def stream(self):
        while True:
            await self.stream_once()
            await asyncio.sleep(self.c['reconnect_seconds'])

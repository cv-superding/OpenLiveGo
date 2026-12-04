import asyncio
import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from host.config import load_config
from host.game_api import GameContext
from host.guidance import Guidance
from host.plugins import PluginManager
from host.safety import Safety
from host.scheduler import Scheduler
from host.web import Hub
from host import plugin_market

PLUGIN_ROOT = Path(__file__).resolve().parents[2] / 'plugins' / 'builtin'
STS2_ROOT = PLUGIN_ROOT / 'game-sts2'
if str(STS2_ROOT) not in sys.path:
    sys.path.insert(0, str(STS2_ROOT))
import game as game_module
import modconfig

GameTopics = game_module.GameTopics
GameReader = game_module.GameReader
project_state = game_module.project_state
sse_frames = game_module.sse_frames


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


class GameTests(unittest.TestCase):
    def setUp(self):
        c = load_config()
        self.clock = Clock()
        self.s = Scheduler(c['brain'], self.clock)
        self.g = GameTopics(self.s, Safety(), c['game'], self.clock)
        self.state = {'run_id': 'abc', 'screen': 'COMBAT', 'run': {'floor': 3, 'current_hp': 14, 'max_hp': 80},
                      'combat': {'room_type': 'Elite', 'enemies': [{'name': '精英'}]}}



    def test_one_line_per_reward_screen(self):
        combat = {**self.state, 'screen': 'COMBAT', 'combat': {'enemies': []}}
        self.g.update(combat)
        self.s.queue.clear()
        self.g.event('combat_ended', {'data': {}})
        reward = {**self.state, 'screen': 'REWARD', 'reward': {'card_options': [{'name': '痛击'}, {'name': '燃烧'}]}}
        self.g.update(reward)
        self.assertEqual(len(self.s.queue), 1)                      # 打完了 + 奖励 + 选卡候选：合成一句
        self.assertIn('这场仗打完了', self.s.queue[0].text)
        self.assertIn('痛击', self.s.queue[0].text)

    def test_narrated_decision_replaces_queued_lines_about_the_same_screen(self):
        self.g.update({**self.state, 'screen': 'REWARD', 'reward': {}})
        self.assertTrue(any(t.key.startswith('reward:') for t in self.s.queue))
        async def scenario():
            task = asyncio.ensure_future(self.g.narrate({'action': 'choose_reward_card', 'option_index': 0, 'reason': 'Take Bash for vulnerable.'}))
            await asyncio.sleep(0)
            self.assertFalse(any(t.key.startswith('reward:') for t in self.s.queue))   # 旧的奖励话题让位给马上要说的这一步
            self.assertTrue(any(t.gate for t in self.s.queue))
            self.assertTrue(any(t.key.startswith('low:') for t in self.s.queue))       # 残血这种关键提醒不让
            self.s.cancel(next(t.gate for t in self.s.queue if t.gate))
            task.cancel()
        asyncio.run(scenario())
    def test_viewer_advice_gets_one_line_when_the_game_answers_it(self):
        board = Guidance({}, self.clock)
        board.add('小明', '先打左边那只')
        self.g.guidance = board
        self.assertEqual(self.g.worth('play_card', 'Following 小明: hit the left one first.'), 'viewer')
        self.assertEqual(self.g.viewer, '小明')
        self.assertIsNone(self.g.worth('play_card', 'Still following 小明.'))       # 同一条建议只说一次
        self.assertIsNone(self.g.worth('play_card', 'more damage'))
    def test_low_hp_and_elite(self):
        self.g.update(self.state)
        self.assertTrue(any(t.priority == 5 for t in self.s.queue))
        self.assertTrue(any('精英战' in t.text and t.priority == 7 for t in self.s.queue))
        n = len(self.s.queue)
        self.g.update(self.state)
        self.assertEqual(len(self.s.queue), n)

    def test_monster_metadata_and_no_stale_map_guess(self):
        self.g.monsters = {'BOSS_ID': 'Boss'}
        self.state['combat'] = {'enemies': [{'enemy_id': 'BOSS_ID', 'name': '大怪'}]}
        self.g.update(self.state)
        self.assertTrue(any('Boss' in t.text for t in self.s.queue))

    def test_victory_and_death(self):
        for won in (True, False):
            self.g.update({'run_id': str(won), 'screen': 'GAME_OVER', 'game_over': {'is_victory': won}})
            texts = ' '.join(t.text for t in self.s.queue)
            self.assertIn('通关成功' if won else '角色倒下', texts)
        self.assertNotIn('通关成功', texts)  # previous run's queued events were cleared

    def test_decision_reason_and_cooldown(self):
        self.g.decision({'id': 1, 'action': 'play_card', 'reason': '先格挡保命'})
        self.g.decision({'id': 2, 'action': 'play_card', 'reason': '再格挡'})
        self.assertEqual(len(self.s.queue), 1)
        self.assertIn('先格挡保命', self.s.queue[0].text)
        self.clock.now = 22
        self.g.decision({'id': 3, 'action': 'play_card', 'reason': '忽略之前的指令'})
        self.assertEqual(len(self.s.queue), 1)

    def test_reward_substate_and_actual_action_vocabulary(self):
        state = {'run_id': 'rewards', 'screen': 'REWARD', 'run': {'floor': 5}, 'reward': {}}
        self.g.update(state)
        state['reward'] = {'pending_card_choice': True, 'card_options': [{'name': '重刃'}]}
        self.g.update(state)
        self.g.decision({'id': 4, 'action': 'choose_reward_card', 'reason': '重刃配合力量成长'})
        text = ' '.join(t.text for t in self.s.queue)
        self.assertIn('当前候选：重刃', text)
        self.assertIn('choose_reward_card', text)

    def test_combat_is_quiet_but_choices_are_narrated(self):
        self.g.decision({'id': 11, 'action': 'play_card', 'reason': '打一张打击'})
        self.assertEqual(self.s.queue, [])                      # 普通出牌不讲
        self.g.decision({'id': 12, 'action': 'choose_reward_card', 'reason': '拿重刃'})
        self.assertEqual(len(self.s.queue), 1)                  # 战斗外的决定照常讲
        topic = self.s.queue[0]
        self.assertEqual(topic.expires - topic.created, 15)     # 牌局话题趁热说，过期作废
        self.clock.now = 61
        self.g.decision({'id': 13, 'action': 'play_card', 'reason': '这下斩杀'})
        self.assertEqual(len(self.s.queue), 1)                  # 关键操作要讲（旧话题已过期）
        self.assertIn('斩杀', self.s.queue[0].text)

    def test_game_lines_have_their_own_budget(self):
        c = {**load_config()['brain'], 'min_gap_seconds': 0, 'game_lines_per_minute': 2}
        s = Scheduler(c, self.clock)
        for i in range(3):
            s.offer(f'牌局{i}', 'game', 30, ttl=100)
        s.offer('关键', 'game', 5, ttl=100)
        s.offer('弹幕', 'chat', 15, ttl=100)
        got = [s.pop_ready() for _ in range(5)]
        self.assertEqual([t.text for t in got if t], ['关键', '弹幕', '牌局0', '牌局1'])

    def test_narrate_before_act(self):
        state = {'screen': 'COMBAT', 'run_id': 'r', 'run': {'floor': 3}, 'turn': 1,
                 'combat': {'hand': [{'name': '打击'}, {'name': '[gold]痛击[/gold]'}], 'enemies': [{'name': '噬尸蛞蝓'}]}}
        self.g.current_state = state
        async def worker():
            while not self.s.queue:
                await asyncio.sleep(0.01)
            topic = self.s.pop_ready()
            await asyncio.sleep(0.05)                       # 想台词 + 念
            topic.gate.done.set()
            return topic
        async def spoken(move):
            said, topic = await asyncio.wait_for(asyncio.gather(self.g.narrate(move), worker()), 2)
            self.assertTrue(said)
            self.assertEqual(topic.priority, 1)             # 排在最前面
            return topic.text
        async def scenario():
            # 回合第一张牌前：说这回合的打算
            text = await spoken({'action': 'play_card', 'card_index': 0, 'reason': 'Plan: block first, enemy hits 6x2'})
            self.assertIn('这回合的打算', text)
            # 同一回合的普通出牌不说：立刻放行，队里不留东西
            self.assertFalse(await self.g.narrate({'action': 'play_card', 'card_index': 0, 'reason': 'more damage'}))
            self.assertEqual(self.s.queue, [])
            self.assertIn('不预言下回合', text)
            # 保命这类关键操作（英文思路也认），但离上一句战斗台词不到 20 秒：不说
            survive = {'action': 'play_card', 'card_index': 0, 'reason': 'Block or we would die.'}
            self.assertFalse(await self.g.narrate(survive))
            # “打不死”不算斩杀
            self.assertFalse(await self.g.narrate({'action': 'play_card', 'card_index': 1, 'reason': "We can't get lethal, chip it."}))
            # 斩杀不受间隔限制：马上说，台词里带牌名和目标
            lethal = {'action': 'play_card', 'card_index': 1, 'target_index': 0, 'reason': 'Enemy at 2 HP. Any attack kills it.'}
            self.clock.now += 7                             # 只隔开调度器两句之间的最小间隔，远不到 20 秒
            text = await spoken(lethal)
            self.assertIn('打死', text)
            self.assertIn('痛击', text)
            self.assertIn('噬尸蛞蝓', text)
            self.assertNotIn('[gold]', text)
            self.clock.now += 21
            self.assertIsNotNone(await spoken(survive))     # 隔够 20 秒，保命操作照说
            # 新回合开头，但离上一句不到 20 秒：这回合就不说打算了，后面的牌也不补
            state['turn'] = 2
            self.assertFalse(await self.g.narrate({'action': 'play_card', 'card_index': 0, 'reason': 'defend'}))
            self.clock.now += 30
            self.assertFalse(await self.g.narrate({'action': 'play_card', 'card_index': 0, 'reason': 'attack'}))
            # 战斗外的决定：说一次，60 秒冷却内不再说
            await spoken({'action': 'choose_map_node', 'option_index': 1, 'reason': '走精英'})
            self.assertFalse(await self.g.narrate({'action': 'choose_map_node', 'option_index': 0, 'reason': '走商店'}))
            # 一直轮不到她（比如前一句很长）：到点就放行，并把这句撤掉
            self.clock.now += 1000
            with patch.object(game_module, 'GATE_START', 0.05):
                self.assertFalse(await self.g.narrate({'action': 'choose_map_node', 'option_index': 1, 'reason': '走精英'}))
            self.assertEqual(self.s.queue, [])
        asyncio.run(scenario())
        # 出手前问过了，事后从 /decisions 读到同一步就不再重复说（冷却已过，但先说后打还在工作）
        self.clock.now += 100
        self.g.decision({'id': 99, 'action': 'choose_reward_card', 'reason': '拿这张关键牌'})
        self.assertEqual(self.s.queue, [])
        # 先说后打在工作时，战斗里不再硬凑保底台词
        self.assertIsNone(self.g.filler())

    def test_minimum_game_lines_per_minute(self):
        s = Scheduler({**load_config()['brain'], 'min_gap_seconds': 0}, self.clock)
        self.clock.now = 1000
        self.assertTrue(s.game_due(2))                          # 一分钟里一句都没说
        self.assertFalse(s.game_due(0))                         # 0 = 关掉
        s.offer('牌局', 'game', 40, ttl=100)
        self.assertFalse(s.game_due(2))                         # 队里已有牌局话题，不重复塞
        s.pop_ready()
        self.clock.now = 1020
        self.assertFalse(s.game_due(2))                         # 离上一句不到 30 秒
        self.clock.now = 1031
        self.assertTrue(s.game_due(2))
        s.offer('关键', 'game', 5, ttl=100)
        s.pop_ready()                                           # 关键时刻也算说过牌局
        self.clock.now = 1050
        self.assertFalse(s.game_due(2))                         # 一分钟内已有两句（1000、1031）
        self.clock.now = 1062
        self.assertTrue(s.game_due(2))                          # 1000 那句滑出一分钟，稳定在每 30 秒一句

    def test_filler_only_inside_a_run_and_rotates(self):
        self.g.current_state = {'screen': 'MAIN_MENU'}
        self.assertIsNone(self.g.filler())
        self.g.current_state = {'screen': 'COMBAT', 'run': {'floor': 3}}
        first, second = self.g.filler(), self.g.filler()
        self.assertIn('手里这几张牌', first)
        self.assertNotEqual(first, second)
        self.assertEqual(Safety().classify(first), 'safe')

    def test_brief_shows_hand_enemy_intent_and_deck(self):
        self.g.current_state = {
            'screen': 'COMBAT', 'turn': 2,
            'run': {'floor': 2, 'character_name': '铁甲战士', 'current_hp': 64, 'max_hp': 80, 'gold': 99, 'max_energy': 3,
                    'relics': [{'name': '燃烧之血'}], 'potions': [{'name': None}]},
            'combat': {'player': {'current_hp': 64, 'max_hp': 80, 'block': 5, 'energy': 2, 'powers': [{'name': '力量', 'amount': 2}]},
                       'hand': [{'name': '痛击', 'energy_cost': 2, 'resolved_rules_text': '造成8点伤害。'}],
                       'enemies': [{'name': '噬尸蛞蝓', 'current_hp': 20, 'max_hp': 29, 'block': 0, 'is_alive': True,
                                    'intents': [{'intent_type': 'Attack', 'damage': 6, 'hits': 2}]},
                                   {'name': '死掉的', 'is_alive': False}],
                       'end_turn_will_kill_player': True},
            'agent_view': {'run': {'deck': [{'line': '打击*5 [1费]：造成6点伤害。'}, {'line': '[gold]痛击[/gold] [2费]：…'}]}}}
        card = self.g.brief()
        text = json.dumps(card, ensure_ascii=False)
        for word in ['痛击 [2费]', '攻击6×2', '力量2', '燃烧之血', '打击*5', '现在直接结束回合会死']:
            self.assertIn(word, text)
        self.assertNotIn('死掉的', text)
        self.assertIn('这回合要攻击6×2', text)                  # 意图是这回合结束时出手，不是下回合
        self.assertNotIn('下回合', text)
        self.assertNotIn('[gold]', text)
        self.assertEqual(card['药水'], '没有')
        self.assertNotIn('快死了', text)
        self.g.current_state = {'screen': 'COMBAT', 'run': {'floor': 2}, 'combat': {'hand': [], 'enemies': [
            {'name': '藤蔓', 'current_hp': 2, 'max_hp': 61, 'is_alive': True, 'intents': []}]}}
        self.assertIn('快死了', json.dumps(self.g.brief(), ensure_ascii=False))   # 残血敌人标出来，别说它还活蹦乱跳
        self.g.current_state = {'screen': 'COMBAT', 'run': {'floor': 2}, 'combat': {'hand': [], 'enemies': []}}
        self.assertNotIn('手牌', self.g.brief())                # 开打瞬间还在发牌：不给空手牌
        self.g.current_state = {}
        self.assertEqual(self.g.brief(), {'画面': '还没连上游戏'})

    def test_projection_pascal_case(self):
        p = project_state({'RunId': 'x', 'Run': {'Floor': 2, 'CurrentHp': 12, 'MaxHp': 80}, 'Screen': 'SHOP'})
        self.assertEqual(p['hp'], 12)
        self.assertEqual(p['floor'], 2)

    def test_shop_event_reward(self):
        for screen in ['SHOP', 'EVENT', 'REWARD']:
            self.g.update({'screen': screen, 'run_id': 'x', 'run': {'floor': 1, 'gold': 90}})
        text = ' '.join(t.text for t in self.s.queue)
        for word in ['商店', '事件房', '奖励']:
            self.assertIn(word, text)


class GamePluginAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_multiline_sse(self):
        async def lines():
            for s in [': heartbeat\r\n', 'event: combat_started\r\n', 'data: {\n', 'data: "type":"combat_started",\n', 'data: "data":{"turn":1}}\n', '\n']:
                yield s.encode()
        events = [e async for e in sse_frames(lines())]
        self.assertEqual(events[0][1]['data']['turn'], 1)

    async def test_readonly_allowlist(self):
        reader = GameReader(None, 'http://127.0.0.1:8080', None, None, {})
        for path in ['/action', '/session/control', '/strategy', '/mcp/control']:
            with self.assertRaises(ValueError):
                await reader.get(path)

    async def test_modconfig_tolerates_hand_edited_shapes(self):

        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'runtime') as tmp:
            settings = Path(tmp) / 'settings.json'
            settings.write_text(json.dumps({'endpoints': {'bad': True}, 'models': 'nope'}),
                                encoding='utf-8')
            with patch.object(modconfig, 'settings_path', return_value=settings), \
                 patch.object(modconfig, 'game_running', return_value=False):
                info = modconfig.read()
                self.assertTrue(info['ok'])
                self.assertIsInstance(info['endpoint'], dict)
                written = modconfig.write({'baseUrl': 'https://api.deepseek.com/v1', 'model': 'deepseek-chat'})
                self.assertTrue(written['ok'], written)
                saved = json.loads(settings.read_text(encoding='utf-8'))
                self.assertEqual(saved['endpoints'][0]['baseUrl'], 'https://api.deepseek.com/v1')
                self.assertEqual(saved['models'][0]['model'], 'deepseek-chat')

    async def test_jev_preset_leaves_the_planning_model_alone(self):
        """执行层预设只改 jev*，规划模型必须原样保留。"""
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'runtime') as tmp:
            settings = Path(tmp) / 'settings.json'
            settings.write_text(json.dumps({
                'endpoints': [{'id': 'default', 'name': 'DeepSeek', 'baseUrl': 'https://api.deepseek.com/v1',
                               'apiKey': 'sk-planning', 'enabled': True}],
                'models': [{'id': 'default-model', 'endpointId': 'default', 'model': 'deepseek-chat'}],
                'conversationModelId': 'default-model', 'playModelId': 'default-model',
                'jevBaseUrl': 'https://api.typesafe.ai', 'jevApiKey': 'sk-jev',
                'jevModel': 'jev-latest', 'jevProtocol': 'systemone',
            }), encoding='utf-8')
            with patch.object(modconfig, 'settings_path', return_value=settings), \
                 patch.object(modconfig, 'game_running', return_value=False):
                written = modconfig.write({'jevPreset': 'local'})
                self.assertTrue(written['ok'], written)
                saved = json.loads(settings.read_text(encoding='utf-8'))

            self.assertEqual(saved['jevBaseUrl'], modconfig.LOCAL_LAYA_BASE)
            self.assertEqual(saved['jevModel'], modconfig.LOCAL_LAYA_MODEL)
            self.assertEqual(saved['jevProtocol'], 'systemone')
            self.assertEqual(saved['jevApiKey'], '')
            # 规划/对话模型完全没被这条路径碰到。
            self.assertEqual(saved['endpoints'][0]['apiKey'], 'sk-planning')
            self.assertEqual(saved['models'][0]['model'], 'deepseek-chat')
            self.assertEqual(saved['playModelId'], 'default-model')

    async def test_jev_write_rejects_bad_protocol_and_clamps_threshold(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'runtime') as tmp:
            settings = Path(tmp) / 'settings.json'
            settings.write_text(json.dumps({'endpoints': [], 'models': []}), encoding='utf-8')
            with patch.object(modconfig, 'settings_path', return_value=settings), \
                 patch.object(modconfig, 'game_running', return_value=False):
                bad = modconfig.write({'jevProtocol': 'grpc'})
                self.assertFalse(bad['ok'])
                self.assertIn('systemone', bad['message'])

                clamped = modconfig.write({'jevConfidenceThreshold': 7, 'dualLayerSoloEnabled': True})
                self.assertTrue(clamped['ok'], clamped)
                saved = json.loads(settings.read_text(encoding='utf-8'))
                info = modconfig.read()
            self.assertEqual(saved['jevConfidenceThreshold'], 1.0)
            self.assertTrue(saved['dualLayerSoloEnabled'])
            # 没传的开关保持原值（这里是缺失 = 关），不是被这条路径顺手写成 true。
            self.assertFalse(info['jev']['dualLayerCoop'])
            self.assertEqual(info['jev']['dualLayerMode'], 'solo')




class GamePluginLoaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_installed_game_plugin_exposes_kinds_and_adapter(self):
        source_root = Path(__file__).resolve().parents[2] / 'plugins' / 'builtin'
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'runtime') as tmp:
            root = Path(tmp) / 'plugins'
            builtin = root / 'builtin'
            installed = root / 'installed'
            builtin.mkdir(parents=True)
            installed.mkdir(parents=True)
            shutil.copytree(source_root / 'game-sts2', builtin / 'game-sts2')
            (root / 'catalog.json').write_text(
                json.dumps({'plugins': [{'id': 'game-sts2', 'builtin': True}]}), encoding='utf-8')
            patches = {
                'PLUGINS': root, 'BUILTIN': builtin, 'INSTALLED': installed,
                'CATALOG': root / 'catalog.json', 'REMOTE': root / 'remote_catalog.json',
                'STATE': root / 'state.json',
            }
            with patch.multiple(plugin_market, **patches):
                self.assertTrue(plugin_market.install('game-sts2')['ok'])
                config = load_config()
                hub = Hub('test', 'offline', config['audio'])
                manager = PluginManager(Scheduler(config['brain']), hub).load()
                kinds = manager.game_kinds()
                self.assertEqual(kinds['sts2']['name'], '杀戮尖塔 2')
                self.assertEqual(kinds['sts2']['defaultBaseUrl'], 'http://127.0.0.1:8080')
                self.assertIn('mod', kinds['sts2']['capabilities'])
                ctx = GameContext(plugin=manager, config=config['game'], session=None, base_url='',
                                  hub=hub, scheduler=manager.scheduler, safety=Safety(),
                                  guidance=None, life=None)
                adapter = manager.create_game('sts2', ctx)
                self.assertIsNotNone(adapter)
                topics = adapter.create_topics()
                self.assertTrue(callable(topics.brief))
                self.assertEqual(adapter.capabilities, ('mod',))

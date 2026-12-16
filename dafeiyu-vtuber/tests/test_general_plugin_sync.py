"""General plugin sync contract using only temporary installed fixtures."""
from datetime import datetime
import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from host import plugin_market
from host.plugins import PluginManager
from host.scheduler import Scheduler


SOURCE_ROOT = Path(__file__).resolve().parents[2] / "plugins" / "builtin"


class FixtureHub:
    def __init__(self):
        self.status = {"fixture_private_status": "not exposed to speak-only plugins"}


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


class GeneralPluginSyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "plugins"
        self.installed = self.root / "installed"
        self.builtin = self.root / "builtin"
        self.installed.mkdir(parents=True)
        self.builtin.mkdir(parents=True)
        for plugin_id in ("hourly-chime", "keyword-checkin", "persona-deepsea", "persona-tsundere"):
            shutil.copytree(SOURCE_ROOT / plugin_id, self.installed / plugin_id)
        self.state = self.root / "state.json"
        self.state.write_text(json.dumps({
            "hourly-chime": True,
            "keyword-checkin": True,
            "persona-deepsea": True,
            "persona-tsundere": True,
        }), encoding="utf-8")
        self.catalog = self.root / "catalog.json"
        self.catalog.write_text(json.dumps({"plugins": []}), encoding="utf-8")
        self.patches = patch.multiple(
            plugin_market,
            PLUGINS=self.root,
            INSTALLED=self.installed,
            BUILTIN=self.builtin,
            STATE=self.state,
            CATALOG=self.catalog,
            REMOTE=self.root / "remote_catalog.json",
        )
        self.patches.start()
        self.addCleanup(self.patches.stop)
        self.clock = Clock()
        self.scheduler = Scheduler({
            "dedupe_seconds": 60,
            "queue_size": 32,
            "topic_ttl_seconds": 30,
            "min_gap_seconds": 0,
            "requests_per_minute": 100,
            "requests_per_hour": 100,
            "chat_reply_all": False,
            "chat_replies_per_minute": 100,
            "game_lines_per_minute": 100,
        }, self.clock)
        self.hub = FixtureHub()
        self.manager = PluginManager(scheduler=self.scheduler, hub=self.hub,
                                     memory=SimpleNamespace(private="not exposed")).load()
        keyword = self._plugin("keyword-checkin")["hooks"]["on_danmaku"]
        # Patch only this temporary plugin's time module, not asyncio's clock.
        self.enterContext(patch.dict(keyword.__globals__, time=SimpleNamespace(monotonic=self.clock)))

    def _plugin(self, plugin_id):
        return next(item for item in self.manager.plugins if item["id"] == plugin_id)

    async def test_manager_loads_synced_general_and_persona_manifests(self):
        self.assertEqual(
            {item["id"] for item in self.manager.plugins},
            {"hourly-chime", "keyword-checkin"},
        )
        self.assertEqual(len(self.manager.personas), 2)
        for plugin_id in ("hourly-chime", "keyword-checkin"):
            manifest = json.loads((self.installed / plugin_id / "plugin.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["version"], "1.0.6")
            self.assertEqual(manifest["apiVersion"], 1)
            self.assertEqual(manifest["permissions"], ["speak"])
            self.assertEqual(manifest["license"], "MIT")
        for plugin_id in ("persona-deepsea", "persona-tsundere"):
            manifest = json.loads((self.installed / plugin_id / "plugin.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["version"], "1.0.5")
            self.assertEqual(manifest["apiVersion"], 1)
            self.assertEqual(manifest["license"], "MIT")

    async def test_keyword_cooldown_and_message_dedup_are_real_scheduler_behavior(self):
        await self.manager.on_danmaku({"uid": "u1", "name": "Alice", "id": "m1", "text": "打卡"})
        self.assertEqual(len(self.scheduler.queue), 1)
        first = self.scheduler.queue[0]
        self.assertEqual(first.kind, "chat")
        self.assertEqual(first.reply_uid, "u1")
        self.assertEqual(first.reply_names, ("Alice",))

        await self.manager.on_danmaku({"uid": "u1", "name": "Renamed", "id": "m2", "text": "签到"})
        await self.manager.on_danmaku({"uid": "u2", "name": "Bob", "id": "m1", "text": "报到"})
        self.assertEqual(len(self.scheduler.queue), 1)

        # The rejected user/message combinations above must not reserve m2/u2.
        self.scheduler.queue.clear()
        await self.manager.on_danmaku({"uid": "u2", "name": "Bob", "id": "m2", "text": "来了"})
        self.assertEqual(len(self.scheduler.queue), 1)
        self.assertEqual(self.scheduler.queue[0].reply_uid, "u2")

    async def test_rejected_offer_does_not_consume_keyword_caches(self):
        # Reject for a genuine capacity reason, then retry with a new scheduler key.
        self.scheduler.c["queue_size"] = 1
        self.scheduler.offer("reserved", kind="chat", priority=1,
                             key="reserved", reply_uid="reserved-user")
        event = {"uid": "retry", "name": "Retry", "text": "打卡"}
        await self.manager.on_danmaku(event)
        self.assertEqual([topic.text for topic in self.scheduler.queue], ["reserved"])
        self.scheduler.queue.clear()
        await self.manager.on_danmaku(event)
        self.assertEqual(len(self.scheduler.queue), 1)
        self.assertEqual(self.scheduler.queue[0].reply_uid, "retry")
        self.scheduler.queue.clear()
        await self.manager.on_danmaku({**event, "id": "later"})
        self.assertEqual(self.scheduler.queue, [])

    async def test_raising_offer_is_isolated_and_retry_can_enqueue(self):
        # The host intentionally catches hook exceptions; verify real recovery.
        with patch.object(self.scheduler, "offer", side_effect=RuntimeError("private-fixture-token")):
            with self.assertLogs("host.plugins", level="WARNING") as logs:
                await self.manager.on_danmaku({"uid": "raise", "name": "Raise", "id": "r2", "text": "打卡"})
        states = {row["id"]: row for row in self.manager.snapshot()["items"]}
        self.assertEqual(states["keyword-checkin"]["status"], "failed")
        self.assertNotIn("private-fixture-token", "".join(logs.output))
        self.assertNotIn("private-fixture-token", json.dumps(states))
        self.assertEqual(self.scheduler.queue, [])
        await self.manager.on_danmaku({"uid": "raise", "name": "Raise", "id": "r2", "text": "打卡"})
        self.assertEqual(len(self.scheduler.queue), 1)
        self.scheduler.queue.clear()
        await self.manager.on_danmaku({"uid": "raise", "name": "Renamed", "id": "r3", "text": "打卡"})
        self.assertEqual(self.scheduler.queue, [])

    def test_general_plugins_keep_explicit_speak_only_capabilities(self):
        for plugin_id in ("hourly-chime", "keyword-checkin"):
            with self.subTest(plugin_id=plugin_id):
                ctx = self._plugin(plugin_id)["ctx"]
                self.assertTrue(ctx.restricted)
                self.assertEqual(ctx.status, {})
                self.assertIsNone(ctx.memory)
                self.assertIsNone(ctx.scheduler)
                self.assertIsNone(ctx.hub)
                self.assertTrue(ctx.offer("fixture", key=f"capability:{plugin_id}"))
        self.assertEqual(len(self.scheduler.queue), 2)
        self.assertEqual(self.hub.status["fixture_private_status"],
                         "not exposed to speak-only plugins")

    async def test_keyword_cooldown_expires_at_sixty_monotonic_seconds(self):
        await self.manager.on_danmaku(
            {"uid": "clock", "name": "Clock", "id": "c1", "text": "打卡"}
        )
        self.scheduler.queue.clear()
        self.clock.now += 59.999
        await self.manager.on_danmaku(
            {"uid": "clock", "name": "Renamed", "id": "c2", "text": "签到"}
        )
        self.assertEqual(self.scheduler.queue, [])
        self.clock.now = 160.0
        await self.manager.on_danmaku(
            {"uid": "clock", "name": "Renamed", "id": "c2", "text": "签到"}
        )
        self.assertEqual(len(self.scheduler.queue), 1)

    async def test_message_id_expires_at_three_hundred_seconds(self):
        await self.manager.on_danmaku(
            {"uid": "first", "name": "First", "id": "shared", "text": "打卡"}
        )
        self.scheduler.queue.clear()
        self.clock.now = 399.999
        await self.manager.on_danmaku(
            {"uid": "second", "name": "Second", "id": "shared", "text": "打卡"}
        )
        self.assertEqual(self.scheduler.queue, [])
        self.clock.now = 400.0
        await self.manager.on_danmaku(
            {"uid": "second", "name": "Second", "id": "shared", "text": "打卡"}
        )
        self.assertEqual(len(self.scheduler.queue), 1)
        self.assertEqual(self.scheduler.queue[0].reply_uid, "second")

    async def test_missing_uid_uses_name_and_zero_uid_is_preserved(self):
        await self.manager.on_danmaku({"name": "Fallback", "text": "打卡"})
        await self.manager.on_danmaku({"name": "Fallback", "text": "签到"})
        await self.manager.on_danmaku({"name": "Other", "text": "来了"})
        await self.manager.on_danmaku({"uid": 0, "name": "Zero", "text": "报到"})
        await self.manager.on_danmaku({"uid": 0, "name": "Renamed", "text": "打卡"})
        self.assertEqual(len(self.scheduler.queue), 3)
        self.assertEqual(self.scheduler.queue[-1].reply_uid, "0")

    async def test_missing_message_id_gets_a_fresh_key_after_cooldown(self):
        event = {"uid": "no-id", "name": "NoId", "text": "打卡"}
        await self.manager.on_danmaku(event)
        first_key = self.scheduler.queue[0].key
        self.scheduler.queue.clear()
        self.clock.now += 60
        await self.manager.on_danmaku(event)
        self.assertEqual(len(self.scheduler.queue), 1)
        self.assertNotEqual(self.scheduler.queue[0].key, first_key)

    async def test_keyword_caches_evict_oldest_entries_at_the_limit(self):
        hook = self._plugin("keyword-checkin")["hooks"]["on_danmaku"]
        with patch.dict(hook.__globals__, MAX_USERS=3, MAX_MESSAGE_IDS=3):
            for index in range(10):
                await self.manager.on_danmaku(
                    {"uid": str(index), "name": str(index), "id": f"m{index}", "text": "打卡"}
                )
            self.assertEqual(len(self.scheduler.queue), 10)
            self.scheduler.queue.clear()
            # A different user can reuse the evicted message id; a retained id cannot.
            await self.manager.on_danmaku(
                {"uid": "new", "name": "New", "id": "m0", "text": "打卡"}
            )
            await self.manager.on_danmaku(
                {"uid": "other", "name": "Other", "id": "m9", "text": "打卡"}
            )
            # User 0 was evicted independently of message-id eviction.
            await self.manager.on_danmaku(
                {"uid": "0", "name": "Zero", "id": "fresh", "text": "打卡"}
            )
            await self.manager.on_danmaku(
                {"uid": "9", "name": "Nine", "id": "also-fresh", "text": "打卡"}
            )
            self.assertEqual(len(self.scheduler.queue), 2)
            self.assertEqual(len(hook.__globals__["_users"]), 3)
            self.assertEqual(len(hook.__globals__["_messages"]), 3)

    async def test_hourly_plugin_deduplicates_same_hour(self):
        now = datetime(2026, 12, 1, 10, 0)
        await self.manager.on_tick(now)
        await self.manager.on_tick(now)
        topics = [topic for topic in self.scheduler.queue if topic.key.startswith("hourly:")]
        self.assertEqual(len(topics), 1)
        self.assertIn("10点整", topics[0].text)


if __name__ == "__main__":
    unittest.main()

"""Disabled or invalid game packages cannot execute through launcher Mod tools."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from host import plugin_market
from test_launcher_lifecycle import load_launcher

launcher = load_launcher()


class ModConfigGuardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.installed = self.root / 'installed'
        self.builtin = self.root / 'builtin'
        self.marker = self.root / 'executed'
        for target, values in (
            (plugin_market, dict(PLUGINS=self.root, INSTALLED=self.installed,
                                 BUILTIN=self.builtin, STATE=self.root / 'state.json')),
            (launcher, dict(plugin_market=plugin_market)),
        ):
            context = patch.multiple(target, **values)
            context.start()
            self.addCleanup(context.stop)
        self.api = launcher.Api()

    def package(self, root, **metadata):
        folder = root / 'game-sts2'
        folder.mkdir(parents=True)
        manifest = {'id': 'game-sts2', 'type': 'game', 'entry': 'plugin.py',
                    'game': {'kind': 'sts2'}, 'apiVersion': 1, **metadata}
        (folder / 'plugin.json').write_text(json.dumps(manifest), encoding='utf-8')
        (folder / 'plugin.py').write_text('# factory is not needed for file tools', encoding='utf-8')
        (folder / 'modconfig.py').write_text(
            'from pathlib import Path\nPath(' + repr(str(self.marker)) + ').write_text("ran")\n'
            'def read():\n    return {"ok": True}\n', encoding='utf-8')
        return folder

    def test_disabled_installed_package_blocks_builtin_fallback_before_import(self):
        self.package(self.installed)
        self.package(self.builtin)
        plugin_market._write_json(plugin_market.STATE, {'game-sts2': False})
        result = self.api.get_mod_config()
        self.assertFalse(result['ok'])
        self.assertFalse(self.marker.exists())

    def test_invalid_or_incompatible_installed_package_never_executes(self):
        for name, metadata in (
            ('api', {'apiVersion': 99}), ('kind', {'game': {'kind': 'wrong'}}),
            ('type', {'type': 'persona', 'file': 'plugin.py'}),
        ):
            with self.subTest(name=name):
                if (self.installed / 'game-sts2').exists():
                    import shutil
                    shutil.rmtree(self.installed / 'game-sts2')
                self.package(self.installed, **metadata)
                plugin_market._write_json(plugin_market.STATE, {'game-sts2': True})
                self.assertIsNone(self.api._modconfig_module())
                self.assertFalse(self.marker.exists())

    def test_enabled_game_package_still_supports_offline_tools(self):
        self.package(self.installed)
        plugin_market._write_json(plugin_market.STATE, {'game-sts2': True})
        self.assertTrue(self.api.get_mod_config()['ok'])
        self.assertTrue(self.marker.exists())


if __name__ == '__main__':
    unittest.main()

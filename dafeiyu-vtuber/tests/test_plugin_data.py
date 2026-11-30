"""Declarative launcher plugins never evaluate code or accept executable actions."""
import importlib
import json
from pathlib import Path
import tempfile
import unittest


class PluginDataTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec('host.plugin_data'),
                             'declarative plugin validator is not implemented')
        self.data = importlib.import_module('host.plugin_data')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def payload(self, kind, value):
        path = self.root / (kind + '.json')
        path.write_text(json.dumps(value), encoding='utf-8')
        return self.data.read_payload(self.root, {'type': kind, 'file': path.name})

    def test_theme_overrides_preserve_default_tokens(self):
        theme = self.payload('theme', {'schema': 1, 'tokens': {'accent': '#245BB9'}})
        self.assertEqual(theme['tokens']['accent'], '#245bb9')
        self.assertEqual(theme['tokens']['surface'], '#ffffff')
        self.assertEqual(theme['tokens']['text'], '#14161a')

    def test_theme_rejects_css_urls_unknown_tokens_and_non_hex_colors(self):
        for tokens in ({'accent': 'url(https://example.com/a)'},
                       {'accent': '#fff'}, {'accent': 'red'},
                       {'accent': '#ffffff; display:none'},
                       {'font': '#112233'}, {'accent': 123},
                       {'accent': '#12345678'}):
            with self.subTest(tokens=tokens), self.assertRaises(ValueError):
                self.payload('theme', {'schema': 1, 'tokens': tokens})

    def test_theme_rejects_unreadable_foreground(self):
        with self.assertRaises(ValueError):
            self.payload('theme', {'schema': 1, 'tokens': {'text': '#ffffff'}})

    def test_theme_rejects_unknown_top_level_fields_and_boolean_schema(self):
        for value in ({'schema': True, 'tokens': {}},
                      {'schema': 1, 'tokens': {}, 'css': 'body{}'},
                      {'schema': 1, 'tokens': []}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.payload('theme', value)

    def test_startup_normalizes_only_existing_host_actions(self):
        self.assertEqual(self.payload('startup', {'schema': 1, 'hostMode': 'preview',
                                                 'openPreview': True}),
                         {'schema': 1, 'hostMode': 'preview',
                          'openObs': False, 'openPreview': True})
        self.assertEqual(self.payload('startup', {'schema': 1, 'openObs': True}),
                         {'schema': 1, 'hostMode': 'none',
                          'openObs': True, 'openPreview': False})

    def test_startup_rejects_executable_fields_and_unknown_actions(self):
        for field in ('command', 'args', 'shell', 'script', 'cwd', 'env',
                      'executable', 'url', 'autoStart'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.payload('startup', {'schema': 1, 'hostMode': 'live', field: 'x'})
        for value in ({'schema': 1}, {'schema': 1, 'hostMode': 'debug'},
                      {'schema': 1, 'hostMode': 'live', 'openObs': 1},
                      {'schema': 1, 'hostMode': 'live', 'openPreview': 'false'},
                      {'schema': True, 'hostMode': 'live'}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.payload('startup', value)

    def test_data_manifest_rejects_python_entry_dependencies_and_permissions(self):
        (self.root / 'theme.json').write_text('{"schema":1,"tokens":{}}', encoding='utf-8')
        for extra in ({'entry': 'run.py'}, {'requirements': ['requests']},
                      {'permissions': ['speak']}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.data.read_payload(self.root, {'type': 'theme', 'file': 'theme.json', **extra})

    def test_payload_rejects_duplicate_keys_oversize_and_non_object(self):
        path = self.root / 'theme.json'
        for raw in ('{"schema":1,"schema":2,"tokens":{}}',
                    '{"schema":1,"tokens":{"accent":"#123456","accent":"#234567"}}',
                    '[]', 'x' * 32769):
            with self.subTest(raw=raw[:70]):
                path.write_text(raw, encoding='utf-8')
                with self.assertRaises(ValueError):
                    self.data.read_payload(self.root, {'type': 'theme', 'file': path.name})

    def test_payload_rejects_paths_outside_plugin_and_wrong_extension(self):
        for file in ('../outside.json', '/outside.json', 'C:/outside.json',
                     'nested/../../outside.json', 'theme.py', ''):
            with self.subTest(file=file), self.assertRaises(ValueError):
                self.data.read_payload(self.root, {'type': 'theme', 'file': file})

    def test_payload_reports_missing_files_and_invalid_utf8_as_validation_errors(self):
        manifest = {'type': 'theme', 'file': 'theme.json'}
        with self.assertRaises(ValueError):
            self.data.read_payload(self.root, manifest)
        (self.root / 'theme.json').write_bytes(b'\xff\xfe')
        with self.assertRaises(ValueError):
            self.data.read_payload(self.root, manifest)


if __name__ == '__main__':
    unittest.main()

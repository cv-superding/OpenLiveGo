"""Endpoint identities and key isolation; all credentials and files are test-only."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

from host import config, endpoints, envconfig


FIRST_ID = '22710f45-a448-48ad-a82b-f1222fe39207'
SECOND_ID = '994ef45f-b922-4928-a694-02d9b5f86701'
FIRST = {
    'id': FIRST_ID, 'name': 'first', 'baseUrl': 'https://gateway.example.test/v1',
    'apiKey': 'fake-first-secret-1234', 'model': 'chat-one',
}
SECOND = {
    'id': SECOND_ID, 'name': 'second', 'baseUrl': 'https://gateway.example.test/v1',
    'apiKey': 'fake-second-secret-5678', 'model': 'chat-two',
}


class EndpointIdentityTests(unittest.TestCase):
    def test_existing_identity_survives_parse_and_dump(self):
        parsed = endpoints.parse({endpoints.KEY: json.dumps([FIRST])})
        self.assertEqual(parsed[0].get('id'), FIRST_ID)
        saved = json.loads(endpoints.dump(parsed))
        self.assertEqual(saved[0].get('id'), FIRST_ID)
        self.assertEqual(saved[0]['apiKey'], FIRST['apiKey'])

    def test_legacy_ids_are_deterministic_uuids_distinct_by_original_position(self):
        legacy = {k: v for k, v in FIRST.items() if k != 'id'}
        raw = {endpoints.KEY: json.dumps([legacy, legacy])}
        first = endpoints.parse(raw)
        again = endpoints.parse(raw)
        ids = [item.get('id') for item in first]
        self.assertTrue(all(isinstance(value, str) and value for value in ids))
        self.assertEqual(ids, [item['id'] for item in again])
        self.assertEqual(len(set(ids)), 2)
        for value in ids:
            self.assertEqual(str(uuid.UUID(value)), value)
        canonical = endpoints.parse({endpoints.KEY: json.dumps(
            [dict(reversed(list(legacy.items())))] * 2, indent=2)})
        self.assertEqual(ids, [item['id'] for item in canonical])
        shifted = endpoints.parse({endpoints.KEY: json.dumps([None, legacy])})
        self.assertEqual(shifted[0]['id'], ids[1])
        changed = endpoints.parse({endpoints.KEY: json.dumps([{**legacy, 'name': 'changed'}])})
        self.assertNotEqual(changed[0]['id'], ids[0])

    def test_generated_legacy_identity_survives_dump_and_reordering(self):
        legacy = [{k: v for k, v in item.items() if k != 'id'} for item in (FIRST, SECOND)]
        parsed = endpoints.parse({endpoints.KEY: json.dumps(legacy)})
        self.assertTrue(all(item.get('id') for item in parsed))
        reread = endpoints.parse({endpoints.KEY: endpoints.dump(list(reversed(parsed)))})
        self.assertEqual([item['id'] for item in reread], [item['id'] for item in reversed(parsed)])
        self.assertEqual([item['apiKey'] for item in reread], [SECOND['apiKey'], FIRST['apiKey']])

    def test_mask_exposes_identity_not_api_key_including_short_keys(self):
        masked = endpoints.mask([FIRST, {**SECOND, 'apiKey': 'tiny'}])
        self.assertEqual([item.get('id') for item in masked], [FIRST_ID, SECOND_ID])
        self.assertTrue(masked[0]['apiKeySet'])
        self.assertEqual(masked[0]['apiKeyTail'], '…1234')
        self.assertEqual(masked[1]['apiKeyTail'], '已设置')
        for item in masked:
            self.assertNotIn('apiKey', item)
        serialized = json.dumps(masked)
        self.assertNotIn(FIRST['apiKey'], serialized)
        self.assertNotIn('tiny', serialized)

    def test_single_legacy_group_has_stable_identity_and_json_takes_precedence(self):
        legacy = {
            'DEEPSEEK_HOST_API_KEY': 'fake-legacy-secret-9012',
            'DEEPSEEK_BASE_URL': 'http://localhost:11434/v1/',
            'DEEPSEEK_HOST_MODEL': 'local-chat',
        }
        parsed = endpoints.parse(legacy)
        self.assertTrue(parsed[0].get('id'))
        self.assertEqual(str(uuid.UUID(parsed[0]['id'])), parsed[0]['id'])
        for value in ('', 'not-json', '{}', '[]', '[null]'):
            with self.subTest(value=value):
                self.assertEqual(endpoints.parse({**legacy, endpoints.KEY: value}), parsed)
        preferred = endpoints.parse({**legacy, endpoints.KEY: json.dumps([FIRST])})
        self.assertEqual(preferred, [FIRST])

    def test_masked_keys_are_not_usable_persisted_endpoints(self):
        for key in ('…1234', '...1234'):
            with self.subTest(key=key):
                self.assertEqual(endpoints.parse({endpoints.KEY: json.dumps([{**FIRST, 'apiKey': key}])}), [])


class EndpointWriteTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.target = Path(self.folder.name) / '.env'
        self.target.write_text('# preserve comment\nEDGE_TTS_VOICE=test-voice\n', encoding='utf-8')
        self.patcher = patch.object(envconfig, 'ENV_PATH', self.target)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def seed(self, items=None, legacy=False):
        text = '# preserve comment\nEDGE_TTS_VOICE=test-voice\n'
        if items is not None:
            text += endpoints.KEY + '=' + json.dumps(items, ensure_ascii=False) + '\n'
        if legacy:
            text += ('DEEPSEEK_HOST_API_KEY=fake-legacy-secret-9012\n'
                     'DEEPSEEK_BASE_URL=https://legacy.example.test/v1\n'
                     'DEEPSEEK_HOST_MODEL=legacy-chat\n')
        self.target.write_text(text, encoding='utf-8')

    def saved(self):
        return json.loads(envconfig._parse()[endpoints.KEY])

    def assert_rejected_without_changes(self, incoming):
        before = self.target.read_bytes()
        result = envconfig.write({'endpoints': incoming, 'EDGE_TTS_VOICE': 'must-not-save'})
        self.assertFalse(result['ok'], result)
        self.assertEqual(self.target.read_bytes(), before)
        self.assertNotIn(FIRST['apiKey'], json.dumps(result))
        self.assertNotIn(SECOND['apiKey'], json.dumps(result))

    def test_read_legacy_json_then_edit_persists_generated_id(self):
        self.seed([{k: v for k, v in FIRST.items() if k != 'id'}])
        view = envconfig.read()['endpoints'][0]
        self.assertTrue(view.get('id'))
        self.assertNotIn(FIRST['apiKey'], json.dumps(envconfig.read()))
        view.update(name='renamed', model='new-model', apiKey='')
        result = envconfig.write({'endpoints': [view]})
        self.assertTrue(result['ok'], result)
        saved = self.saved()[0]
        self.assertEqual(saved['id'], view['id'])
        self.assertEqual(saved['apiKey'], FIRST['apiKey'])
        self.assertEqual(saved['model'], 'new-model')
        self.assertEqual(envconfig.read()['endpoints'][0]['id'], view['id'])

    def test_rename_model_change_reorder_same_base_keep_each_own_key(self):
        self.seed([FIRST, SECOND])
        incoming = [
            {**SECOND, 'name': 'renamed-second', 'model': 'changed-second', 'apiKey': '…5678'},
            {**FIRST, 'name': 'renamed-first', 'model': 'changed-first', 'apiKey': ''},
        ]
        result = envconfig.write({'endpoints': incoming})
        self.assertTrue(result['ok'], result)
        saved = self.saved()
        self.assertEqual([item['apiKey'] for item in saved], [SECOND['apiKey'], FIRST['apiKey']])
        self.assertEqual([item['id'] for item in saved], [SECOND_ID, FIRST_ID])
        self.assertEqual([item['model'] for item in saved], ['changed-second', 'changed-first'])

    def test_identical_base_model_and_name_do_not_alias_secrets(self):
        second = {**FIRST, 'id': SECOND_ID, 'apiKey': SECOND['apiKey']}
        self.seed([FIRST, second])
        incoming = endpoints.mask([second, FIRST])
        result = envconfig.write({'endpoints': incoming})
        self.assertTrue(result['ok'], result)
        self.assertEqual([item['apiKey'] for item in self.saved()], [SECOND['apiKey'], FIRST['apiKey']])

    def test_id_is_only_key_inheritance_source_even_when_all_editable_fields_change(self):
        self.seed([FIRST, SECOND])
        result = envconfig.write({'endpoints': [{
            'id': FIRST_ID, 'name': 'new-name', 'model': 'new-model',
            'baseUrl': 'https://moved.example.test/v2',
        }]})
        self.assertTrue(result['ok'], result)
        self.assertEqual(self.saved()[0]['apiKey'], FIRST['apiKey'])
        self.assertEqual(self.saved()[0]['id'], FIRST_ID)

    def test_blank_omitted_and_ellipsis_keys_inherit_only_matching_id(self):
        self.seed([FIRST, SECOND])
        for key in (None, '', '  ', '…1234', '...1234'):
            with self.subTest(key=key):
                item = {k: v for k, v in FIRST.items() if k != 'apiKey'}
                if key is not None:
                    item['apiKey'] = key
                result = envconfig.write({'endpoints': [item]})
                self.assertTrue(result['ok'], result)
                self.assertEqual(self.saved()[0]['apiKey'], FIRST['apiKey'])

    def test_new_or_unknown_identity_cannot_borrow_by_base_model_or_name(self):
        self.seed([FIRST, SECOND])
        candidates = [
            {k: v for k, v in FIRST.items() if k not in ('id', 'apiKey')},
            {'name': 'new', 'baseUrl': FIRST['baseUrl'], 'model': 'new-model'},
            {'name': 'new', 'baseUrl': 'https://other.example.test', 'model': FIRST['model']},
            {'name': FIRST['name'], 'baseUrl': 'https://other.example.test', 'model': 'new-model'},
            {**FIRST, 'id': 'unknown-id', 'apiKey': ''},
            {**FIRST, 'id': '', 'apiKey': '…1234'},
            {**FIRST, 'id': None, 'apiKey': '...1234'},
        ]
        for item in candidates:
            with self.subTest(item=item):
                self.assert_rejected_without_changes([item])

    def test_new_endpoint_gets_persisted_uuid_and_requires_its_own_key(self):
        self.seed([FIRST])
        new = {k: v for k, v in SECOND.items() if k != 'id'}
        result = envconfig.write({'endpoints': [endpoints.mask([FIRST])[0], new]})
        self.assertTrue(result['ok'], result)
        saved = self.saved()
        self.assertEqual(saved[0]['id'], FIRST_ID)
        generated = saved[1].get('id')
        self.assertTrue(generated)
        self.assertEqual(str(uuid.UUID(generated)), generated)
        self.assertNotEqual(generated, FIRST_ID)
        self.assertEqual(saved[1]['apiKey'], SECOND['apiKey'])
        result = envconfig.write({'endpoints': list(reversed(envconfig.read()['endpoints']))})
        self.assertTrue(result['ok'], result)
        self.assertEqual(self.saved()[0]['id'], generated)
        self.assertEqual(self.saved()[0]['apiKey'], SECOND['apiKey'])
        self.assertIn('# preserve comment', self.target.read_text(encoding='utf-8'))
        self.assertEqual(envconfig._parse()['EDGE_TTS_VOICE'], 'test-voice')
        self.assertTrue(self.target.with_name('.env.bak').is_file())
        self.assertFalse(self.target.with_name('.env.tmp').exists())

    def test_explicit_key_rotation_keeps_existing_identity(self):
        self.seed([FIRST, SECOND])
        result = envconfig.write({'endpoints': [{**FIRST, 'apiKey': 'fake-rotated-secret-9999'}]})
        self.assertTrue(result['ok'], result)
        self.assertEqual(self.saved()[0]['id'], FIRST_ID)
        self.assertEqual(self.saved()[0]['apiKey'], 'fake-rotated-secret-9999')

    def test_duplicate_id_or_malformed_list_rejects_entire_write(self):
        self.seed([FIRST, SECOND])
        for incoming in ([FIRST, {**SECOND, 'id': FIRST_ID}], [FIRST, None],
                         [FIRST, {**SECOND, 'model': ''}], 'not-a-list', None):
            with self.subTest(incoming=incoming):
                self.assert_rejected_without_changes(incoming)

    def test_duplicate_ids_in_stored_data_cannot_choose_another_endpoints_key(self):
        self.seed([FIRST, {**SECOND, 'id': FIRST_ID}])
        self.assert_rejected_without_changes([endpoints.mask([FIRST])[0]])

    def test_legacy_single_group_can_only_migrate_using_its_read_identity(self):
        self.seed(legacy=True)
        view = envconfig.read()['endpoints'][0]
        self.assertTrue(view.get('id'))
        no_id = {k: v for k, v in view.items() if k != 'id'}
        self.assert_rejected_without_changes([no_id])
        view.update(name='renamed-legacy', model='changed-legacy')
        result = envconfig.write({'endpoints': [view]})
        self.assertTrue(result['ok'], result)
        self.assertEqual(self.saved()[0]['id'], view['id'])
        self.assertEqual(self.saved()[0]['apiKey'], 'fake-legacy-secret-9012')
        self.assertEqual(endpoints.parse(envconfig._parse())[0]['model'], 'changed-legacy')

    def test_serialized_endpoint_updates_also_persist_ids_and_cannot_borrow_keys(self):
        self.seed([FIRST])
        new = {k: v for k, v in SECOND.items() if k != 'id'}
        result = envconfig.write({endpoints.KEY: json.dumps([new])})
        self.assertTrue(result['ok'], result)
        self.assertTrue(self.saved()[0].get('id'))
        before = self.target.read_bytes()
        result = envconfig.write({endpoints.KEY: json.dumps([{**SECOND, 'apiKey': ''}])})
        self.assertFalse(result['ok'], result)
        self.assertEqual(self.target.read_bytes(), before)

    def test_empty_list_is_allowed_without_inventing_an_endpoint(self):
        self.seed([FIRST])
        self.assertTrue(envconfig.write({'endpoints': []})['ok'])
        self.assertEqual(self.saved(), [])
        self.assertEqual(envconfig.read()['endpoints'], [])


class EndpointConfigTests(unittest.TestCase):
    def secrets(self, items):
        return {'TTS_PROVIDER': 'edge', endpoints.KEY: json.dumps(items)}

    def test_endpoint_only_configuration_does_not_require_legacy_key(self):
        config.validate_secrets(self.secrets([FIRST, SECOND]))

    def test_unused_legacy_url_does_not_reject_valid_endpoint_configuration(self):
        config.validate_secrets({**self.secrets([FIRST]), 'DEEPSEEK_HOST_API_KEY': 'fake-legacy',
                                 'DEEPSEEK_BASE_URL': 'http://unused-public.example.test'})

    def test_each_selected_endpoint_uses_existing_base_url_policy(self):
        for base in ('https://cloud.example.test/v1', 'http://localhost:11434/v1',
                     'http://127.0.0.1:8080', 'http://[::1]:8080'):
            with self.subTest(base=base):
                config.validate_secrets(self.secrets([{**FIRST, 'baseUrl': base}]))
        for base in ('http://public.example.test', 'https://user:pass@cloud.example.test/v1',
                     'https:///missing-host'):
            with self.subTest(base=base):
                with self.assertRaises(config.ConfigError) as caught:
                    config.validate_secrets({**self.secrets([FIRST, {**SECOND, 'baseUrl': base}]),
                                             'DEEPSEEK_HOST_API_KEY': 'fake-unused-legacy'})
                self.assertNotIn(FIRST['apiKey'], str(caught.exception))
                self.assertNotIn(SECOND['apiKey'], str(caught.exception))

    def test_invalid_endpoints_without_legacy_key_still_fail(self):
        for raw in ('not-json', '[]', '[{}]', json.dumps([{**FIRST, 'apiKey': '…1234'}])):
            with self.subTest(raw=raw):
                with self.assertRaises(config.ConfigError):
                    config.validate_secrets({'TTS_PROVIDER': 'edge', endpoints.KEY: raw})

    def test_elevenlabs_requirements_are_not_skipped_for_endpoint_configuration(self):
        with self.assertRaises(config.ConfigError) as caught:
            config.validate_secrets({**self.secrets([FIRST]), 'TTS_PROVIDER': 'elevenlabs'})
        self.assertIn('ELEVENLABS_API_KEY', str(caught.exception))
        self.assertNotIn('DEEPSEEK_HOST_API_KEY', str(caught.exception))

    def test_legacy_configuration_and_offline_mode_remain_supported(self):
        config.validate_secrets({'TTS_PROVIDER': 'edge', 'DEEPSEEK_HOST_API_KEY': 'fake-legacy'})
        config.validate_secrets({}, offline=True)
        with self.assertRaises(config.ConfigError):
            config.validate_secrets({'TTS_PROVIDER': 'edge', 'DEEPSEEK_HOST_API_KEY': 'fake-legacy',
                                     'DEEPSEEK_BASE_URL': 'http://public.example.test'})

    def test_startup_file_loader_validation_and_brain_pool_consume_endpoint_list(self):
        from host.providers import Brain

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / '.env').write_text('TTS_PROVIDER=edge\n' + endpoints.KEY + '=' +
                                      json.dumps([FIRST, SECOND]) + '\n', encoding='utf-8')
            with patch.object(config, 'ROOT', root):
                secrets = config.load_secrets()
            config.validate_secrets(secrets)
            brain = Brain(None, secrets, {'brain': {'context_turns': 2}, 'persona': {}}, None)
            self.assertEqual([item['id'] for item in brain.pool.items], [FIRST_ID, SECOND_ID])
            self.assertEqual([item['apiKey'] for item in brain.pool.items],
                             [FIRST['apiKey'], SECOND['apiKey']])


if __name__ == '__main__':
    unittest.main()

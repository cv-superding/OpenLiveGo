"""Behavioral checks for host/launcher OBS layout parity and canvas containment."""

import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from host import runtime_settings


_spec = importlib.util.spec_from_file_location(
    'layout_launcher_paths', Path(__file__).resolve().parents[2] / 'launcher_paths.py')
launcher_paths = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(launcher_paths)

CANVASES = ((320, 320), (1920, 1080), (1280, 720), (1920, 1200))


def rectangle_settings(canvas, rect):
    return {
        'canvas': dict(canvas),
        'game': dict(rect),
        'danmaku': dict(rect),
        'components': {name: dict(rect) for name in ('status', 'subtitle', 'avatar', 'music')},
    }


def rectangles(layout):
    return {'game': layout['game'], 'danmaku': layout['danmaku'], **layout['components']}


class LayoutContainmentTests(unittest.TestCase):
    def assert_contained(self, layout):
        width, height = layout['canvas']['width'], layout['canvas']['height']
        for name, rect in rectangles(layout).items():
            with self.subTest(rectangle=name):
                self.assertGreaterEqual(rect['left'], 0)
                self.assertGreaterEqual(rect['top'], 0)
                self.assertGreaterEqual(rect['width'], 1)
                self.assertGreaterEqual(rect['height'], 1)
                self.assertLessEqual(rect['left'] + rect['width'], width)
                self.assertLessEqual(rect['top'] + rect['height'], height)

    def test_correct_standard_defaults_remain_unchanged_and_match_launcher(self):
        layout = runtime_settings.normalize_obs({})
        self.assertEqual(layout['components']['avatar'],
                         {'left': 1320, 'top': 360, 'width': 600, 'height': 720})
        self.assertEqual(layout, runtime_settings.DEFAULT_OBS)
        self.assertEqual(layout, launcher_paths._clean_obs({}))
        self.assertEqual(runtime_settings.DEFAULT_OBS, launcher_paths.DEFAULT_OBS)
        self.assert_contained(layout)

    def test_landscape_avatar_scales_uniformly_and_anchors_to_both_edges(self):
        cases = (
            ((1920, 1080), {'left': 1320, 'top': 360, 'width': 600, 'height': 720}),
            ((1280, 720), {'left': 880, 'top': 240, 'width': 400, 'height': 480}),
            ((1920, 1200), {'left': 1320, 'top': 480, 'width': 600, 'height': 720}),
        )
        for (width, height), expected in cases:
            with self.subTest(canvas=(width, height)):
                canvas = {'width': width, 'height': height}
                game = {'left': 0, 'top': 0, 'width': width, 'height': height}
                danmaku = {'left': 24, 'top': 300, 'width': 408, 'height': 400}
                components = runtime_settings.auto_components(canvas, game, danmaku)
                self.assertEqual(components['avatar'], expected)
                self.assertEqual(components, launcher_paths._auto_obs_components(canvas, game, danmaku))
                self.assert_contained({'canvas': canvas, 'game': game, 'danmaku': danmaku,
                                       'components': components})

    def test_automatic_normalized_layouts_fit_all_requested_canvases_and_match_launcher(self):
        for width, height in CANVASES:
            with self.subTest(canvas=(width, height)):
                raw = {'canvas': {'width': width, 'height': height}}
                layout = runtime_settings.normalize_obs(raw)
                self.assert_contained(layout)
                self.assertEqual(layout, launcher_paths._clean_obs(raw))
                self.assertEqual(runtime_settings.normalize_obs(layout), layout)

    def test_saved_rectangles_shift_inside_canvas_without_shrinking_valid_sizes(self):
        cases = (
            ((320, 320), {'left': 140, 'top': 200, 'width': 180, 'height': 120}),
            ((1920, 1080), {'left': 1740, 'top': 960, 'width': 180, 'height': 120}),
            ((1280, 720), {'left': 1100, 'top': 600, 'width': 180, 'height': 120}),
            ((1920, 1200), {'left': 1740, 'top': 1080, 'width': 180, 'height': 120}),
        )
        for (width, height), expected in cases:
            with self.subTest(canvas=(width, height)):
                raw = rectangle_settings(
                    {'width': width, 'height': height},
                    {'left': 5000, 'top': 5000, 'width': 180, 'height': 120})
                layout = runtime_settings.normalize_obs(raw)
                for name, rect in rectangles(layout).items():
                    self.assertEqual(rect, expected, name)
                self.assert_contained(layout)
                self.assertEqual(layout, launcher_paths._clean_obs(raw))

    def test_invalid_or_extreme_rectangles_stay_positive_and_contained(self):
        invalid = (
            {'left': -12, 'top': -1, 'width': 5000, 'height': 5000},
            {'left': 5000, 'top': 5000, 'width': 0, 'height': -50},
            {'left': 'invalid', 'top': None, 'width': None, 'height': 'invalid'},
        )
        for width, height in CANVASES:
            for rect in invalid:
                with self.subTest(canvas=(width, height), rect=rect):
                    raw = rectangle_settings({'width': width, 'height': height}, rect)
                    layout = runtime_settings.normalize_obs(raw)
                    self.assert_contained(layout)
                    self.assertEqual(layout, launcher_paths._clean_obs(raw))
                    self.assertEqual(runtime_settings.normalize_obs(layout), layout)

    def test_valid_saved_positions_and_non_geometry_settings_are_preserved(self):
        rect = {'left': 10, 'top': 20, 'width': 180, 'height': 120}
        for width, height in CANVASES:
            with self.subTest(canvas=(width, height)):
                raw = rectangle_settings({'width': width, 'height': height}, rect)
                raw.update(preset='custom', delay=3.5, sources={'avatar': False, 'music': False})
                original = copy.deepcopy(raw)
                layout = runtime_settings.normalize_obs(raw)
                for name, saved in rectangles(layout).items():
                    self.assertEqual(saved, rect, name)
                self.assertEqual(layout['preset'], 'custom')
                self.assertEqual(layout['delay'], 3.5)
                self.assertFalse(layout['sources']['avatar'])
                self.assertFalse(layout['sources']['music'])
                self.assertEqual(raw, original)
                self.assertEqual(layout, launcher_paths._clean_obs(raw))

    def test_portrait_preset_is_preserved_and_custom_canvas_rectangles_are_contained(self):
        default = runtime_settings.normalize_obs({'preset': 'portrait'})
        self.assertEqual(default['canvas'], {'width': 1080, 'height': 1920})
        self.assertEqual(default['components']['avatar'],
                         {'left': 0, 'top': 860, 'width': 540, 'height': 870})
        self.assertEqual(default['components'], runtime_settings.PRESET_LAYOUTS['portrait']['components'])
        self.assert_contained(default)
        for width, height in CANVASES:
            with self.subTest(canvas=(width, height)):
                raw = {'preset': 'portrait', 'canvas': {'width': width, 'height': height}}
                layout = runtime_settings.normalize_obs(raw)
                self.assert_contained(layout)
                self.assertEqual(layout, launcher_paths._clean_obs(raw))

    def test_square_canvas_keeps_existing_portrait_style_automatic_components(self):
        layout = runtime_settings.normalize_obs({'canvas': {'width': 320, 'height': 320}})
        self.assertEqual(layout['components'], {
            'status': {'left': 7, 'top': 24, 'width': 154, 'height': 160},
            'subtitle': {'left': 24, 'top': 206, 'width': 272, 'height': 90},
            'avatar': {'left': 0, 'top': 41, 'width': 160, 'height': 145},
            'music': {'left': 185, 'top': 24, 'width': 111, 'height': 160},
        })

    def test_temp_file_round_trip_keeps_all_rectangles_contained_and_unrelated_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'launcher_settings.json'
            target.write_text(json.dumps({'paths': {'obs': 'test-only-obs'}, 'unrelated': 'keep'}),
                              encoding='utf-8')
            with patch.object(runtime_settings, 'PATH', target):
                for width, height in CANVASES:
                    with self.subTest(canvas=(width, height)):
                        raw = rectangle_settings(
                            {'width': width, 'height': height},
                            {'left': 5000, 'top': 5000, 'width': 180, 'height': 120})
                        result = runtime_settings.write(obs=raw)
                        self.assertTrue(result['ok'], result)
                        self.assert_contained(result['obs'])
                        saved = json.loads(target.read_text(encoding='utf-8'))
                        self.assertEqual(saved['paths'], {'obs': 'test-only-obs'})
                        self.assertEqual(saved['unrelated'], 'keep')
                        self.assertEqual(saved['obs'], result['obs'])
                        self.assertEqual(runtime_settings.read_present()['obs'], result['obs'])
                        self.assertEqual(runtime_settings.read()['obs'], result['obs'])
                        self.assertFalse(target.with_name(target.name + '.tmp').exists())


if __name__ == '__main__':
    unittest.main()

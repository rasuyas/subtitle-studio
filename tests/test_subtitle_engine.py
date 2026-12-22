import unittest
from pathlib import Path
from unittest.mock import patch

from app import subtitle_engine as se
from app.subtitle_engine import _layout, render_state


class SubtitleLayoutTests(unittest.TestCase):
    def test_pill_padding_does_not_change_word_positions_or_wrapping(self):
        class Font:
            @staticmethod
            def getlength(text):
                return 5 if text == " " else len(text) * 10

        font = Font()
        texts = ["aa", "bb", "cc"]
        without_padding = _layout(texts, font, {"style": "pill", "pad_x": 0}, canvas_w=100)
        with_padding = _layout(texts, font, {"style": "pill", "pad_x": 60}, canvas_w=100)

        self.assertEqual(with_padding, without_padding)
        self.assertEqual(without_padding, [([(0, 0.0, 20), (1, 25.0, 20), (2, 50.0, 20)], 70.0)])

    def test_line_spacing_changes_multi_line_text_block_height(self):
        words = [{"w": "FIRST"}, {"w": "SECOND"}]

        def render(spacing):
            image = render_state(words, active=None, style={"line_spacing": spacing, "y_pos": 0.5})
            return image.getchannel("A").getbbox()

        def two_lines(texts, font, st, canvas_w):
            return [
                ([(i, 0, font.getlength(text))], font.getlength(text))
                for i, text in enumerate(texts)
            ]

        with patch("app.subtitle_engine._layout", side_effect=two_lines):
            compact = render(0.8)
            expanded = render(2.0)

        self.assertIsNotNone(compact)
        self.assertIsNotNone(expanded)
        self.assertGreater(expanded[3] - expanded[1], compact[3] - compact[1])


class KaraokeStyleTests(unittest.TestCase):
    def timeline(self, *words):
        phrase = {"words": [{"w": "X", "start": s, "end": e} for s, e in words]}
        return se.build_timeline([phrase], 3.0, 30, style={"style": "karaoke"})

    def test_entrance_and_exit_run_once_per_phrase(self):
        timeline = self.timeline((0.5, 0.6), (0.6, 1.5))  # the entrance spans both words
        for (_, _, end), (_, start, _) in zip(timeline, timeline[1:]):
            self.assertAlmostEqual(end, start)
        states = [key for key, _, _ in timeline if key]
        entering = [k for k in states if k[2] is not None and k[2] >= 0]
        self.assertEqual({k[1] for k in entering}, {0, 1})
        self.assertEqual([k[2] for k in entering], sorted(k[2] for k in entering))
        self.assertLess(states[-1][2], 0)
        self.assertEqual(states.count((0, 1, None)), 1)

    def test_short_phrase_keeps_entrance_and_skips_exit(self):
        keys = [key for key, _, _ in self.timeline((0.5, 0.55)) if key]
        self.assertTrue(all(k[2] is None or k[2] >= 0 for k in keys))

    def test_motion_moves_then_shrinks_and_fades(self):
        def alpha(anim_t):
            image = render_state([{"w": "HELLO"}], 0, {"style": "karaoke"}, scale=0.5, anim_t=anim_t)
            return image.getchannel("A")

        rest, overshoot, leaving = alpha(None), alpha(0.09), alpha(-0.01)
        self.assertEqual(overshoot.getbbox()[1] - rest.getbbox()[1], round(0.28 * 42))
        self.assertLess(leaving.getextrema()[1], rest.getextrema()[1] * 0.3)
        self.assertEqual(alpha(0.18).tobytes(), rest.tobytes())


class FontCatalogTests(unittest.TestCase):
    def tearDown(self):
        se._font_index.cache_clear()
        se.get_font.cache_clear()

    def test_font_metadata_names_and_legacy_filename_alias_preserve_path(self):
        path = se.FONT_DIR / "arialbd.ttf"
        font = type("Font", (), {"getname": lambda self: ("Arial", "Bold")})()

        with (
            patch.object(se, "_font_files", side_effect=lambda directory: [path] if directory == se.FONT_DIR else []),
            patch.object(se, "_system_font_dirs", return_value=[]),
            patch.object(se.ImageFont, "truetype", return_value=font),
        ):
            se._font_index.cache_clear()
            se.get_font.cache_clear()
            self.assertEqual(se.list_fonts(), ["Arial Bold"])
            self.assertEqual(se._font_catalog()["Arial Bold"], path)
            self.assertEqual(se.get_font("arialbd", 16), font)
            self.assertEqual(se.font_file_path(se.font_file_ids()["Arial Bold"]), path)

    def test_unreadable_font_metadata_uses_clean_legacy_name(self):
        with patch.object(se.ImageFont, "truetype", side_effect=OSError("bad font")):
            self.assertEqual(se._font_display_name(Path("ANTQUAB.ttf")), "Book Antiqua Bold")


if __name__ == "__main__":
    unittest.main()

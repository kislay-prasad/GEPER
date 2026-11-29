"""
PIPE-09: boolean environment settings have an EXPLICIT vocabulary; empty means the default; anything else is an error at import.

BEFORE (reproduced): 73 settings were parsed as `value.strip().lower() not in ("0", "false", "no", "off")`, so every other
string meant True:
    GEPER_GNOMAD_OFFLINE=''        -> OFFLINE_MODE = True   (an unset compose substitution silently switched the source off)
    GEPER_ENABLE_CLINGEN=disabled  -> ENABLED = True        (the operator believed it was off)
"""

import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402


class TestTheVocabulary(unittest.TestCase):
    def _flag(self, value, default):
        env = {} if value is None else {"GEPER_TEST_FLAG": value}
        with mock.patch.dict(os.environ, env, clear=False):
            if value is None:
                os.environ.pop("GEPER_TEST_FLAG", None)
            return config._env_flag("GEPER_TEST_FLAG", default)

    def test_the_true_words(self):
        for word in ("1", "true", "TRUE", "Yes", "on", " ON "):
            self.assertIs(self._flag(word, False), True, word)

    def test_the_false_words(self):
        for word in ("0", "false", "FALSE", "No", "off", " off "):
            self.assertIs(self._flag(word, True), False, word)

    def test_unset_and_empty_mean_the_default_in_both_directions(self):
        for default in (True, False):
            self.assertIs(self._flag(None, default), default)
            self.assertIs(self._flag("", default), default)
            self.assertIs(self._flag("   ", default), default)

    def test_anything_else_is_an_error_that_names_the_variable(self):
        for word in ("disabled", "enabled", "f", "n", "none", "2", "maybe", "y"):
            with self.assertRaises(ValueError) as ctx:
                self._flag(word, True)
            self.assertIn("GEPER_TEST_FLAG", str(ctx.exception))
            self.assertIn(repr(word), str(ctx.exception))


class TestNoNegativeListParserRemains(unittest.TestCase):
    def test_config_py_has_no_lower_not_in_false_list_boolean(self):
        source = open(config.__file__, encoding="utf-8").read()
        # the helper's own docstring quotes the old expression: strip docstring/comment text before searching
        code_only = "\n".join(
            line
            for line in source.splitlines()
            if not line.strip().startswith(
                ("#", "The previous parser", "`", "believed", "anything", "ON and", "twice", "A boolean", '"""')
            )
        )
        hits = re.findall(r'\.lower\(\)\s*not in\s*\(\s*"0"', code_only)
        self.assertEqual(hits, [], "a negative-list boolean parser is back in config.py")

    def _probe(self, env):
        """A fresh interpreter, so the import-time parsing is exercised for real and no module is reloaded in this process."""
        import subprocess

        code = "from config import CONFIG; print(CONFIG.gnomad.OFFLINE_MODE, CONFIG.clingen.ENABLED)"
        base = {k: v for k, v in os.environ.items() if not k.startswith("GEPER_")}
        base.update(env)
        base["PYTHONPATH"] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, env=base, cwd=base["PYTHONPATH"], timeout=120
        )

    def test_the_settings_that_used_to_misparse_now_behave(self):
        done = self._probe({"GEPER_GNOMAD_OFFLINE": "", "GEPER_ENABLE_CLINGEN": "off"})
        self.assertEqual(done.returncode, 0, done.stderr[-500:])
        self.assertEqual(done.stdout.strip().splitlines()[-1], "False False")

    def test_an_unrecognised_word_stops_the_process_at_import_and_names_the_variable(self):
        done = self._probe({"GEPER_ENABLE_CLINGEN": "disabled"})
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("GEPER_ENABLE_CLINGEN", done.stderr)


if __name__ == "__main__":
    unittest.main()

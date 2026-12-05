"""Two Japanese texts that said something else (round 6, #39).
- Privacy > "Last quick scan: Never": the shared "Never" is しない ("don't", right for the Always/Never options) and
  read "Last quick scan: don't". It now has its own key, privacy|Never: 未実行 ("not run yet").
- Optimizer > Clean, the chip on a program that is open (its cache is skipped): 開きました ("was opened") -> 起動中."""
import json
import os
import unittest

from tests.test_ui_runtime import UI, read


def lang(code, area):
    with open(os.path.join(UI, "i18n", code, area + ".json"), encoding="utf-8") as fh:
        return json.load(fh)


class JapaneseWording(unittest.TestCase):
    def test_last_quick_scan_never(self):
        self.assertIn("t('Last quick scan'), d.quick ? ago(isoTs(d.quick)) : SH.tc('privacy', 'Never')",
                      read("js", "modules", "privacy.js"))
        ja = lang("ja", "privacy")
        self.assertEqual(ja.get("privacy|Never"), "未実行")
        for code in ("es", "pt", "it", "fr", "zh", "ja", "ru", "uk"):
            self.assertTrue(lang(code, "privacy").get("privacy|Never"), code)

    def test_a_program_that_is_open(self):
        self.assertEqual(lang("ja", "optimizer")["optimizer|Open"], "起動中")


if __name__ == "__main__":
    unittest.main()

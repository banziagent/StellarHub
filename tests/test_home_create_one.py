"""Home > "Coming up" with no routines keeps its "Create one" button at 1280 x 720 (round 6, #41). The box is ~97 px
tall there (measured in sample mode, headless Edge, with and without Lighter effects) and a container rule at 110 px
hid the button; now text and button go side by side, and the button is hidden only under 40 px."""
import re
import unittest

from tests.test_ui_runtime import read

CSS = read("css", "home.css")


def container_rules(css):
    """[(max-height px, body)] of the @container (max-height:N px) rules."""
    out = []
    for m in re.finditer(r"@container \(max-height:(\d+)px\)\{", css):
        i, depth = m.end(), 1
        j = i
        while depth:
            depth += {"{": 1, "}": -1}.get(css[j], 0)
            j += 1
        out.append((int(m.group(1)), css[i:j - 1]))
    return out


class CreateOne(unittest.TestCase):
    def test_the_button_stays_down_to_one_row(self):
        hides = [h for h, body in container_rules(CSS) if re.search(r"\.nx-empty button\{display:none", body)]
        self.assertTrue(hides)
        self.assertLess(max(hides), 97 - 50)   # 97 px at 1280 x 720: well above where it is hidden

    def test_side_by_side_when_short(self):
        short = [body for h, body in container_rules(CSS) if h >= 97 and ".nx-empty{" in body]
        self.assertTrue(any("flex-direction:row" in b for b in short), short)


if __name__ == "__main__":
    unittest.main()

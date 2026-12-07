import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import build  # noqa: E402


class SiteConstantsTest(unittest.TestCase):
    def test_site_title_is_set(self):
        self.assertTrue(build.SITE["title"])


if __name__ == "__main__":
    unittest.main()

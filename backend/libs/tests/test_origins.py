import unittest

from libs.origins import DEFAULT_ALLOWED_ORIGINS, parse_origins


class ParseOrigins(unittest.TestCase):
    def test_blanks_trailing_slashes_and_the_wildcard_are_dropped(self):
        self.assertEqual(
            parse_origins(" https://a.example/ , *, ,http://localhost:8080"),
            ["https://a.example", "http://localhost:8080"],
        )

    def test_the_default_carries_production(self):
        self.assertIn("https://voice.eshanhs.dev", parse_origins(DEFAULT_ALLOWED_ORIGINS))


if __name__ == "__main__":
    unittest.main()

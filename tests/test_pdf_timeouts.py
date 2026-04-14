import unittest
from src import pdf_utils


class TestPDFTimeouts(unittest.TestCase):
    def test_timeouts_at_least_60_seconds(self):
        self.assertGreaterEqual(pdf_utils.PDF_EXTRACT_MAX_SECONDS, 60)
        self.assertGreaterEqual(pdf_utils.PDF_RENDER_MAX_SECONDS, 60)


if __name__ == '__main__':
    unittest.main()

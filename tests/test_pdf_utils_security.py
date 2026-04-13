import unittest
import tempfile
import os
from src import pdf_utils

class TestPDFUtilsSecurity(unittest.TestCase):
    def test_magic_header_rejected(self):
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, 'not_a_pdf.bin')
        with open(p, 'wb') as f:
            f.write(b'NOTPDFDATA')
        with self.assertRaises(ValueError):
            pdf_utils.extract_text_from_pdf(p)

    def test_oversized_rejected(self):
        tmp = tempfile.mkdtemp()
        p = os.path.join(tmp, 'big.pdf')
        # Create a small PDF-like file but then lower the max allowed size
        with open(p, 'wb') as f:
            f.write(b'%PDF-1.4\n' + b'0' * 200)
        # Force the module to reject small files by overriding the constant
        orig = pdf_utils.PDF_MAX_BYTES
        try:
            pdf_utils.PDF_MAX_BYTES = 10
            with self.assertRaises(ValueError):
                pdf_utils.extract_text_from_pdf(p)
        finally:
            pdf_utils.PDF_MAX_BYTES = orig

if __name__ == '__main__':
    unittest.main()

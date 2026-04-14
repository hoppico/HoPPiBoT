import unittest
import os
import datetime

from src import logging_utils
from src import config


class TestLoggingException(unittest.TestCase):
    def test_log_exception_writes_traceback(self):
        # Trigger and log a caught exception so we generate a traceback entry
        try:
            raise RuntimeError("boom_for_test")
        except RuntimeError as e:
            logging_utils.log_exception("UnitTest: logging exception", e)

        date_str = datetime.datetime.now().strftime("%Y-%m-%d")
        # The logging utilities may use a patched module-level BASE_LOG_DIR
        # during tests; inspect `logging_utils.BASE_LOG_DIR` to find the
        # actual log file location used by `log_exception`.
        log_file = os.path.join(logging_utils.BASE_LOG_DIR, f"admin_log_{date_str}.txt")
        self.assertTrue(os.path.exists(log_file))
        with open(log_file, 'r', encoding='utf-8') as f:
            contents = f.read()

        # Ensure the log entry contains both our message and the exception name
        self.assertIn("UnitTest: logging exception", contents)
        self.assertIn("RuntimeError", contents)
        self.assertIn("Traceback", contents)

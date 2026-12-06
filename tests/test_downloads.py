"""Downloads recover from stalled or interrupted response bodies."""
import unittest
from unittest.mock import Mock, PropertyMock, patch

import requests
import tender_scan as scanner


def response(content=b"complete"):
    result = Mock()
    result.__enter__ = Mock(return_value=result)
    result.__exit__ = Mock(return_value=False)
    result.content = content
    return result


class DownloadTests(unittest.TestCase):
    def test_default_timeout_is_independent_of_api_timeout(self):
        with patch.object(scanner.SESSION, "get", return_value=response()) as get:
            self.assertEqual(scanner.download_bytes("/document"), b"complete")
        self.assertEqual(get.call_args.kwargs["timeout"], (10, 300.0))

    def test_body_failures_restart_download_and_close_response(self):
        for error in (requests.exceptions.ConnectionError,
                      requests.exceptions.ReadTimeout,
                      requests.exceptions.ChunkedEncodingError):
            with self.subTest(error=error):
                broken = response()
                type(broken).content = PropertyMock(side_effect=error("interrupted"))
                with patch.object(scanner.SESSION, "get", side_effect=[broken, response()]) as get, \
                        patch.object(scanner.time, "sleep"):
                    self.assertEqual(scanner.download_bytes("/document"), b"complete")
                self.assertEqual(get.call_count, 2)
                broken.__exit__.assert_called_once()

    def test_stops_after_three_failed_attempts(self):
        with patch.object(scanner.SESSION, "get", side_effect=requests.exceptions.ReadTimeout) as get, \
                patch.object(scanner.time, "sleep") as sleep:
            with self.assertRaises(requests.exceptions.ReadTimeout):
                scanner.download_bytes("/document", timeout=25)
        self.assertEqual(get.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(get.call_args.kwargs["timeout"], (10, 25.0))

    def test_http_errors_are_not_retried_by_download_loop(self):
        missing = response()
        missing.raise_for_status.side_effect = requests.exceptions.HTTPError("404")
        with patch.object(scanner.SESSION, "get", return_value=missing) as get, \
                patch.object(scanner.time, "sleep") as sleep:
            with self.assertRaises(requests.exceptions.HTTPError):
                scanner.download_bytes("/document")
        get.assert_called_once()
        sleep.assert_not_called()
        missing.__exit__.assert_called_once()

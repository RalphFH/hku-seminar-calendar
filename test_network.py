"""Collector network failure regressions without live HTTP or credentials."""
import json
import ssl
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import collect


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.used_reader = patch.object(collect, 'USED_READER', False)
        self.used_reader.start()
        self.addCleanup(self.used_reader.stop)

    @staticmethod
    def expired_certificate():
        return urllib.error.URLError(
            ssl.SSLCertVerificationError(10, 'certificate has expired'))

    def reader_error(self, status, headers=None):
        error = urllib.error.HTTPError(
            'https://r.jina.ai/'+collect.SOURCE, status,
            'reader request failed', headers, None)
        self.addCleanup(error.close)
        return error

    @staticmethod
    def response():
        response = MagicMock()
        response.__enter__.return_value.geturl.return_value = collect.SOURCE
        response.__enter__.return_value.read.return_value = b'<html>public event content</html>'
        return response

    def test_origin_timeout_retries_once_before_reader(self):
        for error in (TimeoutError(), urllib.error.URLError(TimeoutError())):
            with self.subTest(error=error), patch.object(
                    collect.urllib.request, 'urlopen', side_effect=[error, self.response()]
            ) as request, patch.object(collect.time, 'sleep') as sleep:
                self.assertEqual(collect.download(collect.SOURCE), b'<html>public event content</html>')
                self.assertEqual([c.args[0].full_url for c in request.call_args_list],
                                 [collect.SOURCE, collect.SOURCE])
                sleep.assert_called_once_with(2)
                self.assertFalse(collect.USED_READER)

    def test_repeated_origin_timeout_falls_back_to_reader(self):
        with patch.object(collect.urllib.request, 'urlopen', side_effect=[
                urllib.error.URLError(TimeoutError()), TimeoutError(),
                self.response()]) as request, patch.object(collect.time, 'sleep') as sleep:
            self.assertEqual(collect.download(collect.SOURCE), b'<html>public event content</html>')
        self.assertEqual([c.args[0].full_url for c in request.call_args_list],
                         [collect.SOURCE, collect.SOURCE, 'https://r.jina.ai/'+collect.SOURCE])
        sleep.assert_called_once_with(2)
        self.assertTrue(collect.USED_READER)

    def test_expired_origin_and_reader_422_recover_without_weakening_tls(self):
        with patch.object(collect.urllib.request, 'urlopen', side_effect=[
                self.expired_certificate(), self.reader_error(422),
                self.response()]) as request, patch.object(collect.time, 'sleep') as sleep:
            result = collect.download(collect.SOURCE)
        self.assertEqual(result, b'<html>public event content</html>')
        self.assertTrue(collect.USED_READER)
        self.assertEqual(request.call_count, 3)
        sleep.assert_called_once_with(2)
        for args, kwargs in request.call_args_list:
            self.assertNotIn('context', kwargs)
            self.assertNotIn('cookie', {key.lower(): value for key, value in args[0].header_items()})
        self.assertEqual(request.call_args.args[0].full_url,
                         'https://r.jina.ai/'+collect.SOURCE)

    def test_reader_connection_failure_is_retried(self):
        with patch.object(collect.urllib.request, 'urlopen', side_effect=[
                self.expired_certificate(), urllib.error.URLError('connection reset'),
                self.response()]), patch.object(collect.time, 'sleep') as sleep:
            self.assertEqual(collect.download(collect.SOURCE),
                             b'<html>public event content</html>')
        sleep.assert_called_once_with(2)

    def test_invalid_retry_after_does_not_break_recovery(self):
        with patch.object(collect.urllib.request, 'urlopen', side_effect=[
                self.expired_certificate(),
                self.reader_error(429, {'Retry-After': 'unknown'}),
                self.response()]), patch.object(collect.time, 'sleep') as sleep:
            collect.download(collect.SOURCE)
        sleep.assert_called_once_with(2)

    def test_permanent_reader_error_fails_without_retry(self):
        with patch.object(collect.urllib.request, 'urlopen', side_effect=[
                self.expired_certificate(), self.reader_error(404)]) as request, \
                patch.object(collect.time, 'sleep') as sleep:
            with self.assertRaises(urllib.error.HTTPError):
                collect.download(collect.SOURCE)
        self.assertEqual(request.call_count, 2)
        sleep.assert_not_called()

    def test_exhausted_retries_preserve_last_successful_snapshot(self):
        self.check_snapshot_preserved([self.expired_certificate()], [2, 4])

    def test_exhausted_timeout_and_reader_retries_preserve_snapshot(self):
        self.check_snapshot_preserved([urllib.error.URLError(TimeoutError()), TimeoutError()], [2, 2, 4])

    def check_snapshot_preserved(self, origin_errors, delays):
        previous = json.dumps({'updatedAt': 1793754892929, 'records': [{'id': 'kept'}]})+'\n'
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)/'calendar.json'
            output.write_text(previous)
            errors = origin_errors + [self.reader_error(code) for code in (422, 503, 422)]
            with patch.object(collect.urllib.request, 'urlopen', side_effect=errors) as request, \
                    patch.object(collect.time, 'sleep') as sleep:
                with self.assertRaises(urllib.error.HTTPError):
                    collect.collect(output)
            self.assertEqual(output.read_text(), previous)
            self.assertFalse(output.with_suffix('.tmp').exists())
            self.assertEqual(request.call_count, len(errors))
            self.assertEqual([call.args[0] for call in sleep.call_args_list], delays)


if __name__ == '__main__':
    unittest.main()

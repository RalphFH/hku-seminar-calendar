"""Offline regressions for public RSS discovery and snapshot updates."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

import collect


def card(event_id, slug):
    return (f'<div class="eventon_list_event" id="event_{event_id}_0" '
            f'data-event_id="{event_id}" data-time="1799289000-1799292600">'
            '<span class="evoet_title">Seminar</span>'
            f'<div class="evo_event_schema"><a href="/events/{slug}/"></a></div>'
            '</div>').encode()


class FeedTests(unittest.TestCase):
    def test_only_forbidden_xml_controls_are_removed(self):
        controls = ''.join(chr(i) for i in range(32) if i not in (9, 10, 13))
        xml = f'<?xml version="1.0" encoding="UTF-8"?><rss>港大\t{controls}🚀\rA\nB\u0085</rss>'
        self.assertEqual(collect.parse_feed(xml.encode('utf-8-sig')).text, '港大\t🚀\nA\nB\u0085')

    def test_non_utf8_feed_is_not_repaired(self):
        for data in (b'<?xml version="1.0" encoding="ISO-8859-1"?><rss>\x02</rss>',
                     b'<rss>\xff\x02</rss>', '<rss>\x02</rss>'.encode('utf-16-le')):
            with self.subTest(data=data), self.assertRaises(ET.ParseError):
                collect.parse_feed(data)

    def test_feed_only_event_survives_repeat_and_malformed_feed(self):
        detail = collect.SOURCE + 'extra/'
        responses = {
            collect.SOURCE: card(100, 'listed'),
            collect.SOURCE+'feed/': (
                b'<rss><channel><item><link>/events/extra/</link></item>'
                b'<item><description>single\x02cell</description></item></channel></rss>'),
            detail: card(188353, 'extra'),
        }
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(collect, 'download', side_effect=responses.__getitem__), \
                patch.object(collect.time, 'time', side_effect=[1798193755, 1798222555, 1798251355]):
            output = Path(directory)/'calendar.json'
            collect.collect(output)
            first = json.loads(output.read_text())
            self.assertEqual(first['warning'], '')
            self.assertEqual([r['id'] for r in first['records']], ['100-0', '188353-0'])
            self.assertIn(detail, first['checked'])

            # After the six-hour cache interval the same detail is fetched again.
            collect.collect(output)
            repeated = json.loads(output.read_text())
            self.assertGreater(repeated['checked'][detail], first['checked'][detail])
            self.assertEqual(repeated['records'], first['records'])

            responses[collect.SOURCE+'feed/'] = b'<rss>\x02<channel></rss>'
            collect.collect(output)
            malformed = json.loads(output.read_text())
            self.assertIn('ParseError', malformed['warning'])
            self.assertEqual(malformed['records'], first['records'])


if __name__ == '__main__':
    unittest.main()

"""Offline checks. No Bluetooth, real USB device, desktop or sudo required."""
import sqlite3
import unittest
from unittest.mock import Mock, patch

import main


class SimulatedPhone:
    def __init__(self, scenario):
        self.queue = []
        self.mode = '3,0,0,1,0'
        self.storage = 'SM'
        self.scenario = scenario
        self.used = 10

    def write(self, endpoint, data, timeout):
        cmd = data.decode().strip()
        reply = ''
        if cmd == 'AT+CPMS?':
            reply = f'+CPMS: "{self.storage}",{self.used},300,"SM",0,25,"SM",0,25'
        elif cmd == 'AT+CNMI?':
            reply = '+CNMI: ' + self.mode
        elif cmd.startswith('AT+CPMS='):
            self.storage = cmd.split('"')[1]
        elif cmd.startswith('AT+CNMI='):
            self.mode = cmd.split('=')[1]
        elif cmd != 'AT':
            raise AssertionError('Unexpected command')
        self.queue.append((reply + '\r\nOK\r\n').encode())
        return len(data)

    def read(self, endpoint, length, timeout):
        if self.queue:
            return self.queue.pop(0)
        if self.scenario == 'event':
            self.queue.append(b'TI: "ME",11\r\n')
            return b'+CM'
        if self.scenario == 'growth':
            self.used = 11
        if self.scenario == 'failure':
            raise OSError('Simulated read failure')
        return b''


class CompanionTests(unittest.TestCase):
    def test_no_default_device(self):
        self.assertFalse(main.PHONE)
        self.assertEqual(main.snapshot(), (None, 'offline', []))

    def test_unicode(self):
        for codec in ('utf-8', 'utf-16-be', 'utf-16-le'):
            text = 'नमस्ते दुनिया'
            raw = text.encode(codec).hex().encode()
            self.assertEqual(main.decode_body(raw)[1], text)

    def test_unanswered_call(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        main.migrate(db)
        journal = main.Journal(db)
        journal.update([('/sample', {'State': 'dialing'})])
        journal.update([])
        self.assertFalse(journal.live)
        self.assertIn('unanswered', db.execute('SELECT kind FROM calls').fetchone()[0])

    def monitor(self, scenario):
        phone = SimulatedPhone(scenario)
        usb = Mock()
        usb.core.USBTimeoutError = TimeoutError
        try:
            with patch.object(main, 'usb', usb), patch('time.sleep'), patch(
                'time.monotonic', side_effect=(i / 5 for i in range(5000))
            ):
                return main.watch_sms(phone)
        finally:
            self.assertEqual(phone.mode, '3,0,0,1,0')
            self.assertEqual(phone.storage, 'SM')

    def test_fragmented_event(self):
        self.assertIn('+CMTI received', self.monitor('event'))

    def test_storage_fallback(self):
        self.assertIn('usage increased', self.monitor('growth'))

    def test_timeout(self):
        self.assertIn('No +CMTI', self.monitor('timeout'))

    def test_restore_after_error(self):
        with self.assertRaises(OSError):
            self.monitor('failure')

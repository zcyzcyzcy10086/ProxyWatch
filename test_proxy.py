import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch
import ProxyWatch as app


def socket(ip, port=8080, kind=1, dst=None):
    return Obj(laddr=Obj(ip=ip, port=port), type=kind, pid=9,
               status='ESTABLISHED' if dst else 'LISTEN', raddr=dst)


class Checks(unittest.TestCase):
    def test_proxy(self):
        self.assertEqual(app.parse_port('http=localhost:8888;https=127.0.0.1:8080'), 8080)
        self.assertIsNone(app.parse_port('proxy.invalid:80'))
        self.assertIsNone(app.parse_port('127.0.0.1:99999'))

    def test_bind(self):
        self.assertFalse(app.inspect([socket('127.0.0.1')], 8080, {}, set())[1])
        for address in ('0.0.0.0', '::', '192.168.1.9'):
            for kind, proto in [(1, 'TCP'), (2, 'UDP')]:
                issues = app.inspect([socket(address, kind=kind)], 8080, {}, set())[1]
                self.assertIn('exposed ' + proto, issues)

    def test_paths(self):
        for ip in ('2606:4700:4700::1111', '1.1.1.1'):
            conn = socket('10.1.2.3', 50000, dst=Obj(ip=ip, port=443))
            counts, issues, _ = app.inspect([conn], 8080, {9:'Claude'}, set())
            self.assertIn('Claude unexpected TCP', issues)
            self.assertEqual(counts['Claude']['other'], 1)
            self.assertEqual(app.inspect([conn],8080,{9:'Claude'},{'10.1.2.3'})[0]['Claude']['tun'],1)

    def test_firewall(self):
        with patch.object(app,'command',return_value='Domain=True\nPrivate=False\nPublic=True'):
            self.assertEqual(app.firewall(), ['firewall Private'])

    def test_probe(self):
        with patch.object(app,'audit_paths',return_value=[]), patch.object(app,'collect',return_value=({},[],8080,{1})), \
             patch.object(app,'firewall',return_value=[]), \
             patch.object(app,'probe',return_value=('192.0.2.1', None)) as net:
            with patch.dict(app.Tray.options, {}, clear=True):
                app.worker(True)
                net.assert_not_called()
                app.Tray.options.update(probe=True, expected='192.0.2.2')
                self.assertIn('unexpected exit',app.worker(True)['issues'])


    def test_path_alerts(self):
        with patch.object(app,'command',return_value='Codex\nMuse'):
            self.assertEqual(app.audit_paths(),['Codex path changed','Muse path changed'])
        with patch.object(app.Tray,'snapshot',{'issues':['Antigravity path changed']}):
            self.assertTrue(app.Tray.needs_repair())

    def test_cancel_repair(self):
        data = b'{"hash":"'+b'A'*64+b'","items":[{"App":"Muse","Name":"fixture","New":"Muse.Root.exe"}]}'
        with patch('subprocess.run',return_value=Obj(stdout=data)), patch.object(app.Tray.w,'MessageBox',return_value=7):
            self.assertEqual(app.Tray.run_repair(),2)


    def test_exit_fallback_keeps_primary_failure(self):
        with patch.object(app, 'probe_site', side_effect=[
            ('', {'url': app.PROBE_URLS[0], 'error': 'curl: (28) timeout', 'elapsed_ms': 8001}),
            ('1.1.1.1', {'url': app.PROBE_URLS[1], 'error': '', 'elapsed_ms': 100}),
        ]) as call:
            ip, diagnosis = app.probe(8123)
        self.assertEqual(ip, '1.1.1.1')
        self.assertTrue(diagnosis['recovered'])
        self.assertIn('(28)', diagnosis['attempts'][0]['error'])
        self.assertTrue(all(c.args[1] == 8123 for c in call.call_args_list))

    def test_probe_reports_schannel_error(self):
        response = Obj(returncode=35, stdout=b'\nPROBE 200 000 0.001 0 0 2.5',
                       stderr=b'curl: (35) schannel: TLS handshake failed')
        with patch.object(app.subprocess, 'run', return_value=response) as run:
            ip, diagnostic = app.probe_site(app.PROBE_URLS[0], 8123)
        args = run.call_args.args[0]
        self.assertEqual(args[args.index('--max-time') + 1], '8')
        self.assertIn('http://127.0.0.1:8123', args)
        self.assertEqual(ip, '')
        self.assertEqual(diagnostic['curl_code'], 35)
        self.assertEqual(diagnostic['proxy_http'], 200)
        self.assertIn('handshake failed', diagnostic['error'])

    def test_manual_completion_survives_auto_snapshot(self):
        with patch.object(app.Tray, 'pending', 12), patch.object(app.Tray, 'feedback', ''), \
             patch.object(app.Tray, 'snapshot', {'manual_completed_at': 12, 'manual': False, 'issues': []}), \
             patch.object(app.Tray, 'icon'), patch.object(app.Tray, 'repaint'):
            app.Tray.proc(0, app.Tray.UPDATE, 0, 0)
            self.assertFalse(app.Tray.pending)
            self.assertIn('未见异常', app.Tray.feedback)

    def test_probe_diagnostic_is_readable_in_tray(self):
        diagnostic = {'attempts': [{'url': app.PROBE_URLS[0],
                      'error': 'curl: (28), timeout', 'elapsed_ms': 8001}], 'recovered': True}
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / 'events.log'
            with patch.object(app, 'log', log):
                app.append_event('2026-01-01T12:34:56', 'probe ' + json.dumps(diagnostic))
            with patch.object(app.Tray, 'logfile', log, create=True):
                app.Tray.read_history()
                _, rows = app.Tray.history[0]
        self.assertEqual(len(rows), 1)
        self.assertEqual(app.Tray.probe_event(rows[0]), diagnostic)

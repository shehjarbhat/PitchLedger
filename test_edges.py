"""Integration checks with a separate process and temporary league per test."""
import concurrent.futures
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest


# Ask the OS for a free loopback port. Pass the access key only to the parent.
LAUNCH = """
import server
web = server.ThreadingHTTPServer(('127.0.0.1', 0), server.API)
server.start()
print(web.server_port, server.TOKEN, flush=True)
web.serve_forever()
"""


class LeagueChecks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / 'test.sqlite'
        self.launch()

    def launch(self):
        proc = subprocess.Popen(
            [sys.executable, '-c', LAUNCH], cwd=Path(__file__).parent,
            env=dict(os.environ, LEAGUE_DB=str(self.db)),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.process = proc
        self.addCleanup(self.stop, proc)
        port, self.key = proc.stdout.readline().split()
        self.port = int(port)

    @staticmethod
    def stop(proc):
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)
        proc.stdout.close()

    def call(self, method, path, status=200, body=None, key=None):
        headers = {'Authorization': 'Bearer ' + (self.key if key is None else key)}
        if isinstance(body, dict):
            body = json.dumps(body)
        client = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            client.request(method, path, body, headers)
            response = client.getresponse()
            raw = response.read()
            self.assertEqual(response.status, status, (method, path, raw[:90]))
            self.assertEqual(response.getheader('Cache-Control'), 'no-store')
            self.assertEqual(response.getheader('X-Content-Type-Options'), 'nosniff')
            self.assertEqual(int(response.getheader('Content-Length')), len(raw))
            if response.getheader('Content-Type') == 'application/pdf':
                return raw
            return json.loads(raw)
        finally:
            client.close()

    def match(self, home, away, a=0, b=0):
        data = dict(home=home, away=away, homeGoals=a, awayGoals=b)
        return self.call('POST', '/matches', 201, data)['id']

    def report(self):
        path = '/exports/' + self.call('POST', '/exports', 202)['id']
        deadline = time.monotonic() + 5
        with sqlite3.connect(self.db) as db:
            while db.execute('select state from exports where id=?',
                             (path.split('/')[-1],)).fetchone()[0] == 'pending':
                if time.monotonic() >= deadline:
                    self.fail('Report did not finish in time')
                time.sleep(.01)
        return path, self.call('GET', path)

    def test_bad_requests_leave_database_empty(self):
        good = dict(home='Alpha', away='Beta', homeGoals=1, awayGoals=0)
        for payload in [b'{', b'[]', b'null', {}, b'\xff']:
            self.call('POST', '/matches', 400, payload)
        for change in [dict(home=''), dict(home='A'*29), dict(home='BETA '),
                       dict(away=42), dict(away='A/B'), dict(homeGoals=-1),
                       dict(awayGoals=100), dict(awayGoals=1.5),
                       dict(homeGoals='2'), dict(homeGoals=False), dict(awayGoals=None)]:
            with self.subTest(change=change):
                self.call('POST', '/matches', 400, {**good, **change})
        for payload in [b'', b'x'*2049]:
            self.call('POST', '/matches', 413, payload)
        self.call('POST', '/matches', 401, good, key='invalid')
        self.call('GET', '/unknown', 404)
        self.assertEqual(self.call('GET', '/league'), dict(matches=[], standings=[]))

    def test_normalization_and_boundary_scores(self):
        self.match('North  End ', 'A'*28, 99, 0)
        self.match('north end', "O'Neil & Co.", 0, 0)
        rows = self.call('GET', '/league')['standings']
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0], dict(team='North End', played=2, wins=1, draws=1,
                                       losses=0, gf=99, ga=0, gd=99, points=4))

    def test_all_ranking_tiebreaks(self):
        self.match('Zulu', 'Red', 3, 0)
        self.match('Delta', 'Blue', 4, 2)
        self.match('charlie', 'Pink', 4, 2)
        self.match('Alpha', 'Green', 2, 0)
        rows = self.call('GET', '/league')['standings']
        self.assertEqual([r['team'] for r in rows[:4]], ['Zulu', 'charlie', 'Delta', 'Alpha'])

    def test_concurrent_entries_and_removal(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            ids = list(pool.map(lambda i: self.match('Gold', 'Silver', i, 0), range(12)))
        self.assertEqual(len(set(ids)), 12)
        league = self.call('GET', '/league')
        self.assertEqual([m['id'] for m in league['matches']], sorted(ids, reverse=True))
        self.assertEqual(league['standings'][0]['points'], 34)
        for mid in ids:
            self.call('DELETE', f'/matches/{mid}')
        self.assertEqual(self.call('GET', '/league')['standings'], [])
        self.call('POST', '/exports', 409)

    def test_restart_rotates_key_and_recovers_interrupted_export(self):
        self.match('Gold', 'Silver')
        path, pdf = self.report()
        old_key = self.key
        self.stop(self.process)
        interrupted = '0'*32
        with sqlite3.connect(self.db) as db:
            db.execute("insert into exports values(?, 'pending', null)", (interrupted,))
        self.launch()
        self.call('GET', '/league', 401, key=old_key)
        self.assertEqual(len(self.call('GET', '/league')['matches']), 1)
        self.assertEqual(self.call('GET', path), pdf)
        self.assertEqual(self.call('GET', '/exports/'+interrupted, 500), 'failed')
        self.assertTrue(self.report()[1].startswith(b'%PDF-'))

    def test_only_latest_25_reports_retained(self):
        self.match('Gold', 'Silver')
        paths = [self.report()[0] for _ in range(26)]
        self.call('GET', paths[0], 404)
        for path in paths[1:]:
            self.assertTrue(self.call('GET', path).startswith(b'%PDF-'))

    def test_multipage_report(self):
        for i in range(0, 62, 2):
            self.match(f'Club {i:02}', f'Club {i+1:02}')
        _, pdf = self.report()
        self.assertEqual(len(re.findall(rb'/Type\s*/Page\b', pdf)), 3)
        if shutil.which('pdftotext'):
            text = subprocess.check_output(['pdftotext', '-layout', '-', '-'], input=pdf).decode()
            self.assertEqual(re.findall(r'Club (\d\d)', text), [f'{i:02}' for i in range(62)])
            self.assertEqual(re.findall(r'Page (\d+)', text), ['1', '2', '3'])


if __name__ == '__main__':
    unittest.main()

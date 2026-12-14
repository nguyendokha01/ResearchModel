"""POST /api/paper/delete (Library "Xóa bài"): guards, writer lock, reversible move, Mine/ untouched."""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from . import test_core as fixtures
from kbsys import config, db, workflow


class WebDeleteTests(unittest.TestCase):
    setUp = fixtures.Demo3Tests.setUp
    tearDown = fixtures.Demo3Tests.tearDown

    def post(self, body, headers=None):
        """(status, json) of POST /api/paper/delete against a throw-away server."""
        import web
        server = web.Server(('127.0.0.1', 0), web.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        hdr = {'Content-Type': 'application/json', **({'X-KB-Token': web.TOKEN} if headers is None else headers)}
        req = urllib.request.Request(f'http://127.0.0.1:{server.server_port}/api/paper/delete',
                                     data=json.dumps(body).encode(), headers=hdr, method='POST')
        try:
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, json.load(r)
            except urllib.error.HTTPError as e:
                return e.code, json.load(e)
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def add_notes(self):
        vault = config.vault_dir('one')
        (vault / 'Papers').mkdir()
        note = vault / 'Papers' / 'Test note.md'
        note.write_text('---\ntitle: x\n---\nMy own words stay.\n', encoding='utf-8')
        mine = vault / 'Mine' / 'Ideas' / 'Idea.md'
        mine.parent.mkdir(parents=True)
        mine.write_bytes(b'my idea\n')
        meta = db.read_json(self.folder / 'metadata.json')
        meta['note_name'] = 'Test note'
        db.write_json(self.folder / 'metadata.json', meta)
        db.reload_paper(self.con, self.pid)
        self.con.commit()
        return note, mine

    def test_refused_without_token_or_with_bad_host_and_nothing_moves(self):
        self.assertTrue(config.STORE.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()))
        self.assertEqual(self.post({'paper_id': self.pid}, headers={})[0], 403)
        import web
        self.assertEqual(self.post({'paper_id': self.pid}, headers={'X-KB-Token': web.TOKEN, 'Host': 'evil.test'})[0], 403)
        self.assertEqual(self.post({'paper_id': self.pid}, headers={'X-KB-Token': 'wrong'})[0], 403)
        self.assertTrue(self.folder.is_dir())
        self.assertFalse((config.STORE / 'removed').exists())

    def test_bad_or_unknown_id_is_a_clean_error(self):
        self.assertTrue(config.STORE.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()))
        for body in ({}, {'paper_id': 5}, {'paper_id': '../x'}, {'paper_id': 'a/b'}, {'paper_id': ''}):
            code, data = self.post(body)
            self.assertEqual(code, 400, body)
            self.assertIn('Mã bài', data['error'])
        code, data = self.post({'paper_id': 'nobody2026_none_abcd'})
        self.assertEqual((code, data['error']), (400, 'Không có bài này trong thư viện'))
        self.assertTrue(self.folder.is_dir())

    def test_writer_busy_is_refused_in_vietnamese_and_nothing_moves(self):
        self.assertTrue(config.STORE.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()))
        with workflow.writer_lock():
            code, data = self.post({'paper_id': self.pid})
        self.assertEqual(code, 409)
        self.assertIn('đang có việc khác', data['error'].lower())
        self.assertTrue(self.folder.is_dir())
        self.assertIsNotNone(self.con.execute('SELECT 1 FROM papers WHERE paper_id=?', (self.pid,)).fetchone())

    def test_running_library_job_is_refused_and_nothing_moves(self):
        self.assertTrue(config.STORE.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()))
        from kbsys import library
        saved = dict(library._JOB)
        library._JOB.update(running=True, action='analyze')
        try:
            code, data = self.post({'paper_id': self.pid})
        finally:
            library._JOB.update(saved)
        self.assertEqual(code, 409)
        self.assertIn('analyze', data['error'])
        self.assertTrue(self.folder.is_dir())
        self.assertFalse((config.STORE / 'removed').exists())

    def test_good_request_moves_paper_reversibly_with_manifest_and_leaves_mine(self):
        self.assertTrue(config.STORE.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()))
        note, mine = self.add_notes()
        code, data = self.post({'paper_id': self.pid})
        self.assertEqual(code, 200, data)
        self.assertEqual(data['paper_id'], self.pid)
        staged = config.ROOT / data['moved_to']
        self.assertTrue(staged.is_dir() and staged.parent == config.STORE / 'removed')
        manifest = json.loads((staged / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['paper_id'], self.pid)
        moved_from = {Path(m['from']).resolve() for m in manifest['moved']}
        self.assertIn(self.folder.resolve(), moved_from)
        self.assertIn(note.resolve(), moved_from)
        self.assertFalse(self.folder.exists())
        self.assertTrue(any(p.read_text(encoding='utf-8').endswith('My own words stay.\n')
                            for p in staged.rglob('Test note.md')))     # human text kept whole in removed/
        self.assertEqual(mine.read_bytes(), b'my idea\n')                # Mine/ untouched
        con = db.connect()
        try:
            self.assertIsNone(con.execute('SELECT 1 FROM papers WHERE paper_id=?', (self.pid,)).fetchone())
        finally:
            con.close()

    def test_delete_also_moves_the_papers_stage_records_and_the_cards_citing_it(self):
        """NP.1 rerun: a re-added paper must not find its old stage records or cards (they would come back current)."""
        self.assertTrue(config.STORE.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()))
        from kbsys import manage
        own = workflow.checkpoint_path('quality', self.pid)
        other = workflow.checkpoint_path('quality', 'other2026_paper_abcd')
        own.parent.mkdir(parents=True, exist_ok=True)
        db.write_json(own, {'stage': 'quality', 'scope': self.pid, 'status': 'done'})
        db.write_json(other, {'stage': 'quality', 'scope': 'other2026_paper_abcd', 'status': 'done'})
        cards = config.STORE / 'node_cards' / 'one'
        cards.mkdir(parents=True)
        sid, other_sid = f'{self.pid}:S0001', 'other2026_paper_abcd:S0001'
        quote = lambda s: {s: {'sentence_id': s, 'paper_id': s.split(':')[0], 'text': 'x'}}
        citing, listing = cards / 'local_cites.json', cards / 'local_lists.json'
        db.write_json(citing, {'status': 'accepted', 'paper_ids': [self.pid],
                               'card': {'fields': {'a': {'text': 'x', 'sentence_ids': [sid]}}, 'quotes': quote(sid)}})
        # lists the paper in its inventory but cites only another paper: still a valid card after the delete
        db.write_json(listing, {'status': 'accepted', 'paper_ids': [self.pid, 'other2026_paper_abcd'],
                                'card': {'fields': {'a': {'text': 'x', 'sentence_ids': [other_sid]}}, 'quotes': quote(other_sid)}})
        vectors = config.STORE / 'embeddings' / 'papers' / f'{self.pid}.npz'  # vectors._paper_file (was never moved)
        vectors.parent.mkdir(parents=True)
        vectors.write_bytes(b'x')
        result = manage.delete_paper(self.con, self.pid)
        manifest = json.loads((config.ROOT / result['moved_to'] / 'manifest.json').read_text(encoding='utf-8'))
        moved_from = {Path(m['from']).resolve() for m in manifest['moved']}
        self.assertIn(own.resolve(), moved_from)
        self.assertIn(citing.resolve(), moved_from)
        self.assertIn(vectors.resolve(), moved_from)
        self.assertFalse(own.exists() or citing.exists() or vectors.exists())
        self.assertTrue(other.exists() and listing.exists())

    def test_cli_remove_paper_refused_while_another_writer_holds_the_lock(self):
        """CONTRACTS: `kb.py remove-paper` runs under the writer lock (it is not in kb.main's readonly set)."""
        self.assertTrue(config.STORE.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()))
        import sys
        from unittest.mock import patch
        import kb
        held, release = threading.Event(), threading.Event()

        def other_writer():
            with workflow.writer_lock():
                held.set()
                release.wait(10)
        thread = threading.Thread(target=other_writer)
        thread.start()
        held.wait(5)
        try:
            with patch.object(sys, 'argv', ['kb.py', 'remove-paper', self.pid]), self.assertRaises(SystemExit) as stop:
                kb.main()
        finally:
            release.set()
            thread.join()
        self.assertIn('Another writer', str(stop.exception.code))
        self.assertTrue(self.folder.is_dir())
        self.assertFalse((config.STORE / 'removed').exists())

    def test_delete_moves_registry_note_attachments_and_whole_source_folder(self):
        """NP.1 round 2: Registry/Papers/<id>.md, <V>/_Attachments/<id>/ and an empty sources/active/<id>/ were left."""
        self.assertTrue(config.STORE.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()))
        from kbsys import manage
        registry = config.VAULTS_DIR / 'Registry' / 'Papers' / f'{self.pid}.md'
        attachments = config.vault_dir('one') / '_Attachments' / self.pid
        source_dir = config.ROOT / 'sources' / 'active' / self.pid
        for path in (registry, attachments / 'fig1.png', source_dir / 'paper.pdf', source_dir / 'supplement.docx'):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'x')
        meta = db.read_json(self.folder / 'metadata.json')
        meta['source_files'] = [{'path': str(source_dir / 'paper.pdf'), 'status': 'active', 'role': 'main', 'sha256': 'a' * 64}]
        db.write_json(self.folder / 'metadata.json', meta)
        db.reload_paper(self.con, self.pid)
        self.con.commit()
        result = manage.delete_paper(self.con, self.pid)
        staged = config.ROOT / result['moved_to']
        manifest = json.loads((staged / 'manifest.json').read_text(encoding='utf-8'))
        moved_from = {Path(m['from']).resolve() for m in manifest['moved']}
        for gone in (registry, attachments, source_dir):
            self.assertFalse(gone.exists(), gone)
            self.assertIn(gone.resolve(), moved_from)
        self.assertNotIn((source_dir / 'paper.pdf').resolve(), moved_from)  # moved inside its folder, once
        self.assertEqual(len(list(staged.rglob('supplement.docx'))), 1)      # nothing lost, all reversible

    def test_cli_remove_paper_refused_while_a_library_job_of_another_process_runs(self):
        """The CLI is another process: it must see a running Library-page job (job_last.json, live pid)."""
        self.assertTrue(config.STORE.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()))
        import os
        import subprocess
        import sys
        from unittest.mock import patch
        import kb
        from kbsys import library
        marker = config.STORE / 'workflow' / 'job_last.json'
        workflow.atomic_json(marker, {'running': True, 'action': 'analyze', 'vault': 'one', 'pid': os.getpid()})
        with patch.object(sys, 'argv', ['kb.py', 'remove-paper', self.pid]), self.assertRaises(SystemExit) as stop:
            kb.main()
        self.assertIn('analyze', str(stop.exception.code))
        self.assertTrue(self.folder.is_dir())
        self.assertFalse((config.STORE / 'removed').exists())
        dead = subprocess.run([sys.executable, '-c', 'import os; print(os.getpid())'], capture_output=True, text=True)
        workflow.atomic_json(marker, {'running': True, 'action': 'analyze', 'pid': int(dead.stdout)})  # app was closed
        self.assertIsNone(library.running_job())
        seen = []
        saved = dict(library._JOB)
        library._JOB.update(running=True, action='connect', vault='one')
        try:  # the Library worker writes the marker before any work, and clears it at the end
            with patch('kbsys.pipeline.run', lambda *a, **k: seen.append(db.read_json(marker)) or []):
                library._worker('connect', 'one', {})
        finally:
            library._JOB.update(saved)
        self.assertEqual((seen[0]['running'], seen[0]['action'], seen[0]['pid']), (True, 'connect', os.getpid()))
        self.assertFalse(db.read_json(marker)['running'])

    def test_alive_counts_an_access_denied_process_as_alive(self):
        """Windows OpenProcess fails with access denied for a protected process (pid 4, System): it exists, so it counts."""
        self.assertTrue(config.STORE.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()))
        import os
        from kbsys import library
        if os.name != 'nt':
            self.skipTest('Windows only')
        self.assertTrue(library._alive(4))


if __name__ == '__main__':
    unittest.main(verbosity=2)

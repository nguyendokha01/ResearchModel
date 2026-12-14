"""Behavioral tests in temporary stores, never in the researcher's library."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from kbsys import answer, config, db, evidence, mcp_server, neural, notes, pipeline, structure, workflow, vectors

class Demo3Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='demo3-test-')
        self.root = Path(self.temp.name)
        self.saved = {k: getattr(config, k) for k in ('ROOT', 'CONFIG_DIR', 'STORE', 'DB_PATH', 'PAPERS_DIR', 'LOGS_DIR', 'CACHE_DIR', 'VAULTS_DIR', 'REVIEW_PENDING')}
        mapping = {'ROOT': self.root, 'CONFIG_DIR': self.root / 'config', 'STORE': self.root / 'knowledge_store',
                   'DB_PATH': self.root / 'knowledge_store/library.db', 'PAPERS_DIR': self.root / 'knowledge_store/papers',
                   'LOGS_DIR': self.root / 'knowledge_store/logs', 'CACHE_DIR': self.root / 'knowledge_store/cache',
                   'VAULTS_DIR': self.root / 'vaults', 'REVIEW_PENDING': self.root / 'review/pending'}
        for k, v in mapping.items():
            setattr(config, k, v)
        config.CONFIG_DIR.mkdir()
        (config.CONFIG_DIR / 'ai.yaml').write_text('ai:\n  provider: mcp_agent\n', encoding='utf-8')
        for v in ('one', 'two'):
            config.vault_dir(v).mkdir(parents=True)
            (config.vault_dir(v) / 'Home.md').write_text(f'# {v}\n', encoding='utf-8')  # what create_vault writes
        self.con = db.connect()
        self.pid = 'test2026_example_abcd'
        self.folder = db.paper_dir(self.pid)
        self.rows = []
        samples = [('introduction', 'Reactive oxygen species (ROS) may affect the test model.'),
                   ('introduction', 'ROS seems to increase survival in the example model.'),
                   ('methods', 'The example protocol used 5 mg for 2 hours.'),
                   ('methods', 'The cells were then washed and incubated for 3 hours.'),
                   ('discussion', 'Compared with earlier observations, the effect was slightly stronger.'),
                   ('conclusion', 'This finding might support further experiments.')]
        for i, (section, text) in enumerate(samples, 1):
            self.rows.append({'sentence_id': f'{self.pid}:S{i:04d}', 'seq': i, 'passage_id': f'{self.pid}:{i:04d}',
                              'page': 1, 'section': section, 'subsection': 'Example protocol' if section == 'methods' else None,
                              'kind': 'text', 'source': 'main', 'text': text, 'start': 0, 'end': len(text), 'citations': [], 'mentions': []})
        meta = {'paper_id': self.pid, 'title': 'Artificial test example', 'year': 2026, 'vaults': ['one'],
                'authors': [], 'source_files': [], 'evidence_type': 'primary_research', 'extraction_version': 2}
        db.write_json(self.folder / 'metadata.json', meta)
        db.write_jsonl(self.folder / 'sentences.jsonl', self.rows)
        db.write_jsonl(self.folder / 'passages.jsonl', [{'passage_id': s['passage_id'], 'seq': s['seq'], 'page': 1,
                       'section': s['section'], 'kind': 'text', 'text': s['text']} for s in self.rows])
        db.load_paper(self.con, self.pid)
        self.con.commit()
        self.semantic = patch('kbsys.vectors.index_ready', return_value=False)
        self.semantic.start()
        self.html_dir = patch.object(answer, 'OUTPUT_DIR', self.root / 'output' / 'answers')   # U10b: never the real output/
        self.html_dir.start()

    def tearDown(self):
        self.html_dir.stop()
        self.semantic.stop()
        self.con.close()
        for k, v in self.saved.items():
            setattr(config, k, v)
        self.temp.cleanup()

    def test_full_inventory_keeps_methods_order_qualifiers_and_missing_wh(self):
        r = structure.build(self.pid)
        ros = next(a for a in r['abbreviations'] if a['short'] == 'ROS')
        self.assertEqual(ros['definitions'][0]['text'], 'Reactive oxygen species')
        self.assertEqual(len(ros['sentence_ids']), 2)
        self.assertEqual(r['methods'][0]['ordered_sentence_ids'], [s['sentence_id'] for s in self.rows[2:4]])
        self.assertEqual(r['coverage']['required'], 6)
        self.assertEqual(len(r['coverage']['uncovered']), 6)
        self.assertTrue(all(v is None for v in r['introduction_wh'].values()))
        self.assertEqual(len(r['discussion_comparisons']), 1)
        self.assertEqual(len(r['uncertainty']), 4)

    def test_validator_accepts_newer_extraction_version_rejects_older(self):
        meta = db.read_json(self.folder / 'metadata.json')
        for version, ok in ((3, True), (1, False)):
            db.write_json(self.folder / 'metadata.json', {**meta, 'extraction_version': version})
            if ok:
                self.assertIn(f'{self.pid}:S0001', evidence.PaperContext(self.con, self.pid).sentences)
            else:
                with self.assertRaises(ValueError):
                    evidence.PaperContext(self.con, self.pid)

    def test_wh_profile_rejects_forged_id_and_number(self):
        def payload(text, ids):
            return {'answers': {k: {'text': text, 'sentence_ids': ids} for k in structure.WH}}
        r = structure.submit_profile(self.con, self.pid, payload('There were 900 subjects.', [self.rows[0]['sentence_id']]), 'test')
        self.assertFalse(r['ok'])
        self.assertFalse((self.folder / 'section_profile.json').exists())
        r = structure.submit_profile(self.con, self.pid, payload('Example answer', ['foreign:S0001']), 'test')
        self.assertFalse(r['ok'])
        good = {'answers': {k: {'text': None, 'reason': 'Not supplied by this Introduction.'} for k in structure.WH}}
        good.update({k: structure.prepare(self.pid)[k] for k in ('source_sha256', 'revision_of')})
        good['answers']['what'] = {'text': self.rows[0]['text'], 'sentence_ids': [self.rows[0]['sentence_id']]}
        with self.assertRaisesRegex(workflow.Refused, 'fix_limit'):  # two failed submits: one try plus one fix round
            structure.submit_profile(self.con, self.pid, good, 'test')
        r = structure.submit_profile(self.con, self.pid, good, 'test', redo=True)
        self.assertTrue(r['ok'])
        self.assertEqual(r['answers']['what']['quotes'][0]['text'], self.rows[0]['text'])
        self.rows[0]['text'] += ' Updated.'
        db.write_jsonl(self.folder / 'sentences.jsonl', self.rows)
        self.assertEqual(structure.build(self.pid)['profile_status'], 'missing_or_stale')

    def test_cache_restarts_detects_output_tampering_and_input_change(self):
        source, dest = self.root / 'in.txt', self.root / 'out.txt'
        source.write_text('one')
        calls = []
        def op():
            calls.append(True)
            dest.write_text(source.read_text())
            return {'ok': True}
        a = workflow.checkpoint('test', 'x', [source], [dest], op)
        b = workflow.checkpoint('test', 'x', [source], [dest], op)
        self.assertEqual(a['status'], 'done')
        self.assertTrue(b['cache_hit'])
        dest.write_text('tampered')
        self.assertFalse(workflow.checkpoint('test', 'x', [source], [dest], op)['cache_hit'])
        source.write_text('two')
        workflow.checkpoint('test', 'x', [source], [dest], op)
        self.assertEqual(len(calls), 3)

    def test_waiting_error_and_interrupted_steps_are_not_cached(self):
        p = self.root / 'out'
        p.write_text('placeholder')
        for _ in range(2):
            r = workflow.checkpoint('wait', 'x', [], [p], lambda: {'waiting': True})
            self.assertFalse(r['cache_hit'])
            self.assertEqual(r['status'], 'waiting')
        with self.assertRaisesRegex(ValueError, 'broken'):
            workflow.checkpoint('fail', 'x', [], [p], lambda: {'error': 'broken'})
        self.assertTrue(any(r['status'] == 'failed' for r in workflow.status()))
        r = workflow.checkpoint('empty', 'x', [], [self.root / 'missing'], lambda: {})
        self.assertEqual(r['status'], 'waiting')

    def test_workflow_status_is_a_bounded_summary_and_full_keeps_the_detail(self):
        # MCP workflow_status returned ~5.9 MB (every `result` and fingerprint, 2026-11-30): one row per checkpoint, bounded
        ok = self.root / 'ok'
        ok.write_text('x')
        big = lambda: {'blob': 'x' * 500_000}
        workflow.checkpoint('big', 'done', [], [ok], big)
        workflow.checkpoint('big', 'wait', [], [self.root / f'gone{i}' for i in range(25)], big)
        with self.assertRaises(ValueError):
            workflow.checkpoint('big', 'fail', [], [ok], lambda: {'error': 'e' * 1000})
        folder = config.STORE / 'workflow'
        workflow.atomic_json(folder / 'job_last.json', {'running': False, 'action': 'connect', 'vault': 'one', 'log': ['x'], 'result': big()})
        (folder / 'bad.json').write_text('{broken', encoding='utf-8')
        rows = mcp_server.call_tool(self.con, config.load(), 'workflow_status', {})
        self.assertLess(len(json.dumps(rows, ensure_ascii=False)), 6000)
        self.assertFalse({'result', 'output_fingerprints', 'output_paths', 'input_sha256', 'log'} & {k for r in rows for k in r})
        by = {r.get('scope') or r['file']: r for r in rows}
        done, wait, fail = by['done'], by['wait'], by['fail']
        self.assertEqual((done['stage'], done['status'], done['missing_outputs']), ('big', 'done', []))
        self.assertTrue(done['started'] and done['ended'])
        self.assertEqual(done['file'], workflow.checkpoint_path('big', 'done').name)
        self.assertEqual(wait['status'], 'waiting')
        self.assertEqual((len(wait['missing_outputs']), wait['missing_outputs_total']), (10, 25))
        self.assertEqual(fail['status'], 'failed')
        self.assertTrue(fail['error'].startswith('ValueError: eee') and len(fail['error']) <= 300)
        self.assertEqual((by['job_last.json']['action'], by['job_last.json']['running']), ('connect', False))
        self.assertEqual(by['bad.json']['status'], 'invalid')
        full = next(r for r in workflow.status(full=True) if r.get('scope') == 'done')
        self.assertEqual(len(full['result']['blob']), 500_000)
        self.assertIn('output_fingerprints', full)

    def test_writer_lock_excludes_other_process_identity(self):
        with workflow.writer_lock('test'):
            with workflow.writer_lock('test'):
                self.assertTrue(True)  # nested same thread is safe
            # Simulate a different execution identity; an existing O_EXCL lock blocks it.
            with patch.object(workflow._LOCAL, 'held', set()):
                with self.assertRaisesRegex(ValueError, 'Another writer'):
                    with workflow.writer_lock('test'):
                        self.fail('must not enter')
        with workflow.writer_lock('test'):
            pass

    def test_markdown_search_real_links_backlinks_isolation_and_update(self):
        v = config.vault_dir('one')
        # hops follow knowledge edges only (kb:auto block of a result / claim note -> node note): A -> B <- C
        auto = notes.AUTO_START + '\n[[B]]\n' + notes.AUTO_END + '\n'
        (v / 'Concepts').mkdir()
        (v / 'A.md').write_text('---\ntype: result\nid: p1:E0001\n---\nROS context\n' + auto, encoding='utf-8')
        (v / 'Concepts' / 'B.md').write_text('Protocol [[C]]', encoding='utf-8')
        (v / 'C.md').write_text('---\ntype: claim\nid: p1:E0002\n---\nLast note\n' + auto, encoding='utf-8')
        (config.vault_dir('two') / 'Private.md').write_text('ROS secret', encoding='utf-8')
        result = neural.search('one', 'ROS', hops=2)
        self.assertEqual({n['path'] for n in result['nodes']}, {'A.md', 'Concepts/B.md', 'C.md'})
        self.assertEqual(neural.refresh('one')['updated'], 0)
        (v / 'A.md').write_text('New topic [[B]]', encoding='utf-8')
        self.assertEqual(neural.search('one', 'ROS')['nodes'], [])
        (v / 'C.md').unlink()
        result = neural.search('one', 'Protocol', hops=1)
        self.assertEqual(result['edges'], [])  # the missing link is a navigation edge: not expanded, not listed
        con = neural._cache('one')  # the removal still re-resolves B's link to missing and drops C's own edges
        try:
            self.assertEqual([r[0] for r in con.execute("SELECT status FROM edges WHERE source='Concepts/B.md'")], ['missing'])
            self.assertEqual(con.execute("SELECT COUNT(*) FROM edges WHERE source='C.md'").fetchone()[0], 0)
        finally:
            con.close()
        with self.assertRaises(ValueError):
            neural.read_note('one', '../two/Private.md')
        with self.assertRaises(ValueError):
            neural.search('../two', 'ROS')

    def test_ambiguous_wikilinks_do_not_guess(self):
        v = config.vault_dir('one')
        for folder in ('X', 'Y'):
            (v / folder).mkdir()
            (v / folder / 'Same.md').write_text('A concept')
        (v / 'Seed.md').write_text('Unique [[Same]]')
        r = neural.search('one', 'Unique',hops=1)
        self.assertEqual(len(r['nodes']), 1)
        self.assertEqual(r['edges'], [])  # an ambiguous link is a navigation edge: never followed, never listed
        con = neural._cache('one')
        try:
            self.assertEqual([x[0] for x in con.execute("SELECT status FROM edges WHERE source='Seed.md'")], ['ambiguous'])
        finally:
            con.close()

    def test_saved_snapshot_rejects_stale_note_and_fake_evidence(self):
        p = config.vault_dir('one') / 'Topic.md'
        p.write_text('ROS example')
        prepared = neural.prepare(self.con, config.load(), 'one', 'ROS')
        r = neural.check(self.con, prepared['ticket'], {'answer': [{'text': 'The source may affect the test model.', 'evidence': [1]}]})
        self.assertEqual(r['answer'][0]['check'], 'ok')
        prepared['items'][0]['text'] = '900 subjects'
        r = neural.check(self.con, prepared['ticket'], {'answer': [{'text': '900 subjects.', 'evidence': [1]}]})
        self.assertNotEqual(r['answer'][0]['check'], 'ok')
        p.write_text('Changed source')
        with self.assertRaisesRegex(ValueError, 'Note changed'):
            neural.check(self.con, prepared['ticket'], {'answer': []})

    def test_protocol_comparison_keeps_exact_source_and_sequence(self):
        r = structure.compare_methods(self.con, 'one', 'protocol')
        self.assertEqual(len(r['records']), 1)
        self.assertEqual(r['records'][0]['source'][0]['text'], self.rows[2]['text'])
        self.assertEqual(structure.compare_methods(self.con, 'two')['records'], [])

    def test_saved_snapshot_rejects_changed_provenance_without_text_change(self):
        prepared = neural.prepare(self.con, config.load(), 'one', 'ROS')
        self.con.execute('UPDATE sentences SET section=? WHERE sentence_id=?', ('discussion', self.rows[0]['sentence_id']))
        self.con.commit()
        with self.assertRaisesRegex(ValueError, 'metadata changed'):
            neural.check(self.con, prepared['ticket'], {'answer': []})

    def test_done_evidence_still_waits_for_structured_profiles(self):
        db.write_json(self.folder / 'analysis_state.json', {'status': 'done'})
        db.write_jsonl(self.folder / 'evidence.jsonl', [])
        cfg = config.load()
        cfg['analysis'] = {'require_structured_profiles': True}
        with patch('kbsys.analysis_runner.analyze_paper') as runner:
            result = pipeline.run(self.con, cfg, 'one', 'analyze', say=lambda *a: None)
            runner.assert_not_called()
        self.assertEqual(result[0]['status'], 'waiting')
        task = structure.prepare(self.pid)
        structure.submit_profile(self.con, self.pid, {'source_sha256': task['source_sha256'], 'revision_of': task['revision_of'],
            'answers': {k: {'text': None, 'reason': 'Not specified in this artificial example.'} for k in structure.WH}}, 'test')
        task = structure.prepare_protocol(self.pid)
        ids = [s['sentence_id'] for s in self.rows[2:4]]
        structure.submit_protocol(self.con, self.pid, {'source_sha256': task['source_sha256'], 'revision_of': task['revision_of'],
            'protocols': [{'name': 'example protocol', 'sentence_ids': ids, 'details': [], 'steps': [{'sentence_ids': [sid]} for sid in ids]}]}, 'test')
        self.assertTrue(structure.completion(self.pid)['complete'])
        result = pipeline.run(self.con, cfg, 'one', 'analyze', say=lambda *a: None)
        self.assertEqual(result[0]['status'], 'done')

    def test_vector_resume_repairs_missing_and_tampered_arrays_and_model_change(self):
        import numpy as np
        from contextlib import ExitStack
        from unittest.mock import Mock
        folder = config.STORE / 'embeddings'
        model = folder / 'model'
        model.mkdir(parents=True)
        (model / vectors.MODEL_FILE).write_bytes(b'isolated model fixture')
        (model / 'tokenizer.json').write_text('{}')
        fake = Mock()
        fake.encode.side_effect = lambda texts: np.ones((len(texts), vectors.DIM), dtype=np.float32) * .1
        with ExitStack() as stack:
            for key, value in {'EMB_DIR': folder, 'MODEL_DIR': model, 'PAPER_VECS': folder / 'papers', 'INDEX_JSON': folder / 'index.json'}.items():
                stack.enter_context(patch.object(vectors, key, value))
            stack.enter_context(patch.object(vectors, 'encoder', return_value=fake))
            run = lambda: pipeline.run(self.con, config.load(), 'one', 'vectors', say=lambda *a: None)[0]
            first = run()
            self.assertEqual(first['status'], 'done')
            self.assertTrue(run()['cache_hit'])
            matrix = folder / db.read_json(vectors.INDEX_JSON)['file']
            matrix.unlink()
            self.assertFalse(run()['cache_hit'])
            matrix = folder / db.read_json(vectors.INDEX_JSON)['file']
            np.save(matrix, np.zeros((6, vectors.DIM), dtype=np.int8))
            self.assertFalse(run()['cache_hit'])
            matrix = folder / db.read_json(vectors.INDEX_JSON)['file']
            self.assertTrue(np.load(matrix).any())
            cache = vectors._paper_file(self.pid)
            with np.load(cache, allow_pickle=False) as data:
                altered = {k: data[k] for k in data.files}
            altered['vecs'] = np.zeros_like(altered['vecs'])
            np.savez(cache, **altered)
            calls = fake.encode.call_count
            self.assertFalse(run()['cache_hit'])
            self.assertGreater(fake.encode.call_count, calls)
            calls = fake.encode.call_count
            (model / vectors.MODEL_FILE).write_bytes(b'a changed isolated model fixture')
            self.assertFalse(run()['cache_hit'])
            self.assertGreater(fake.encode.call_count, calls)
            self.assertTrue(run()['cache_hit'])

    def test_protocol_profile_checks_values_order_and_coverage(self):
        a, b = self.rows[2:4]
        good = {'protocols': [{'name': 'example protocol', 'sentence_ids': [a['sentence_id']],
                'details': [{'field': 'dose', 'value': '5 mg', 'sentence_ids': [a['sentence_id']]}],
                'steps': [{'sentence_ids': [a['sentence_id']]}, {'sentence_ids': [b['sentence_id']]}]}]}
        good.update({k: structure.prepare_protocol(self.pid)[k] for k in ('source_sha256', 'revision_of')})
        r = structure.submit_protocol(self.con, self.pid, good, 'test')
        self.assertTrue(r['ok'])
        self.assertEqual(r['protocols'][0]['steps'][1]['quotes'][0]['text'], b['text'])
        partial = json.loads(json.dumps(good))
        partial['protocols'][0]['details'][0]['value'] = '5 m'
        with self.assertRaisesRegex(workflow.Refused, 'accepted_final'):  # an accepted profile is final
            structure.submit_protocol(self.con, self.pid, partial, 'test')
        with self.assertRaisesRegex(ValueError, 'not present'):
            structure.submit_protocol(self.con, self.pid, partial, 'test', redo=True)
        bad = json.loads(json.dumps(good))
        bad['protocols'][0]['details'][0]['value'] = '900 mg'
        with self.assertRaisesRegex(ValueError, 'not present'):
            structure.submit_protocol(self.con, self.pid, bad, 'test', redo=True)
        bad = json.loads(json.dumps(good))
        bad['protocols'][0]['steps'].reverse()
        with self.assertRaisesRegex(ValueError, 'preserve'):
            structure.submit_protocol(self.con, self.pid, bad, 'test', redo=True)
        good['protocols'][0]['steps'].pop()
        good.update({k: structure.prepare_protocol(self.pid)[k] for k in ('source_sha256', 'revision_of')})
        r = structure.submit_protocol(self.con, self.pid, good, 'test', redo=True)
        self.assertFalse(r['ok'])
        self.assertEqual(r['coverage_missing'], [b['sentence_id']])

    def test_full_section_policy_requires_plain_intro_and_methods(self):
        (config.CONFIG_DIR / 'ingest.yaml').write_text('analysis:\n  coverage_policy: full_sections\n')
        ctx = evidence.PaperContext(self.con, self.pid)
        required = evidence.required_sentences(ctx)
        self.assertEqual(required, [s['sentence_id'] for s in self.rows])

    def test_profiles_reject_stale_revision_and_source(self):
        task = structure.prepare(self.pid)
        reply = {'source_sha256': task['source_sha256'], 'revision_of': task['revision_of'],
                 'answers': {k: {'text': None, 'reason': 'Not supplied.'} for k in structure.WH}}
        self.assertTrue(structure.submit_profile(self.con, self.pid, reply, 'test')['ok'])
        with self.assertRaisesRegex(ValueError, 'Profile changed'):
            structure.submit_profile(self.con, self.pid, reply, 'stale-agent', redo=True)
        reply['source_sha256'] = 'stale'
        with self.assertRaisesRegex(ValueError, 'Source changed'):
            structure.submit_profile(self.con, self.pid, reply, 'stale-agent', redo=True)

    def test_dynamic_outputs_detect_deleted_artifacts(self):
        source = self.root / 'dynamic-input'
        output_dir = self.root / 'artifacts'
        output_dir.mkdir()
        source.write_text('content')
        calls = []
        def op():
            calls.append(True)
            (output_dir / 'a.txt').write_text(source.read_text())
            return {'ok': True}
        outputs = lambda: list(output_dir.glob('*.txt'))
        workflow.checkpoint('dynamic', 'x', [source], outputs, op)
        (output_dir / 'a.txt').unlink()
        workflow.checkpoint('dynamic', 'x', [source], outputs, op)
        self.assertEqual(len(calls), 2)

    def test_quoted_markdown_search_is_exact_phrase(self):
        v = config.vault_dir('one')
        (v / 'Exact.md').write_text('unique_acceptance_marker')
        (v / 'Other.md').write_text('The marker is unique but different.')
        r = neural.search('one', '"unique_acceptance_marker"', hops=0)
        self.assertEqual([n['path'] for n in r['nodes']], ['Exact.md'])

    def test_weak_qualifiers_cannot_become_declarations(self):
        for word in ('seems to', 'looks like it might', 'may', 'slightly', 'not really', 'we thought it could'):
            text = f'The treatment {word} improves survival.'
            h = {'kind': 'sentence', 'paper_id': self.pid, 'unit_type': None, 'text': text, 'review_paper': False}
            r = answer.check_sentence({'text': 'The treatment improves survival.', 'evidence': [1]}, [h], {})
            self.assertIn('A7', r['problems'], word)
            self.assertTrue(evidence.HEDGE.search(text), word)
        h = {'kind': 'sentence', 'paper_id': self.pid, 'unit_type': None, 'text': 'The treatment may improve survival.', 'review_paper': False}
        self.assertEqual(answer.check_sentence({'text': 'The treatment may improve survival.', 'evidence': [1]}, [h], {})['check'], 'ok')

    def test_pipeline_mcp_waits_instead_of_false_completion(self):
        r = pipeline.run(self.con, config.load(), 'one', 'analyze', say=lambda *x: None)
        self.assertEqual(r[0]['status'], 'waiting')
        self.assertFalse((self.folder / 'evidence.jsonl').exists())

    # ---- NP.2 (docs/plan/NP-new-paper.md "Chỗ hỏng" of paper A)

    def _mcp(self, name, args):
        out = mcp_server.handle(self.con, config.load(), {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                                                          'params': {'name': name, 'arguments': args}})
        self.assertFalse(out['result']['isError'], out)
        return json.loads(out['result']['content'][0]['text'])

    def test_finish_analysis_names_the_profiles_still_waiting(self):
        db.write_json(self.folder / 'metadata.json', {**db.read_json(self.folder / 'metadata.json'),
                                                      'note_name': 'Test 2026 - Artificial test example'})  # as ingest sets it
        self._mcp('add_units', {'paper_id': self.pid, 'units': [{
            'unit_type': 'method_detail', 'sentence_ids': ['S0003'], 'statement': 'The example protocol used 5 mg for 2 hours.',
            'terms': {'methods': ['Example protocol']}}]})
        self._mcp('skip_sentences', {'paper_id': self.pid, 'skipped': [
            {'sentence_id': f'S000{n}', 'reason': 'fixture'} for n in (1, 2, 4, 5, 6)]})
        r = self._mcp('finish_analysis', {'paper_id': self.pid, 'analyst': 'test', 'classification': 'CORE',
                                          'classification_reason': 'Fixture.', 'evidence_type': 'primary_research'})
        self.assertEqual(r['status'], 'done', r)
        self.assertNotIn('Nothing else to do', r['next_step'])
        self.assertIn('get_section_profile', r['next_step'])
        self.assertIn('get_protocol_profile', r['next_step'])
        again = self._mcp('submit_analysis', {'paper_id': self.pid, 'submission': evidence.export_submission(self.pid)})
        self.assertEqual((again['status'], again['errors'][0]['code']), ('refused', 'accepted_final'), again)  # loop stop
        self.assertEqual(evidence.status(self.pid)['status'], 'done')  # nothing written
        db.write_json(evidence._state_path(self.pid), {**evidence.status(self.pid), 'flags': [{'code': 'V14'}]})  # drift: stale
        again = self._mcp('submit_analysis', {'paper_id': self.pid, 'submission': evidence.export_submission(self.pid)})
        self.assertEqual(again['status'], 'done', again)
        self.assertIn('get_section_profile', again['next_step'])  # the sibling route says the same
        import contextlib, io  # review NP.2: and so does the CLI repair route (export-analysis -> submit-analysis)
        import kb
        from types import SimpleNamespace
        draft = self.root / 'draft.json'
        draft.write_text(json.dumps(evidence.export_submission(self.pid)), encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            kb.cmd_submit_analysis(SimpleNamespace(paper_id=self.pid, file=str(draft), dry_run=False, redo=True), config.load(), self.con)
        self.assertIn('get_protocol_profile', json.loads(out.getvalue())['next_step'])

    def test_profile_tools_answer_without_the_whole_paper_inventory(self):
        got = self._mcp('get_section_profile', {'paper_id': self.pid})
        self.assertEqual(set(got['inventory']), {'introduction_wh'})
        a, b = self.rows[2:4]
        reply = {k: structure.prepare_protocol(self.pid)[k] for k in ('source_sha256', 'revision_of')}
        reply['protocols'] = [{'name': 'example protocol', 'sentence_ids': [a['sentence_id']], 'details': [],
                               'steps': [{'sentence_ids': [a['sentence_id']]}, {'sentence_ids': [b['sentence_id']]}]}]
        r = self._mcp('submit_protocol_profile', {'paper_id': self.pid, 'reply': reply})
        self.assertTrue(r['ok'])
        self.assertEqual(r['protocols'], 1)
        self.assertNotIn(b['text'], json.dumps(r, ensure_ascii=False))

    def test_enrichment_reply_format_names_every_field_key(self):
        from kbsys import agent_tasks, relations
        how = agent_tasks.get_task(self.con, 'enrichment', self.pid, 'one')['reply_format']
        for fields in relations.FIELDS.values():
            for field in fields:
                self.assertIn(f'"{field}"', how)

    def test_pending_papers_never_offer_a_review_paper_the_submit_refuses(self):
        """Review 3e9b289: a review paper is final (fix_limit) but list_pending_papers still sent the agent to analyse it."""
        for status, listed in (('needs_fix', True), ('review', False), ('done', False)):
            db.write_json(evidence._state_path(self.pid), {'status': status, 'attempt': 3})
            rows = self._mcp('list_pending_papers', {'vault': 'one'})
            self.assertEqual(any(r['paper_id'] == self.pid for r in rows), listed, status)

    def test_pending_papers_hide_a_done_paper_even_when_v14_stale(self):
        """HT.a5 follow-up: accepted analysis is never offered again; redo is the researcher's `--redo`."""
        for flags in ([{'code': 'V14'}], []):
            db.write_json(evidence._state_path(self.pid), {'status': 'done', 'attempt': 1, 'flags': flags})
            rows = self._mcp('list_pending_papers', {'vault': 'one'})
            self.assertFalse(any(r['paper_id'] == self.pid for r in rows), flags)

    def test_an_ai_task_without_progress_stops_after_one_fix_round(self):
        from kbsys import agent_tasks  # loop stop (researcher 2026-12-14): no paper units to enrich, so nothing changes
        for _ in range(workflow.FIX_LIMIT):
            self.assertFalse(agent_tasks.submit_task(self.con, 'enrichment', self.pid, 'one', {})['ok'])
        with patch.object(agent_tasks, '_submit_task', side_effect=AssertionError('ran past the limit')), \
                self.assertRaisesRegex(workflow.Refused, 'fix_limit'):
            agent_tasks.submit_task(self.con, 'enrichment', self.pid, 'one', {})

    def test_ai_task_list_leaves_out_a_task_past_the_fix_limit(self):
        """HT.a1: list_ai_tasks still offered a task its submit refuses (fix_limit)."""
        from kbsys import agent_tasks, relations
        real = relations.enrich
        listed = lambda: [r['id'] for r in agent_tasks.list_tasks(self.con, 'one', 'enrichment')['enrichment']]
        with patch.object(relations, 'enrich', side_effect=lambda con, pid=None, dry_run=False:
                          {'eligible': 1} if dry_run else real(con, pid)):  # one unit waits; the reply changes nothing
            self.assertEqual(listed(), [self.pid])
            for _ in range(workflow.FIX_LIMIT):
                self.assertFalse(agent_tasks.submit_task(self.con, 'enrichment', self.pid, 'one', {})['ok'])
            self.assertEqual(listed(), [])

    def test_pending_papers_leave_out_profiles_the_submit_refuses(self):
        """HT.a1: a done paper whose waiting profiles are past fix_limit (their submits are refused) was still listed."""
        (config.CONFIG_DIR / 'ingest.yaml').write_text('analysis:\n  require_structured_profiles: true\n', encoding='utf-8')
        db.write_json(evidence._state_path(self.pid), {'status': 'done', 'attempt': 1})
        listed = lambda: any(r['paper_id'] == self.pid for r in self._mcp('list_pending_papers', {'vault': 'one'}))
        self.assertTrue(listed())
        forged = {'answers': {k: {'text': 'Example answer', 'sentence_ids': ['foreign:S0001']} for k in structure.WH}}
        for _ in range(workflow.FIX_LIMIT):
            self.assertFalse(structure.submit_profile(self.con, self.pid, forged, 'test')['ok'])
        self.assertTrue(listed())  # the protocol profile still takes a submit
        for _ in range(workflow.FIX_LIMIT):
            with self.assertRaises(ValueError):
                structure.submit_protocol(self.con, self.pid, {}, 'test')
        self.assertFalse(listed())

    def test_finish_result_names_only_profiles_the_submit_takes(self):
        """HT.a2 (left from HT.a1): after finish/submit the reply still sent the agent to a profile past fix_limit."""
        forged = {'answers': {k: {'text': 'Example answer', 'sentence_ids': ['foreign:S0001']} for k in structure.WH}}
        for _ in range(workflow.FIX_LIMIT):
            self.assertFalse(structure.submit_profile(self.con, self.pid, forged, 'test')['ok'])
        r = mcp_server._with_profiles(self.pid, {'status': 'done', 'next_step': 'Stored.'})
        self.assertNotIn('get_section_profile', r['next_step'])
        self.assertIn('get_protocol_profile', r['next_step'])

    def _refuse_profiles(self, wh=True):
        """FIX_LIMIT failed submits of the WH profile (wh) or of the protocol profile: its submit is then refused."""
        forged = {'answers': {k: {'text': 'Example answer', 'sentence_ids': ['foreign:S0001']} for k in structure.WH}}
        for _ in range(workflow.FIX_LIMIT):
            if wh:
                self.assertFalse(structure.submit_profile(self.con, self.pid, forged, 'test')['ok'])
            else:
                with self.assertRaises(ValueError):
                    structure.submit_protocol(self.con, self.pid, {}, 'test')

    def test_analyze_result_names_only_profiles_the_submit_takes(self):
        """HT.a6 (final review): `_analyze_one` still named a profile its submit refuses (fix_limit)."""
        db.write_json(self.folder / 'analysis_state.json', {'status': 'done'})
        analyze = lambda: pipeline._analyze_one(self.con, 'one', self.pid, None, lambda *a: None,
                                                {'analysis': {'require_structured_profiles': True}})
        self._refuse_profiles()
        r = analyze()
        self.assertEqual((r['waiting'], r['profiles']['pending']), (True, ['protocols']))
        self.assertNotIn('section_profile', r['message'])
        self.assertIn('protocol_profile', r['message'])
        self._refuse_profiles(wh=False)
        r = analyze()
        self.assertEqual((r['waiting'], r['profiles']['pending']), (True, []))  # incomplete, no AI work
        self.assertIn('protocol_profile', r['message'])  # ...but the stuck paper says why: refused, needs --redo
        self.assertIn('--redo', r['message'])
        self.assertIn('fix_limit', r['message'])

    def test_pending_paper_row_names_only_profiles_the_submit_takes(self):
        """HT.a6 (final review): a list_pending_papers row still showed a profile its submit refuses as pending."""
        (config.CONFIG_DIR / 'ingest.yaml').write_text('analysis:\n  require_structured_profiles: true\n', encoding='utf-8')
        db.write_json(evidence._state_path(self.pid), {'status': 'done', 'attempt': 1})
        self._refuse_profiles()
        rows = [r for r in self._mcp('list_pending_papers', {'vault': 'one'}) if r['paper_id'] == self.pid]
        self.assertEqual([r['structured_profiles']['pending'] for r in rows], [['protocols']])

    def test_draft_tools_refuse_a_finished_paper(self):
        """HT.a2: add_units / skip_sentences / remove_units still wrote a draft for a done or review paper."""
        unit = {'unit_type': 'method_detail', 'sentence_ids': ['S0003'], 'terms': {'methods': ['Example protocol']},
                'statement': 'The example protocol used 5 mg for 2 hours.'}
        calls = (('add_units', {'units': [unit]}), ('remove_units', {'draft_numbers': [1]}),
                 ('skip_sentences', {'skipped': [{'sentence_id': 'S0001', 'reason': 'fixture'}]}))
        for status, code in (('done', 'accepted_final'), ('review', 'fix_limit')):
            db.write_json(evidence._state_path(self.pid), {'status': status, 'attempt': 3})
            for name, args in calls:
                r = self._mcp(name, {'paper_id': self.pid, **args})
                self.assertEqual((r['status'], r['errors'][0]['code']), ('refused', code), (name, r))
                self.assertEqual(r['errors'], evidence.submit(self.con, self.pid, {})['errors'])  # submit's wording
                self.assertFalse(evidence._draft_path(self.pid).exists(), name)

    def test_structured_ai_runs_only_for_one_named_paper(self):
        """HT.a2: `steps analyze --structured-ai` called the profile AI for every paper of the vault, old ones too."""
        import kb
        from types import SimpleNamespace
        from kbsys import analysis_runner
        run = lambda **kw: pipeline.run(self.con, config.load(), 'one', 'analyze', say=lambda *a: None, structured_ai=True, **kw)
        cli = SimpleNamespace(command='steps', status=False, step='analyze', vault='one', limit=None, structured_ai=True,
                              max_chunks=1, paper=None)
        with patch.object(analysis_runner, 'run_structured', return_value={'status': 'waiting'}) as ai:
            for call in (run, lambda: run(paper_id='not_in_this_vault'), lambda: kb.cmd_demo3(cli, config.load(), self.con)):
                with self.assertRaisesRegex(ValueError, '--paper'):
                    call()
            ai.assert_not_called()
            run(paper_id=self.pid)
            ai.assert_called_once()

    def test_a_code_change_does_not_rerun_a_done_paper_stage(self):
        code = self.root / 'scripts' / 'kbsys' / 'quality.py'
        code.parent.mkdir(parents=True)
        code.write_text('# v1\n', encoding='utf-8')
        say = lambda *x: None
        self.assertEqual(pipeline.run(self.con, config.load(), 'one', 'quality', say=say)[0]['status'], 'done')
        code.write_text('# v2\n', encoding='utf-8')
        self.assertTrue(pipeline.run(self.con, config.load(), 'one', 'quality', say=say)[0]['cache_hit'])
        rows = list(db.read_jsonl(self.folder / 'sentences.jsonl'))
        rows[0]['text'] += ' Changed.'
        db.write_jsonl(self.folder / 'sentences.jsonl', rows)  # the paper's own input still reruns it
        self.assertFalse(pipeline.run(self.con, config.load(), 'one', 'quality', say=say)[0]['cache_hit'])

    def test_mcp_calls_on_a_paper_are_counted_in_analysis_usage(self):
        from kbsys import analysis_runner
        self._mcp('read_paper', {'paper_id': self.pid})
        report = analysis_runner.usage_report(self.pid)
        self.assertEqual(report['calls_by_stage'], {'mcp:read_paper': 1})
        self.assertGreater(report['output_chars'], 0)

if __name__ == '__main__':
    unittest.main(verbosity=2)

"""NP2 round 2, paper B "hồ sơ" lines (runtime/np/np3/measures.md 32-34): the profile tools refused B's replies with messages
that never said what was wrong."""
import json
import unittest

from kbsys import config, structure, workflow

from . import test_core


class _Profiles(unittest.TestCase):
    setUp, tearDown = test_core.Demo3Tests.setUp, test_core.Demo3Tests.tearDown  # temp store with one paper
    _mcp = test_core.Demo3Tests._mcp

    def echo(self, **more):
        task = structure.prepare_protocol(self.pid)
        return {'source_sha256': task['source_sha256'], 'revision_of': task['revision_of'], **more}

    def full(self, n):
        return f'{self.pid}:S{n:04d}'


class ShortIdsTests(_Profiles):
    """B, hồ sơ: the AI sent short ids ("S0053") and was refused 6 times; read_paper and add_units accept them."""
    def test_protocol_reply_with_short_ids_is_stored_with_full_ids(self):
        reply = self.echo(protocols=[{'name': 'example protocol', 'sentence_ids': ['S0003'],
                                      'details': [{'field': 'dose', 'value': '5 mg', 'sentence_ids': ['S0003']}],
                                      'steps': [{'sentence_ids': ['S0003']}, {'sentence_ids': [self.full(4)]}]}])
        out = structure.submit_protocol(None, self.pid, reply, 'test')
        self.assertTrue(out['ok'], out)
        stored = json.loads((self.folder / 'protocol_profile.json').read_text(encoding='utf-8'))['protocols'][0]
        self.assertEqual(stored['sentence_ids'], [self.full(3)])
        self.assertEqual(stored['details'][0]['sentence_ids'], [self.full(3)])
        self.assertEqual([s['sentence_ids'] for s in stored['steps']], [[self.full(3)], [self.full(4)]])

    def test_section_reply_with_short_ids_is_stored_with_full_ids(self):
        task = structure.prepare(self.pid)
        none = lambda: {'text': None, 'reason': 'Not stated.', 'sentence_ids': ['S0002']}
        reply = {'source_sha256': task['source_sha256'], 'revision_of': task['revision_of'],
                 'answers': {'what': {'text': 'Reactive oxygen species (ROS) may affect the test model.', 'sentence_ids': ['S0001']},
                             'why': none(), 'who': none(), 'where': none(), 'when': none()}}
        out = structure.submit_profile(None, self.pid, reply, 'test')
        self.assertTrue(out['ok'], out)
        self.assertEqual(out['answers']['what']['sentence_ids'], [self.full(1)])


class WhichProtocolTests(_Profiles):
    """B, hồ sơ: "Protocol steps must preserve Methods source order" did not say which of 15 protocols; the id error
    listed all 92 Methods ids (5.7k chars)."""
    def refused(self, protocols):
        with self.assertRaises(ValueError) as caught:
            structure.submit_protocol(None, self.pid, self.echo(protocols=protocols), 'test')
        return str(caught.exception)

    def test_an_error_names_the_protocol_index_and_name(self):
        good = {'name': 'example protocol', 'sentence_ids': [self.full(3)], 'details': [], 'steps': [{'sentence_ids': [self.full(3)]}]}
        late = {'name': 'washed', 'sentence_ids': [self.full(4)], 'details': [],
                'steps': [{'sentence_ids': [self.full(4)]}, {'sentence_ids': [self.full(3)]}]}
        msg = self.refused([good, late])
        self.assertIn('protocols[1]', msg)
        self.assertIn('"washed"', msg)
        self.assertIn('source order', msg)

    def test_an_id_error_names_only_the_bad_ids(self):
        msg = self.refused([{'name': 'example protocol', 'sentence_ids': [self.full(3), 'S9999'], 'details': [], 'steps': []}])
        self.assertIn('protocols[0]', msg)
        self.assertIn('S9999', msg)
        self.assertNotIn(self.full(4), msg)   # an allowed id that was not cited stays out of the message
        self.assertNotIn(self.full(3), msg)


class SubHeadingNameTests(_Profiles):
    """B, hồ sơ: names "Differential staining" / "Immunocytochemistry assay" were sub-headings; SP-04 keeps refusing them,
    and the refusal now says why."""
    def test_a_name_that_is_only_a_sub_heading_is_refused_with_the_reason(self):
        with self.assertRaises(ValueError) as caught:
            structure.submit_protocol(None, self.pid, self.echo(protocols=[
                {'name': 'Differential staining', 'sentence_ids': [self.full(4)], 'details': [], 'steps': []}]), 'test')
        msg = str(caught.exception)
        self.assertIn('protocols[0]', msg)
        self.assertIn('exact fragment of its cited Methods sentences', msg)
        self.assertIn('sub-heading is not a cited sentence', msg)


class ProtocolTaskSizeTests(_Profiles):
    """B, hồ sơ: get_protocol_profile returned 53,887 chars for 92 Methods sentences (layout, offsets, passage ids)."""
    def test_the_reply_keeps_every_methods_sentence_and_id_but_no_layout_fields(self):
        full = structure.prepare_protocol(self.pid)
        got = self._mcp('get_protocol_profile', {'paper_id': self.pid})
        self.assertEqual([(s['sentence_id'], s['text']) for s in got['sentences']],
                         [(s['sentence_id'], s['text']) for s in full['sentences']])
        for row in got['sentences']:
            self.assertFalse({'passage_id', 'start', 'end', 'citations', 'mentions', 'lay_size', 'lay_y', 'seq'} & set(row), row)
        for key in ('source_sha256', 'revision_of', 'reply_format', 'rules', 'fields'):
            self.assertEqual(got[key], full[key])
        self.assertLess(len(json.dumps(got['sentences'])), 0.6 * len(json.dumps(full['sentences'])))


class StructuredSubmitShortIdsTests(_Profiles):
    """Review NP.2 round 2: structured_submit (chunked protocol/WH path) refused short ids although the shared refusal
    says short "S0053" is accepted; it now takes them like submit_protocol / submit_profile."""
    def test_structured_protocol_chunk_with_short_ids_is_accepted_and_stored_full(self):
        task = structure.prepare_structured(self.pid, 'protocol')
        reply = {key: task[key] for key in ('source_sha256', 'source_revision', 'revision_of')}
        reply['protocols'] = [{'name': 'example protocol', 'sentence_ids': ['S0003'],
                               'details': [{'field': 'dose', 'value': '5 mg', 'sentence_ids': ['S0003']}],
                               'steps': [{'sentence_ids': ['S0003']}, {'sentence_ids': ['S0004']}]}]
        reply['skipped'] = []
        out = structure.submit_structured(None, self.pid, task['task_id'], task['chunk']['chunk_id'], reply, 'test')
        self.assertTrue(out['ok'], out)
        stored = json.loads((self.folder / 'protocol_profile.json').read_text(encoding='utf-8'))['protocols'][0]
        self.assertEqual(stored['sentence_ids'], [self.full(3)])
        self.assertEqual([s['sentence_ids'] for s in stored['steps']], [[self.full(3)], [self.full(4)]])


class StructuredStopTests(_Profiles):
    """Loop stop (researcher 2026-12-14): a chunk is refused after analysis.max_attempts failed submits (the runner's
    limit), and once the profile is accepted a new structured task for it is refused; redo is the researcher's."""
    def test_failing_chunk_stops_and_an_accepted_profile_is_final(self):
        task = structure.prepare_structured(self.pid, 'protocol')
        submit = lambda reply, **kw: structure.submit_structured(None, self.pid, task['task_id'], task['chunk']['chunk_id'],
                                                                 {**{k: task[k] for k in ('source_sha256', 'source_revision', 'revision_of')}, **reply}, 'test', **kw)
        for _ in range(int((config.load().get('analysis') or {}).get('max_attempts', 2))):
            self.assertFalse(submit({'protocols': [], 'skipped': []})['ok'])   # Methods sentences left uncovered
        good = {'protocols': [{'name': 'example protocol', 'sentence_ids': ['S0003'], 'details': [],
                               'steps': [{'sentence_ids': ['S0003']}, {'sentence_ids': ['S0004']}]}], 'skipped': []}
        with self.assertRaisesRegex(workflow.Refused, 'fix_limit'):
            submit(good)
        self.assertTrue(submit(good, redo=True)['ok'])
        task = structure.prepare_structured(self.pid, 'protocol')   # a new task for the accepted profile
        with self.assertRaisesRegex(workflow.Refused, 'accepted_final'):
            submit(good)

    def test_a_failed_submit_for_an_unknown_paper_makes_no_folder(self):
        """Review 3e9b289: the failure count of a typo'd paper id created knowledge_store/papers/<typo>/ai_submits.json."""
        for submit in (structure.submit_profile, structure.submit_protocol):
            with self.assertRaisesRegex(ValueError, 'Unknown paper ID'):
                submit(None, 'typo2026_no_such_paper_0000', {'answers': {}, 'protocols': []}, 'test')
        self.assertFalse((config.PAPERS_DIR / 'typo2026_no_such_paper_0000').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)

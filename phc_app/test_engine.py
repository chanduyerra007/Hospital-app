import json, pathlib, unittest
from app import engine as E
CFG = json.load(open(pathlib.Path(__file__).parent / 'app' / 'questionnaire.json'))
new = lambda: {'a': {}, 'inst': {}}
on = lambda st, p: bool(st['a'].get(p) and st['a'][p]['on'])

class T(unittest.TestCase):
    def test_urgent_is_global_not_tied_to_a_path(self):
        st = new(); E.set_answer(st, CFG, 'urg', 'yes'); fl = E.urgent_flags(st, CFG)
        self.assertEqual(len(fl), 1); self.assertTrue(E.issues(st, CFG)[1]); self.assertIn('112', fl[0]['guidance'])
        for r in ('routine', 'spec', 'exist', 'other'): E.set_answer(st, CFG, 'reason', r); self.assertTrue(E.issues(st, CFG)[1])
        E.set_answer(st, CFG, 'urg', 'no'); self.assertEqual(E.urgent_flags(st, CFG), [])
    def test_urgent_trigger_list_on_any_question(self):
        cfg = [{'id': 'x', 'title': 'X', 'items': [{'k': 'q', 'id': 'sym', 'text': 'Symptoms', 'type': 'multi', 'o': [['a', 'A'], ['b', 'B']], 'urgent': ['b']}]}]
        st = new(); E.set_answer(st, cfg, 'sym', ['a']); self.assertEqual(E.urgent_flags(st, cfg), [])
        E.set_answer(st, cfg, 'sym', ['a', 'b']); self.assertEqual(len(E.urgent_flags(st, cfg)), 1)
    def test_organ_chain(self):
        st = new(); E.set_answer(st, CFG, 'reason', 'routine'); E.set_answer(st, CFG, 'rt_con', 'no')
        self.assertNotIn('organs', E.visible(st, CFG)); E.set_answer(st, CFG, 'rt_con', 'yes')
        E.set_answer(st, CFG, 'organs', ['heart']); E.set_answer(st, CFG, 'heart_gate', 'yes'); E.set_answer(st, CFG, 'heart_1', 'yes')
        self.assertNotIn('lung_gate', E.visible(st, CFG)); E.set_answer(st, CFG, 'heart_gate', 'no'); self.assertFalse(on(st, 'heart_1'))
        E.set_answer(st, CFG, 'heart_gate', 'yes'); self.assertTrue(on(st, 'heart_1'))
    def test_nested_groups_and_warning(self):
        st = new(); E.set_answer(st, CFG, 'fh_access', 'yes'); E.set_answer(st, CFG, 'fh_gate', 'yes'); E.add_instance(st, CFG, 'rel')
        E.set_answer(st, CFG, 'rel#0.rt', 'mother'); E.set_answer(st, CFG, 'rel#0.cs', 'yes'); E.add_instance(st, CFG, 'rel#0.cd')
        E.set_answer(st, CFG, 'rel#0.rage', '50'); E.set_answer(st, CFG, 'rel#0.cd#0.adx', '60')
        self.assertTrue(any(x['sev'] == 'warn' for x in E.issues(st, CFG)[0]))
        E.set_answer(st, CFG, 'rel#0.cs', 'no'); self.assertFalse(on(st, 'rel#0.cd#0.adx'))
        E.set_answer(st, CFG, 'rel#0.cs', 'yes'); self.assertTrue(on(st, 'rel#0.cd#0.adx'))
        E.remove_instance(st, CFG, 'rel', 0); self.assertFalse(on(st, 'rel#0.rage'))
    def test_progress_and_validation(self):
        st = new(); d, tot = E.progress(st, CFG)[0]; self.assertEqual(d, 0); self.assertGreater(tot, 5)
        for p, v in [('name', 'A'), ('dob', '1990-01-01'), ('sex', 'f')]: E.set_answer(st, CFG, p, v)
        self.assertEqual(E.progress(st, CFG)[0][0], 3)
        V = E.visible(st, CFG, 'q'); self.assertIsNotNone(E.check_value(V['sex'], 'zzz', 'ok')); self.assertIsNone(E.check_value(V['sex'], 'm', 'ok'))
        self.assertIsNotNone(E.check_value(V['dob'], 'not-a-date', 'ok')); self.assertIsNotNone(E.check_value(V['dob'], '2999-01-01', 'ok'))
        self.assertIsNotNone(E.check_value(V['mobile'], 'abc', 'ok')); self.assertIsNone(E.check_value(V['mobile'], '+91 98765 43210', 'ok'))
        self.assertIsNotNone(E.check_value(V['email'], 'not-an-email', 'ok')); self.assertIsNone(E.check_value(V['email'], 'a@b.co', 'ok'))

RULES = json.load(open(pathlib.Path(__file__).parent / 'app' / 'rules.json'))
class P(unittest.TestCase):
    def test_package_merges_and_family_rule(self):
        st = new(); E.set_answer(st, CFG, 'dob', '1990-01-01'); E.set_answer(st, CFG, 'reason', 'other')
        E.set_answer(st, CFG, 'organs', ['heart']); E.set_answer(st, CFG, 'heart_gate', 'yes'); E.set_answer(st, CFG, 'heart_1', 'yes')
        E.set_answer(st, CFG, 'fh_access', 'yes'); E.set_answer(st, CFG, 'fh_gate', 'yes'); E.add_instance(st, CFG, 'rel'); E.set_answer(st, CFG, 'rel#0.rt', 'mother'); E.set_answer(st, CFG, 'rel#0.cs', 'yes')
        pk = {t['test_id']: t for t in E.build_package(st, RULES, CFG)}
        self.assertEqual(set(pk), {'EX-BASE', 'EX-HEART', 'EX-FAM'}); self.assertGreaterEqual(len(pk['EX-HEART']['reasons']), 2)
        self.assertTrue(any('Do you have a known problem' in x or 'known problem' in x for x in pk['EX-HEART']['evidence']))
        self.assertEqual(pk['EX-HEART']['status'], 'example')
        E.set_answer(st, CFG, 'heart_gate', 'no'); self.assertNotIn('EX-HEART', {t['test_id'] for t in E.build_package(st, RULES, CFG)})
    def test_rule_validation_and_exclusion(self):
        known = E.all_ids(CFG); self.assertTrue(all(E.validate_rule(r, known) is None for r in RULES))
        bad = dict(RULES[0], when={'q': 'nope', 'op': 'eq', 'v': 1}); self.assertIn('Unknown question', E.validate_rule(bad, known))
        st = new(); E.set_answer(st, CFG, 'dob', '1990-01-01'); r = dict(RULES[0], unless={'q': '@age', 'op': 'gte', 'v': 30})
        self.assertEqual(E.build_package(st, [r]), [])
    def test_all_twelve_organs(self):
        self.assertEqual(len(CFG[2]['items'][0]['o']), 13); self.assertEqual(CFG[2]['items'][0]['o'][-1][0], 'other')
        st = new(); E.set_answer(st, CFG, 'reason', 'other'); E.set_answer(st, CFG, 'organs', ['eye', 'repro']); E.set_answer(st, CFG, 'eye_gate', 'yes')
        v = E.visible(st, CFG); self.assertIn('eye_4', v); self.assertIn('repro_gate', v); self.assertNotIn('repro_1', v)

class X(unittest.TestCase):
    def test_multiple_organs_open_their_own_questions(self):
        st = new(); E.set_answer(st, CFG, 'reason', 'spec'); E.set_answer(st, CFG, 'organs', ['heart', 'lung', 'skin'])
        for k in ('heart', 'lung', 'skin'): E.set_answer(st, CFG, f'{k}_gate', 'yes')
        V = E.visible(st, CFG, 'q'); self.assertTrue(all(f'{k}_1' in V and f'{k}_c1' in V for k in ('heart', 'lung', 'skin'))); self.assertNotIn('liver_gate', V)
        E.set_answer(st, CFG, 'organs', ['heart']); self.assertFalse(st['a']['lung_gate']['on'])
    def test_every_rule_is_valid_and_ids_unique(self):
        known = E.all_ids(CFG); ids = [r['id'] for r in RULES]
        self.assertEqual(len(ids), len(set(ids))); self.assertTrue(all(E.validate_rule(r, known) is None for r in RULES))

class O(unittest.TestCase):
    def test_other_problem_box(self):
        st = new(); E.set_answer(st, CFG, 'reason', 'routine'); E.set_answer(st, CFG, 'rt_con', 'yes'); E.set_answer(st, CFG, 'organs', ['other'])
        V = E.visible(st, CFG, 'q'); self.assertIn('oth_txt', V); self.assertTrue(V['oth_txt'].get('req')); self.assertNotIn('heart_gate', V)
        E.set_answer(st, CFG, 'oth_txt', 'Pain in my left foot'); E.set_answer(st, CFG, 'organs', ['heart', 'other']); self.assertTrue(st['a']['oth_txt']['on'])
        self.assertIn('EX-OTHER', {t['test_id'] for t in E.build_package(st, RULES, CFG)})
        E.set_answer(st, CFG, 'organs', ['heart']); self.assertFalse(st['a']['oth_txt']['on'])

class L(unittest.TestCase):
    def test_telugu_file_covers_every_interface_string(self):
        import re
        te = json.load(open(pathlib.Path(__file__).parent / 'static' / 'i18n' / 'te.json'))
        js = re.search(r'<script>(.*)</script>', open(pathlib.Path(__file__).parent / 'static' / 'index.html').read(), re.S).group(1)
        keys = set(re.findall(r'tx\("([^"]+)"\)', js)) | {'{n} test suggested', '{n} tests suggested', '{n} reason', '{n} reasons', '{n} required answer left in this section', '{n} required answers left in this section'}
        missing = sorted(k for k in keys if k not in te)
        self.assertEqual(missing, [])
        for k, v in te.items(): self.assertTrue(v.strip()); self.assertEqual('{n}' in k, '{n}' in v)
    def test_every_section_fully_translated(self):
        te = json.load(open(pathlib.Path(__file__).parent / 'static' / 'i18n' / 'te.json')); out = set()
        def w(items):
            for it in items:
                out.update(x for x in [it.get(k) for k in ('text', 'note', 'head', 'guidance', 'title', 'add', 'lab')] if isinstance(x, str))
                out.update(o[1] for o in it.get('o', []))
                if it['k'] == 'g': w(it['children'])
        for s in CFG: out.add(s['title']); out.add(s['desc']); w(s['items'])
        self.assertEqual(sorted(x for x in out if x not in te), [])

if __name__ == '__main__': unittest.main()

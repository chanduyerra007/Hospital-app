"""Questionnaire engine: pure Python, rules are data (JSON). The server decides what is visible."""
import datetime, re

def ans(st, i, sc):
    p = [x for x in sc.split('.') if x]
    for n in range(len(p), -1, -1):
        a = st['a'].get(''.join(x + '.' for x in p[:n]) + i)
        if a is not None:
            return a if a['on'] else None

def R(st, r, sc):
    if not r: return True
    if 'all' in r: return all(R(st, x, sc) for x in r['all'])
    if 'any' in r: return any(R(st, x, sc) for x in r['any'])
    if 'not' in r: return not R(st, r['not'], sc)
    if 'any_in' in r:
        g = r['any_in']; gp = sc + g['group']
        return any(x['on'] and R(st, g.get('where'), f'{gp}#{i}.') for i, x in enumerate(st['inst'].get(gp, [])))
    o = r['op']
    if r['q'].startswith('@'): v = derived(st, r['q'])
    else:
        a = ans(st, r['q'], sc); v = a['v'] if a and a['st'] == 'ok' else None
    if o == 'eq': return v is not None and v == r['v']
    if o == 'ne': return v is not None and v != r['v']
    if o == 'in': return v is not None and v in r['v']
    if o == 'has': return isinstance(v, list) and any(x in v for x in r['v'])
    if o in ('gt', 'gte', 'lt', 'lte'):
        try: x = float(v); y = float(r['v'])
        except Exception: return False
        return {'gt': x > y, 'gte': x >= y, 'lt': x < y, 'lte': x <= y}[o]
    return False

def walk(st, items, sc, vis, cb):
    for it in items:
        v = vis and R(st, it.get('show'), sc)
        if it['k'] == 'q': cb(it, sc + it['id'], v, sc)
        else:
            gp = sc + it['id']; cb(it, gp, v, sc)
            for i, x in enumerate(st['inst'].get(gp, [])):
                walk(st, it['children'], f'{gp}#{i}.', v and x['on'], cb)

def visible(st, cfg, kind=None):
    out = {}
    def cb(it, p, v, sc):
        if v and (kind is None or it['k'] == kind): out[p] = it
    for s in cfg: walk(st, s['items'], '', True, cb)
    return out

def reconcile(st, cfg):
    """Switch off answers whose question is hidden (kept, not deleted); restore them if visible again."""
    ev = []
    for _ in range(6):
        vis = visible(st, cfg); ch = 0
        for p, a in st['a'].items():
            if a['on'] and p not in vis: a['on'] = False; ch += 1; ev.append((p, 'deactivated', None, None))
            elif not a['on'] and p in vis: a['on'] = True; ch += 1; ev.append((p, 'reactivated', None, None))
        if not ch: break
    return ev

def check_value(it, v, s):
    if s == 'unknown' and not it.get('unk'): return 'Unknown is not allowed here'
    if s != 'ok' or v in ('', None, []): return None
    t = it['type']; codes = [k for k, _ in it.get('o', [])]
    if t == 'single' and v not in codes: return 'Invalid choice'
    if t == 'multi' and not (isinstance(v, list) and all(x in codes for x in v)): return 'Invalid choice'
    if t == 'text' and (not isinstance(v, str) or len(v) > 1000): return 'Text is too long'
    if t == 'text' and it.get('pattern') and not re.fullmatch(it['pattern'], v.strip()): return it.get('perr', 'Invalid format')
    if t == 'date':
        try: d = datetime.date.fromisoformat(v)
        except Exception: return 'Invalid date'
        if d.year < 1900 or (it.get('past') and d > datetime.date.today()): return 'Please check the date'
    if t == 'number':
        try: float(v)
        except Exception: return 'Enter a number'

def set_answer(st, cfg, p, v, s='ok'):
    old = st['a'].get(p); empty = s == 'ok' and v in ('', None, [])
    if empty: st['a'].pop(p, None); ev = [(p, 'cleared', old and old['v'], None)] if old else []
    else: st['a'][p] = {'v': v, 'st': s, 'on': True}; ev = [(p, 'updated' if old else 'created', old and old['v'], v)]
    return ev + reconcile(st, cfg)

def add_instance(st, cfg, gp):
    st['inst'].setdefault(gp, []).append({'on': True}); return [(gp, 'instance_added', None, None)] + reconcile(st, cfg)

def remove_instance(st, cfg, gp, i):
    st['inst'][gp][i]['on'] = False; return [(f'{gp}#{i}', 'instance_removed', None, None)] + reconcile(st, cfg)

def issues(st, cfg):
    out = []; urg = False
    for i, s in enumerate(cfg):
        def cb(it, p, v, sc):
            if not v: return
            if it['k'] == 'g':
                if not any(x['on'] for x in st['inst'].get(p, [])):
                    out.append({'sev': 'block', 'i': i, 'p': p, 't': 'Add at least one: ' + it['lab'].lower()})
                return
            a = st['a'].get(p); a = a if a and a['on'] else None
            if not a:
                if it.get('req'): out.append({'sev': 'block', 'i': i, 'p': p, 't': it['text']})
                return
            if a['st'] != 'ok':
                out.append({'sev': 'info', 'i': i, 'p': p, 't': f"{it['text']} ({'marked unknown' if a['st'] == 'unknown' else 'declined'})"}); return
            if it['type'] == 'number':
                try: n = float(a['v'])
                except Exception: out.append({'sev': 'block', 'i': i, 'p': p, 't': it['text'] + ': enter a number'}); return
                if (it.get('min') is not None and n < it['min']) or (it.get('max') is not None and n > it['max']):
                    out.append({'sev': 'block', 'i': i, 'p': p, 't': it['text'] + ': value out of range'})
                if it.get('lte'):
                    b = ans(st, it['lte'], sc)
                    if b and b['st'] == 'ok':
                        try:
                            if n > float(b['v']): out.append({'sev': 'warn', 'i': i, 'p': p, 't': f"{it['text']} ({a['v']}) is higher than this relative's age ({b['v']})"})
                        except ValueError: pass
        walk(st, s['items'], '', True, cb)
    return out, bool(urgent_flags(st, cfg))

def progress(st, cfg):
    res = []
    for s in cfg:
        c = [0, 0]
        def cb(it, p, v, sc):
            if not v: return
            if it['k'] == 'g': c[1] += 1; c[0] += any(x['on'] for x in st['inst'].get(p, []))
            elif it.get('req'):
                c[1] += 1; a = st['a'].get(p); c[0] += bool(a and a['on'])
        walk(st, s['items'], '', True, cb); res.append(c)
    return res

def profile(st, cfg):
    """Readable list of active answers for the AI summary. The patient's name is left out on purpose."""
    out = []
    for s in cfg:
        def cb(it, p, v, sc):
            a = st['a'].get(p)
            if it['k'] == 'q' and v and a and a['on'] and p != 'name':
                m = dict(it.get('o', [])); x = a['v'] if a['st'] == 'ok' else a['st']
                x = [m.get(k, k) for k in x] if isinstance(x, list) else m.get(x, x)
                out.append({'section': s['title'], 'path': p, 'question': it['text'], 'answer': x})
        walk(st, s['items'], '', True, cb)
    return out


def derived(st, name):
    if name == '@age':
        a = st['a'].get('dob')
        try:
            d = datetime.date.fromisoformat(a['v']); t = datetime.date.today()
            return t.year - d.year - ((t.month, t.day) < (d.month, d.day))
        except Exception: return None

OPS = {'eq', 'ne', 'in', 'has', 'gt', 'gte', 'lt', 'lte'}

def all_ids(cfg):
    out = set()
    def w(items):
        for it in items:
            out.add(it['id'])
            if it['k'] == 'g': w(it['children'])
    for s in cfg: w(s['items'])
    return out

def validate_expr(r, known):
    if r is None: return None
    if not isinstance(r, dict): return 'A condition must be an object'
    for k in ('all', 'any'):
        if k in r:
            if not isinstance(r[k], list) or not r[k]: return f'"{k}" needs a non-empty list'
            for x in r[k]:
                err = validate_expr(x, known)
                if err: return err
            return None
    if 'not' in r: return validate_expr(r['not'], known)
    if 'any_in' in r:
        g = r['any_in']
        if not isinstance(g, dict) or g.get('group') not in known: return 'any_in needs a known group'
        return validate_expr(g.get('where'), known)
    if r.get('op') not in OPS: return f"Unknown operator: {r.get('op')}"
    if r.get('q') not in known and r.get('q') != '@age': return f"Unknown question: {r.get('q')}"
    if 'v' not in r: return 'Missing value (v)'

def validate_rule(r, known):
    if not isinstance(r, dict): return 'Each rule must be an object'
    for k in ('id', 'test_id', 'test_name', 'reason'):
        if not isinstance(r.get(k), str) or not r[k].strip(): return f"Rule {r.get('id', '?')}: '{k}' is required"
    if r.get('when') is None: return f"Rule {r['id']}: 'when' is required"
    for k in ('when', 'unless'):
        err = validate_expr(r.get(k), known)
        if err: return f"Rule {r['id']} ({k}): {err}"

def _index(cfg):
    out = {}
    def w(items):
        for it in items:
            if it['k'] == 'q': out[it['id']] = it
            else: w(it['children'])
    for s in cfg: w(s['items'])
    return out

def _refs(r, out):
    if not isinstance(r, dict): return
    for k in ('all', 'any'):
        for x in r.get(k, []): _refs(x, out)
    if 'not' in r: _refs(r['not'], out)
    if 'q' in r and not r['q'].startswith('@') and r['q'] not in out: out.append(r['q'])

def _evidence(st, idx, expr):
    """The patient's own answers that a rule looked at, written as 'Question: answer'."""
    out = []; refs = []; _refs(expr, refs)
    for q in refs:
        a = ans(st, q, ''); it = idx.get(q)
        if not a or not it or a['st'] != 'ok': continue
        m = dict(it.get('o', [])); v = a['v']
        v = ', '.join(m.get(x, x) for x in v) if isinstance(v, list) else m.get(v, v)
        out.append(f"{it['text'].rstrip('?')}: {v}")
    if isinstance(expr, dict) and expr.get('q') == '@age' or '@age' in str(expr):
        age = derived(st, '@age')
        if age is not None: out.append(f'Age: {age}')
    return out

def build_package(st, rules, cfg=None):
    """Rules are data written by clinicians. A test is added when 'when' is true and 'unless' is not.
    Several rules can add reasons to the same test. Evidence quotes the patient's own answers."""
    idx = _index(cfg) if cfg else {}; tests = {}
    for r in rules:
        if not r.get('active', True): continue
        if not R(st, r['when'], '') or (r.get('unless') and R(st, r['unless'], '')): continue
        t = tests.setdefault(r['test_id'], {'test_id': r['test_id'], 'name': r['test_name'], 'category': r.get('category') or 'Other',
                                            'reasons': [], 'factors': [], 'evidence': [], 'rule_ids': [], 'interval': r.get('interval'), 'status': 'approved'})
        if r['reason'] not in t['reasons']: t['reasons'].append(r['reason'])
        t['factors'] += [f for f in r.get('factors', []) if f not in t['factors']]
        t['evidence'] += [x for x in _evidence(st, idx, r['when']) if x not in t['evidence']]
        t['rule_ids'].append(r['id'])
        if r.get('interval') and not t['interval']: t['interval'] = r['interval']
        if r.get('status', 'example') != 'approved': t['status'] = 'example'
    return sorted(tests.values(), key=lambda t: (-len(t['reasons']), t['name']))


DEFAULT_GUIDANCE = ('Your answer suggests you may need urgent medical attention. Please do not wait to finish this form. '
                    'Call your local emergency number or go to the nearest emergency department now.')

def urgent_flags(st, cfg):
    """Questions marked urgent (true = answer Yes, or a list of answer codes). The hospital decides which questions carry this."""
    out = []
    for s in cfg:
        def cb(it, p, v, sc):
            if not v or it['k'] != 'q' or not it.get('urgent'): return
            a = st['a'].get(p)
            if not a or not a['on'] or a['st'] != 'ok': return
            trig = it['urgent'] if isinstance(it['urgent'], list) else ['yes']
            vals = a['v'] if isinstance(a['v'], list) else [a['v']]
            if any(x in trig for x in vals): out.append({'path': p, 'text': it['text'], 'guidance': it.get('guidance') or DEFAULT_GUIDANCE})
        walk(st, s['items'], '', True, cb)
    return out

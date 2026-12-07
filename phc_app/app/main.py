import os, json, uuid, hashlib, hmac, datetime
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from fastapi import FastAPI, HTTPException, Header, Depends
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import create_engine, text
from . import engine as E, laya_client

BASE = Path(__file__).resolve().parent.parent
DB = create_engine(os.getenv('DATABASE_URL', 'postgresql+psycopg2://phc:phc@localhost:5432/phc'), pool_pre_ping=True)

def admin(x_admin_token: str = Header(default='')):
    t = os.getenv('ADMIN_TOKEN', '')
    if not t: raise HTTPException(503, 'Staff console is disabled. Set ADMIN_TOKEN first.')
    if not hmac.compare_digest(x_admin_token.encode(), t.encode()): raise HTTPException(401, 'Wrong staff password.')

def current_rules(c):
    return c.execute(text("SELECT id,version_no,rules_json FROM rule_sets WHERE status='published' ORDER BY version_no DESC LIMIT 1")).first()

@asynccontextmanager
async def lifespan(app):
    with DB.begin() as c:
        c.exec_driver_sql((BASE / 'schema.sql').read_text())
        cfg = (BASE / 'app' / 'questionnaire.json').read_text(); h = hashlib.sha256(cfg.encode()).hexdigest()
        cur = c.execute(text("SELECT version_no,checksum FROM questionnaire_versions WHERE status='published' ORDER BY version_no DESC LIMIT 1")).first()
        if not cur or cur.checksum != h:  # changed questionnaire = new version; running sessions keep their old one
            c.execute(text("UPDATE questionnaire_versions SET status='retired' WHERE status='published'"))
            c.execute(text("INSERT INTO questionnaire_versions(code,version_no,status,config_json,checksum,published_at) "
                           "VALUES('checkup',:n,'published',CAST(:c AS JSONB),:h,now())"), {'n': (cur.version_no if cur else 0) + 1, 'c': cfg, 'h': h})
        rj = (BASE / 'app' / 'rules.json').read_text(); rh = 'sample:' + hashlib.sha256(rj.encode()).hexdigest()[:12]
        cur = c.execute(text("SELECT approved_by,note FROM rule_sets WHERE status='published' ORDER BY version_no DESC LIMIT 1")).first()
        if not cur or (cur.approved_by == 'none (sample)' and cur.note != rh):  # never overwrite rules a clinician has published
            n = c.execute(text("SELECT COALESCE(MAX(version_no),0)+1 FROM rule_sets")).scalar()
            c.execute(text("UPDATE rule_sets SET status='retired' WHERE status='published'"))
            c.execute(text("INSERT INTO rule_sets(version_no,status,rules_json,note,approved_by,published_at) VALUES(:n,'published',CAST(:r AS JSONB),:t,'none (sample)',now())"),
                      {'n': n, 'r': rj, 't': rh})
    yield

app = FastAPI(title='Preventive checkup', lifespan=lifespan)

def load(c, sid):
    try: uuid.UUID(sid)
    except ValueError: raise HTTPException(404, 'Session not found')
    s = c.execute(text("SELECT s.id,s.status,s.current_section,v.config_json FROM sessions s "
                       "JOIN questionnaire_versions v ON v.id=s.version_id WHERE s.id=:i"), {'i': sid}).first()
    if not s: raise HTTPException(404, 'Session not found')
    st = {'a': {}, 'inst': {}}
    for r in c.execute(text("SELECT path,value,state,active FROM answers WHERE session_id=:i"), {'i': sid}):
        st['a'][r.path] = {'v': r.value, 'st': r.state, 'on': r.active}
    for r in c.execute(text("SELECT group_path,idx,active FROM group_instances WHERE session_id=:i ORDER BY group_path,idx"), {'i': sid}):
        st['inst'].setdefault(r.group_path, []).append({'on': r.active})
    return s, st

def persist(c, sid, st, ev):
    p = {'i': sid}
    c.execute(text("DELETE FROM answers WHERE session_id=:i"), p)
    c.execute(text("DELETE FROM group_instances WHERE session_id=:i"), p)
    for path, a in st['a'].items():
        c.execute(text("INSERT INTO answers(session_id,path,value,state,active) VALUES(:i,:p,CAST(:v AS JSONB),:s,:o)"),
                  {'i': sid, 'p': path, 'v': json.dumps(a['v']), 's': a['st'], 'o': a['on']})
    for gp, lst in st['inst'].items():
        for k, x in enumerate(lst):
            c.execute(text("INSERT INTO group_instances(session_id,group_path,idx,active) VALUES(:i,:g,:k,:o)"),
                      {'i': sid, 'g': gp, 'k': k, 'o': x['on']})
    for path, e, old, new in ev:
        c.execute(text("INSERT INTO answer_events(session_id,path,event,old_value,new_value) "
                       "VALUES(:i,:p,:e,CAST(:o AS JSONB),CAST(:n AS JSONB))"),
                  {'i': sid, 'p': path, 'e': e, 'o': None if old is None else json.dumps(old), 'n': None if new is None else json.dumps(new)})
    c.execute(text("UPDATE sessions SET last_saved_at=now() WHERE id=:i"), p)

def view(s, st, cfg, full=False):
    out, urg = E.issues(st, cfg)
    v = {'sec': s.current_section, 'submitted': s.status == 'submitted', 'a': st['a'], 'inst': st['inst'],
         'visible': sorted(E.visible(st, cfg)), 'progress': E.progress(st, cfg), 'issues': out, 'urgent': urg, 'urgent_flags': E.urgent_flags(st, cfg)}
    if full: v['config'] = cfg
    return v

def mutate(sid, fn):
    with DB.begin() as c:
        s, st = load(c, sid)
        if s.status != 'in_progress': raise HTTPException(409, 'This questionnaire has already been submitted.')
        cfg = s.config_json; ev = fn(st, cfg); persist(c, sid, st, ev)
        c.execute(text("UPDATE sessions SET urgent=:u, urgent_ack_at=CASE WHEN :u THEN urgent_ack_at ELSE NULL END WHERE id=:i"),
                  {'u': bool(E.urgent_flags(st, cfg)), 'i': sid})
        return view(s, st, cfg)

class A(BaseModel): path: str; value: Any = None; state: str = 'ok'
class G(BaseModel): group_path: str; index: int | None = None
class N(BaseModel): sec: int

@app.post('/api/sessions')
def new_session():
    sid = str(uuid.uuid4())
    with DB.begin() as c:
        v = c.execute(text("SELECT id FROM questionnaire_versions WHERE status='published' ORDER BY version_no DESC LIMIT 1")).scalar()
        c.execute(text("INSERT INTO sessions(id,version_id) VALUES(:i,:v)"), {'i': sid, 'v': v})
    return {'id': sid}

@app.get('/api/sessions/{sid}')
def get_session(sid: str):
    with DB.begin() as c:
        s, st = load(c, sid); return view(s, st, s.config_json, full=True)

@app.put('/api/sessions/{sid}/answer')
def answer(sid: str, b: A):
    def f(st, cfg):
        it = E.visible(st, cfg, 'q').get(b.path)
        if not it: raise HTTPException(400, 'That question is not available.')
        err = E.check_value(it, b.value, b.state)
        if b.state not in ('ok', 'unknown', 'declined') or err: raise HTTPException(400, err or 'Invalid state')
        return E.set_answer(st, cfg, b.path, b.value, b.state)
    return mutate(sid, f)

@app.post('/api/sessions/{sid}/instances')
def add(sid: str, b: G):
    def f(st, cfg):
        if b.group_path not in E.visible(st, cfg, 'g'): raise HTTPException(400, 'That group is not available.')
        return E.add_instance(st, cfg, b.group_path)
    return mutate(sid, f)

@app.post('/api/sessions/{sid}/instances/remove')
def remove(sid: str, b: G):
    def f(st, cfg):
        l = st['inst'].get(b.group_path, [])
        if b.index is None or not 0 <= b.index < len(l) or not l[b.index]['on']: raise HTTPException(400, 'Nothing to remove.')
        return E.remove_instance(st, cfg, b.group_path, b.index)
    return mutate(sid, f)

@app.post('/api/sessions/{sid}/section')
def section(sid: str, b: N):
    with DB.begin() as c:
        s, st = load(c, sid); cfg = s.config_json
        if s.status != 'in_progress' or not 0 <= b.sec <= len(cfg): raise HTTPException(409, 'Cannot open that page.')
        if any(d != t for d, t in E.progress(st, cfg)[:b.sec]): raise HTTPException(409, 'Please complete this section first.')
        c.execute(text("UPDATE sessions SET current_section=:n WHERE id=:i"), {'n': b.sec, 'i': sid})
        s = c.execute(text("SELECT s.id,s.status,s.current_section FROM sessions s WHERE s.id=:i"), {'i': sid}).first()
        return view(s, st, cfg)

@app.post('/api/sessions/{sid}/submit')
def submit(sid: str):
    with DB.begin() as c:
        s, st = load(c, sid); cfg = s.config_json
        if s.status != 'in_progress': raise HTTPException(409, 'Already submitted.')
        out, urg = E.issues(st, cfg); flags = E.urgent_flags(st, cfg)
        if not flags and any(x['sev'] == 'block' for x in out): raise HTTPException(409, 'Please complete all required answers first.')
        prof = {'answers': {p: (a['v'] if a['st'] == 'ok' else a['st']) for p, a in st['a'].items() if a['on']},
                'readable': E.profile(st, cfg), 'questionnaire': 'checkup v1', 'urgent': flags}
        h = hashlib.sha256(json.dumps(prof, sort_keys=True).encode()).hexdigest()
        n = c.execute(text("SELECT COALESCE(MAX(version_no),0)+1 FROM profile_snapshots WHERE session_id=:i"), {'i': sid}).scalar()
        snap_id = c.execute(text("INSERT INTO profile_snapshots(session_id,version_no,profile_json,content_hash) VALUES(:i,:n,CAST(:p AS JSONB),:h) RETURNING id"),
                            {'i': sid, 'n': n, 'p': json.dumps(prof), 'h': h}).scalar()
        if not flags:  # urgent cases get medical escalation, not a routine package
            rs = current_rules(c)
            pk = {'tests': E.build_package(st, rs.rules_json, cfg), 'ruleset_version': rs.version_no,
                  'generated_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
            c.execute(text("INSERT INTO packages(snapshot_id,ruleset_id,package_json) VALUES(:s,:r,CAST(:p AS JSONB))"),
                      {'s': snap_id, 'r': rs.id, 'p': json.dumps(pk)})
        c.execute(text("UPDATE sessions SET status='submitted', submitted_at=now() WHERE id=:i"), {'i': sid})
        v = view(s, st, cfg); v['submitted'] = True; return v

@app.post('/api/admin/submissions/{sid}/laya', dependencies=[Depends(admin)])
def laya_review(sid: str):
    with DB.begin() as c:
        s, _ = load(c, sid)
        if s.status != 'submitted': raise HTTPException(409, 'Submit the questionnaire first.')
        snap = c.execute(text("SELECT id,profile_json FROM profile_snapshots WHERE session_id=:i ORDER BY version_no DESC LIMIT 1"), {'i': sid}).first()
    res = laya_client.review(snap.profile_json['readable'])
    with DB.begin() as c:
        c.execute(text("INSERT INTO ai_summaries(snapshot_id,model_name,prompt_version,status,summary_json) VALUES(:s,:m,:p,:t,CAST(:j AS JSONB))"),
                  {'s': snap.id, 'm': res.get('model'), 'p': res.get('prompt_version'), 't': 'ok' if res['available'] else 'unavailable', 'j': json.dumps(res)})
    return res

def can_release(pk):
    """Patients only see a package built entirely from clinician-approved rules. SHOW_SAMPLE_PACKAGES=1 is for demos only."""
    return os.getenv('SHOW_SAMPLE_PACKAGES') == '1' or all(t.get('status') == 'approved' for t in pk['tests'])

@app.get('/api/sessions/{sid}/package')
def get_package(sid: str):
    with DB.begin() as c:
        s, _ = load(c, sid)
        if s.status != 'submitted': raise HTTPException(409, 'Submit the questionnaire first.')
        r = c.execute(text("SELECT ps.profile_json, p.package_json FROM profile_snapshots ps LEFT JOIN packages p ON p.snapshot_id=ps.id "
                           "WHERE ps.session_id=:i ORDER BY ps.version_no DESC, p.id DESC LIMIT 1"), {'i': sid}).first()
    if not r: raise HTTPException(404, 'No package for this questionnaire.')
    if r.profile_json.get('urgent'): return {'urgent': True, 'guidance': r.profile_json['urgent'][0]['guidance']}
    if not r.package_json: raise HTTPException(404, 'No package for this questionnaire.')
    if not can_release(r.package_json): return {'held': True}
    return r.package_json

# ---------------- Staff console (protected by ADMIN_TOKEN; real staff login comes later) ----------------
iso = lambda x: x.isoformat() if x else None
class RS(BaseModel): rules: list[dict]; note: str = ''; approved_by: str
class PV(BaseModel): session_id: str; rules: list[dict]

def known_ids(c):
    return E.all_ids(c.execute(text("SELECT config_json FROM questionnaire_versions WHERE status='published' ORDER BY version_no DESC LIMIT 1")).scalar())

def check_rules(rules, known):
    seen = set()
    for r in rules:
        err = E.validate_rule(r, known)
        if err: raise HTTPException(400, err)
        if r['id'] in seen: raise HTTPException(400, f"Duplicate rule id {r['id']}")
        seen.add(r['id'])

@app.get('/api/admin/overview', dependencies=[Depends(admin)])
def overview():
    q = """SELECT s.id, s.status, s.started_at, s.submitted_at,
      (SELECT a.value #>> '{}' FROM answers a WHERE a.session_id=s.id AND a.path='name' AND a.active) AS name,
      (SELECT jsonb_array_length(p.package_json->'tests') FROM packages p JOIN profile_snapshots ps ON ps.id=p.snapshot_id WHERE ps.session_id=s.id ORDER BY p.id DESC LIMIT 1) AS tests,
      s.urgent AS urgent, s.urgent_ack_at AS ack
      FROM sessions s ORDER BY (s.urgent AND s.urgent_ack_at IS NULL) DESC, s.started_at DESC LIMIT 200"""
    with DB.begin() as c: rows = c.execute(text(q)).all()
    items = [{'id': str(r.id), 'status': r.status, 'started_at': iso(r.started_at), 'submitted_at': iso(r.submitted_at),
              'name': r.name, 'tests': r.tests, 'urgent': bool(r.urgent), 'ack': iso(r.ack)} for r in rows]
    return {'stats': {'total': len(items), 'submitted': sum(i['status'] == 'submitted' for i in items),
                      'in_progress': sum(i['status'] == 'in_progress' for i in items), 'urgent': sum(i['urgent'] and not i['ack'] for i in items)}, 'items': items}

@app.get('/api/admin/submissions/{sid}', dependencies=[Depends(admin)])
def detail(sid: str):
    with DB.begin() as c:
        s, st = load(c, sid); cfg = s.config_json
        pk = c.execute(text("SELECT p.package_json FROM packages p JOIN profile_snapshots ps ON ps.id=p.snapshot_id WHERE ps.session_id=:i ORDER BY p.id DESC LIMIT 1"), {'i': sid}).first()
        ly = c.execute(text("SELECT a.summary_json FROM ai_summaries a JOIN profile_snapshots ps ON ps.id=a.snapshot_id WHERE ps.session_id=:i ORDER BY a.id DESC LIMIT 1"), {'i': sid}).first()
        ev = c.execute(text("SELECT path,event,at FROM answer_events WHERE session_id=:i ORDER BY id DESC LIMIT 40"), {'i': sid}).all()
    with DB.begin() as c2: ak = c2.execute(text("SELECT urgent_ack_at,urgent_ack_by FROM sessions WHERE id=:i"), {'i': sid}).first()
    val = lambda p: st['a'][p]['v'] if p in st['a'] and st['a'][p]['on'] and st['a'][p]['st'] == 'ok' else None
    out, urg = E.issues(st, cfg); nm = st['a'].get('name')
    return {'status': s.status, 'name': nm['v'] if nm and nm['on'] else None, 'urgent': urg, 'urgent_flags': E.urgent_flags(st, cfg),
            'contact': {'mobile': val('mobile'), 'emergency_name': val('ec_name'), 'emergency_number': val('ec_num')},
            'ack': {'at': iso(ak.urgent_ack_at), 'by': ak.urgent_ack_by} if ak and ak.urgent_ack_at else None,
            'released': can_release(pk.package_json) if pk else None, 'answers': E.profile(st, cfg),
            'progress': [{'title': x['title'], 'done': d, 'total': t} for x, (d, t) in zip(cfg, E.progress(st, cfg))],
            'package': pk.package_json if pk else None, 'laya': ly.summary_json if ly else None,
            'events': [{'path': r.path, 'event': r.event, 'at': iso(r.at)} for r in ev]}

class K(BaseModel): name: str

@app.post('/api/admin/submissions/{sid}/ack', dependencies=[Depends(admin)])
def ack(sid: str, b: K):
    if not b.name.strip(): raise HTTPException(400, 'Enter your name.')
    with DB.begin() as c:
        load(c, sid)
        c.execute(text("UPDATE sessions SET urgent_ack_at=now(), urgent_ack_by=:n WHERE id=:i AND urgent"), {'n': b.name.strip(), 'i': sid})
    return {'ok': True}

@app.get('/api/admin/rules', dependencies=[Depends(admin)])
def get_rules():
    with DB.begin() as c:
        cur = current_rules(c); ids = sorted(known_ids(c))
        hist = c.execute(text("SELECT version_no,approved_by,note,published_at FROM rule_sets ORDER BY version_no DESC LIMIT 20")).all()
    return {'version': cur.version_no, 'rules': cur.rules_json, 'questions': ids,
            'history': [{'version': r.version_no, 'approved_by': r.approved_by, 'note': r.note, 'at': iso(r.published_at)} for r in hist]}

@app.post('/api/admin/rules', dependencies=[Depends(admin)])
def save_rules(b: RS):
    if not b.approved_by.strip(): raise HTTPException(400, 'Enter the name of the clinician approving these rules.')
    with DB.begin() as c:
        check_rules(b.rules, known_ids(c))
        n = c.execute(text("SELECT COALESCE(MAX(version_no),0)+1 FROM rule_sets")).scalar()
        c.execute(text("UPDATE rule_sets SET status='retired' WHERE status='published'"))
        c.execute(text("INSERT INTO rule_sets(version_no,status,rules_json,note,approved_by,published_at) VALUES(:n,'published',CAST(:r AS JSONB),:t,:a,now())"),
                  {'n': n, 'r': json.dumps(b.rules), 't': b.note, 'a': b.approved_by.strip()})
    return {'version': n}

@app.post('/api/admin/preview', dependencies=[Depends(admin)])
def preview(b: PV):
    with DB.begin() as c:
        s, st = load(c, b.session_id); check_rules(b.rules, known_ids(c))
    return {'tests': E.build_package(st, b.rules, s.config_json)}

app.mount('/', StaticFiles(directory=BASE / 'static', html=True), name='static')

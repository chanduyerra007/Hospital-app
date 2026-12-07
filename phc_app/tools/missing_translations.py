"""Lists questionnaire strings that have no Telugu yet. Run:  python tools/missing_translations.py
Anything missing is shown in English to patients, so translators can work through this list."""
import json, pathlib
root = pathlib.Path(__file__).resolve().parent.parent
cfg = json.load(open(root / 'app' / 'questionnaire.json')); te = json.load(open(root / 'static' / 'i18n' / 'te.json'))
def collect(items, out):
    for it in items:
        for k in ('text', 'note', 'head', 'guidance', 'title', 'add', 'lab'):
            if isinstance(it.get(k), str): out.add(it[k])
        for o in it.get('o', []): out.add(o[1])
        if it['k'] == 'g': collect(it['children'], out)
for s in cfg:
    out = {s['title'], s['desc']}; collect(s['items'], out)
    miss = sorted(x for x in out if x not in te)
    print(f"{s['title']}: {len(out) - len(miss)}/{len(out)} translated")
    for m in miss: print('   -', m)

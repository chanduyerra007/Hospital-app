"""Laya is a DECISION model (yes/no probabilities). It never writes text and never changes answers or tests.
Called through Ollama's /v1/systemone endpoint. Results are advisory, for staff only."""
import os
PROMPT_VERSION = 'review-v2'
def C(id, label, q, no, yes, hint): return (id, label, q, {'false': no, 'true': yes}, hint)
CHECKS = [
 C('urgent_wording', 'Possible urgent symptom wording', 'Does this record describe a symptom that may need urgent medical attention?',
   'No urgent or severe symptom is described', 'A severe, sudden or worsening symptom is described', 'Look first. Hospital urgent-symptom rules still decide.'),
 C('ongoing_symptoms', 'Ongoing symptoms', 'Does the patient report symptoms that are present now?',
   'No current symptoms are reported', 'The patient reports current symptoms', 'Symptoms reported in the organ and reason sections.'),
 C('multi_system', 'More than one body system affected', 'Does the patient report problems in two or more different body systems?',
   'At most one body system is involved', 'Two or more body systems are involved', 'Useful for deciding who reviews the record.'),
 C('chronic_condition', 'Long-term condition', 'Does the patient have a long-term medical condition that is being managed?',
   'No long-term condition is reported', 'A long-term condition is reported', 'From conditions, medicines and organ answers.'),
 C('regular_medicines', 'Regular medicines', 'Does the patient take regular medicines?',
   'No regular medicines are reported', 'Regular medicines are reported', 'Check the medicine list for completeness.'),
 C('family_history', 'Family history of illness', 'Does the patient report serious medical conditions in close blood relatives?',
   'No family conditions are reported', 'Family conditions are reported', 'From the family history section.'),
 C('lifestyle_factors', 'Several lifestyle risk factors', 'Does the patient report several unhealthy lifestyle habits, such as tobacco, alcohol, inactivity, poor sleep or high stress?',
   'Few or no lifestyle risk factors are reported', 'Several lifestyle risk factors are reported', 'From the lifestyle section.'),
 C('sleep_stress', 'Poor sleep or high stress', 'Does the patient report poor sleep or high stress?',
   'No sleep or stress problem is reported', 'Poor sleep or high stress is reported', 'Staff may want to follow up gently.'),
 C('past_care', 'Past surgery, hospital stay or injury', 'Has the patient had surgery, a hospital stay, a blood transfusion or a serious injury?',
   'None of these are reported', 'At least one of these is reported', 'From the medical history section.'),
 C('unclear_record', 'Unclear or incomplete answers', 'Is important information in this record missing, unclear or contradictory?',
   'The record is clear and consistent', 'The record is missing, unclear or contradictory in important ways', 'Many Unknown or Unsure answers raise this.'),
]
_DROP = {'No', 'Never', 'None of these', 'No known allergies', 'No known conditions', 'Prefer not to answer'}

def _state(items, short=False):
    out = ['Answers from a patient attending a preventive health checkup. Unknown and Unsure mean the patient did not know.']; cur = None
    for i in items:
        a = ', '.join(map(str, i['answer'])) if isinstance(i['answer'], list) else str(i['answer'])
        if short and a in _DROP: continue
        if i['section'] != cur: cur = i['section']; out.append('\n## ' + cur)
        out.append(f"{i['question']}: {a}")
    return '\n'.join(out)

def review(items):
    import httpx
    url = os.getenv('LAYA_URL', '').rstrip('/').replace('localhost', '127.0.0.1'); model = os.getenv('LAYA_MODEL', 'laya:latest')
    if not url: return {'available': False, 'reason': 'Laya is not configured (LAYA_URL is empty).'}
    try:
        h = {'Authorization': 'Bearer ' + os.getenv('LAYA_API_KEY')} if os.getenv('LAYA_API_KEY') else {}
        qs = {c[0]: {'type': 'noul', 'instructions': c[2], 'criteria': c[3]} for c in CHECKS}
        for short in (False, True):
            r = httpx.post(url + '/v1/systemone', headers=h, timeout=180, json={'model': model, 'state': _state(items, short), 'questions': qs})
            if r.status_code == 400 and 'context length' in r.text and not short: continue
            break
        if r.status_code != 200:
            return {'available': False, 'reason': f'Ollama answered HTTP {r.status_code}: {r.text[:300]}'}
        a = r.json()['answers']
        return {'available': True, 'model': model, 'prompt_version': PROMPT_VERSION,
                'checks': [{'id': c[0], 'label': c[1], 'hint': c[4], 'probability': float(a[c[0]]['noul'])} for c in CHECKS]}
    except httpx.HTTPError as e:
        return {'available': False, 'reason': f'Cannot connect to {url}: {type(e).__name__} {e}'}
    except Exception as e:
        return {'available': False, 'reason': f'Unexpected Laya answer ({type(e).__name__})'}

"""Offline audit of the Android quiz catalog. Prints counts and issue locations only."""
from pathlib import Path
from collections import Counter
import csv, json, re, sys
root = Path(__file__).resolve().parents[1]
repo = root if (root/"catalog.json").is_file() else root.parent / "github_repo"
assets = root/"tools"/"assets" if repo == root else root/"app/src/main/assets"
index = json.loads((assets/"content_index.json").read_bytes())
files = {p.name for p in (repo/"images").iterdir() if p.is_file() and p.stat().st_size}
token = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>\\'"]+))[^>]*>|\{\{([^{}]+)}}""", re.I)
tags = Counter()
stats = Counter()
issues = Counter()
samples = {}
editor = {}
used, seen, nums = set(), set(), set()
def issue(label):
    issues[label] += 1
    samples.setdefault(label, []).append(location)
def name(s):
    return re.split('[?#]',s.strip().removeprefix('{{').removesuffix('}}').strip())[0].replace('\\','/').split('/')[-1]
def image(s):
    n = name(s)
    if n == 'default-image':
        stats['placeholder'] += 1
        return False
    stats['refs'] += 1
    real = aliases.get(n,n)
    if real not in files:
        issue('missing_image')
        return False
    used.add(real)
    return True
def scan(s):
    if not isinstance(s,str): return False
    matches = list(token.finditer(s))
    pics = [image(next(g for g in m.groups() if g)) for m in matches]
    plain = token.sub('',s)
    if re.search(r'<img\b|\{\{',plain,re.I): issue('bad_token')
    tags.update(t.lower() for t in re.findall(r'</?([a-zA-Z][\w-]*)\b[^<>]*>',plain))
    return any(pics) or bool(re.sub(r'</?[a-zA-Z][^<>]*>|&nbsp;', '', plain).strip())
def check_body(v):
    if isinstance(v,dict):
        if 'contentJson' in v:
            try: return check_body(json.loads(v['contentJson'])['blocks'])
            except (ValueError,TypeError,KeyError):
                issue('bad_document')
                return False
        if 'fileId' in v:
            stats['editor_images'] += 1
            matches = [f for f in files if f.startswith(v['fileId'])]
            if len(matches)!=1: issue('missing_editor_file')
            else:
                editor[v['fileId']] = matches[0]
                used.add(matches[0])
            return False
        return any([check_body(x) for k,x in v.items() if k not in ('id','type','version','style','variant','status')])
    if isinstance(v,list): return any([check_body(x) for x in v])
    return scan(v)
catalog = json.loads((repo/'catalog.json').read_bytes())['quizzes']
location = 'catalog.json'
inventory = {item['file']:item for item in catalog}
if not inventory or len(inventory)!=len(catalog) or len({q['id'] for q in catalog})!=len(catalog):
    issue('bad_catalog')
paths = sorted((repo/'quizzes').rglob('*.json'))
for missing in inventory.keys()-{p.relative_to(repo).as_posix() for p in paths}:
    location = missing
    issue('missing_quiz')
for path in paths:
    location = path.name
    try: t = json.loads(path.read_bytes())
    except ValueError:
        issue('invalid_json')
        continue
    item = inventory.get(path.relative_to(repo).as_posix())
    if not item: issue('unlisted_quiz')
    elif item['id']!=t['id'] or item['totalQuestions']!=len(t['questions']): issue('catalog_mismatch')
    if not t['questions']: issue('empty_quiz')
    stats['quizzes'] += 1
    topics = {x['id'] for x in t['topics']}
    ex = t['explanations']
    stats['explanations'] += len(ex)
    aliases = {}
    for k,v in ex.items():
        location = (path.name,k)
        if not k.isdigit() or not isinstance(v,dict) or str(v.get('id',k)) != k: issue('bad_explanation')
        elif not check_body({a:b for a,b in v.items() if a not in ('id','title')}): issue('empty_explanation')
    for q in t['questions']:
        key = str(q['id'])
        location = (path.name,key)
        stats['questions'] += 1
        if key in seen: issue('duplicate_id')
        seen.add(key)
        entry = index.get(key,{})
        aliases = entry.get('images',{})
        names = {name(n) for n in q.get('images',[])}
        for n,d in aliases.items():
            if d not in files or d not in names: issue('bad_alias')
        for n in q.get('images',[]): image(n)
        if not scan(q['text']): issue('blank_prompt')
        scan(q.get('hint'))
        for field,valid in [('topicIds',topics),('explanationIds',{int(k) for k in ex if k.isdigit()})]:
            ids = q.get(field)
            if not isinstance(ids,list) or any(x not in valid for x in ids): issue('broken_'+field)
            elif not ids:
                stats['empty_'+field] += 1
                if valid: stats['unassigned_'+field] += 1
        answers = q['answers']
        if not answers: issue('no_answers')
        if not any(a['status'] >= 1 for a in answers): issue('no_correct')
        match = q.get('questionType')=='MATCHING' or any('"left"' in a['text'] or '"right"' in a['text'] for a in answers)
        incomplete = False
        stats['matching_questions'] += match
        stats['ordered_candidates'] += any(a['status']>1 for a in answers)
        for a in answers:
            stats['answers'] += 1
            s = a['text']
            if not s.strip():
                stats['raw_blank_answers'] += 1
                s = entry.get('numbers',{}).get(str(a['id']),'')
                if s: nums.add((key,str(a['id'])))
            if match:
                stats['matching_pairs'] += 1
                try:
                    pair = json.loads(s)
                    if not isinstance(pair,dict) or not isinstance(pair['right'],(str,type(None))) or not isinstance(pair.get('left',''),(str,type(None))):
                        raise ValueError('invalid pair')
                    left, right = scan(pair.get('left')), scan(pair['right'])
                    if not left and not right: issue('empty_pair')
                    elif not left or not right:
                        stats['one_sided'] += 1
                        if a['status'] >= 1:
                            incomplete = True
                            issue('incomplete_correct_pair')
                    elif a['status'] == 0: stats['two_sided_distractors'] += 1
                except (ValueError,KeyError,TypeError): issue('bad_matching')
            elif not scan(s): issue('blank_answer')
        stats['questions_with_incomplete_pairs'] += incomplete
stats.update(files=len(files),unique_images=len(used),aliases=sum(len(v['images']) for v in index.values()),restored=len(nums))
location = 'index'
if index.keys()-seen: issue('unknown_index_question')
if {(k,a) for k,v in index.items() for a in v['numbers']}-nums: issue('unused_number')
asset = assets/'editor_images.txt'
mapping = ''.join(f'{k} {v}\n' for k,v in sorted(editor.items()))
if '--write-editor-index' in sys.argv:
    asset.write_text(mapping,encoding='utf8')
if not asset.exists() or asset.read_text(encoding='utf8') != mapping: issue('editor_index')
unsupported = sorted(tags.keys()-set('p br b strong i em sub sup u span'.split()))
if unsupported: issue('unsupported_html')
print(dict(stats))
print('tags',dict(tags),'unsupported',sorted(tags.keys()-set('p br b strong i em sub sup u span'.split())))
print('issues',dict(issues))
if '--csv' in sys.argv:
    target = Path(sys.argv[sys.argv.index('--csv')+1])
    with target.open('w',encoding='utf-8-sig',newline='') as f:
        writer = csv.writer(f,delimiter=';')
        writer.writerow(['Проверка','Файл','ID вопроса или пояснения','Количество'])
        for label,locations in samples.items():
            for loc,count in Counter(locations).items():
                file,ident = loc if isinstance(loc,tuple) else (loc,'')
                writer.writerow([label,file,ident,count])
else:
    print({k:v[:3] for k,v in samples.items()})
current = Counter((label,*loc) if isinstance(loc,tuple) else (label,loc,'')
                  for label,locations in samples.items() for loc in locations)
if '--baseline' in sys.argv:
    baseline = Path(sys.argv[sys.argv.index('--baseline')+1])
    with baseline.open(encoding='utf-8-sig',newline='') as f:
        rows = csv.reader(f,delimiter=';')
        next(rows)
        known = Counter({(label,file,ident):int(count) for label,file,ident,count in rows})
    print('Known:',sum((current & known).values()),'New:',sum((current-known).values()))
    current -= known
    for key,count in current.most_common(30): print('New issue:',key,count)
sys.exit(int(bool(current)))

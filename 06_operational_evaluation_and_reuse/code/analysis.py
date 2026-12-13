#!/usr/bin/env python3
"""Reproduce the CSV audit tables for the supplied Chapter 6 OVG snapshot.
Python 3.10+; standard library only. This script does not run Chapter 5 models.
It writes new analysis outputs and never edits the input workbooks/CSVs.
Screening rules apply to the hashed inputs in the delivered source manifest.
Review the rules before applying this script to a changed or extended corpus.
The styled report workbook and Word report are presentation outputs, not generated here.
"""
import argparse
from pathlib import Path
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--input-dir", type=Path, required=True)
parser.add_argument("--output-dir", type=Path, required=True)
args = parser.parse_args()
INPUT_DIR=args.input_dir.resolve()
OUTPUT_DIR=args.output_dir.resolve()
OUTPUT_DIR.mkdir(parents=True,exist_ok=True)
from pathlib import Path
import zipfile, xml.etree.ElementTree as ET, json, csv, re, hashlib, collections, time, sqlite3
base = INPUT_DIR
out = OUTPUT_DIR
out.mkdir(exist_ok=True)
NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main', 'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}

def xlsx_structure(path):
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read('xl/workbook.xml'))
        rels = ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))
        rd = {x.attrib['Id']: x.attrib['Target'] for x in rels}
        sheets = []
        for x in root.find('s:sheets', NS):
            target = rd[x.attrib['{' + NS['r'] + '}id']]
            target = target.lstrip('/') if target.startswith('/') else 'xl/' + target
            sheets.append((x.attrib['name'], target, z.getinfo(target).file_size))
        return {'sheets': sheets, 'shared_bytes': z.getinfo('xl/sharedStrings.xml').file_size if 'xl/sharedStrings.xml' in z.namelist() else 0, 'props': z.read('docProps/core.xml').decode() if 'docProps/core.xml' in z.namelist() else ''}
for name in ['All_Studies_Metadata NOHTML.xlsx', 'Oxford Studies.xlsx']:
    st = xlsx_structure(base / name)
    pass
pass

def load_shared(z):
    if 'xl/sharedStrings.xml' not in z.namelist():
        return []
    root = ET.fromstring(z.read('xl/sharedStrings.xml'))
    return [''.join((t.text or '' for t in si.iter('{' + NS['s'] + '}t'))) for si in root]

def colidx(ref):
    v = 0
    for c in re.match('[A-Z]+', ref).group():
        v = v * 26 + ord(c) - 64
    return v - 1

def stream_rows(path, sheet_path='xl/worksheets/sheet1.xml'):
    with zipfile.ZipFile(path) as z:
        shared = load_shared(z)
        for event, e in ET.iterparse(z.open(sheet_path), events=('end',)):
            if e.tag == '{' + NS['s'] + '}row':
                vals = {}
                for c in e.findall('s:c', NS):
                    idx = colidx(c.attrib['r'])
                    typ = c.attrib.get('t', 'n')
                    v = c.find('s:v', NS)
                    if typ == 'inlineStr':
                        value = ''.join((t.text or '' for t in c.iter('{' + NS['s'] + '}t')))
                    elif typ == 's':
                        value = shared[int(v.text)] if v is not None and v.text else ''
                    else:
                        value = v.text if v is not None and v.text is not None else ''
                    vals[idx] = value
                n = max(vals, default=-1) + 1
                yield (int(e.attrib['r']), [vals.get(i, '') for i in range(n)])
                e.clear()
srows = list(stream_rows(base / 'Oxford Studies.xlsx'))
pass
for r, v in srows[:14]:
    pass
gen = stream_rows(base / 'All_Studies_Metadata NOHTML.xlsx')
for j in range(7):
    r, v = next(gen)
    pass
gen.close()

t = time.time()
meta_path = base / 'All_Studies_Metadata NOHTML.xlsx'
it = stream_rows(meta_path)
hr, meta_headers = next(it)
mrows = []
blank_rows = []
for rn, values in it:
    values = values + [''] * (len(meta_headers) - len(values))
    if not any(values):
        blank_rows.append(rn)
        continue
    mrows.append((rn, tuple(values[:len(meta_headers)])))
pass
pcounts = collections.Counter((v[0] for rn, v in mrows))
pass
plist = sorted(pcounts)
for i, p in enumerate(plist):
    pass
study_headers = srows[0][1][:13]
reg = [{'source_row': rn, **dict(zip(study_headers, (v + [''] * 13)[:13]))} for rn, v in srows[1:] if any(v[:13])]
pass
for v in reg:
    pass

pass
pass
pass
for i, p in enumerate(plist[:90]):
    pass
pass
with open(out / 'source_project_titles.tsv', 'w') as f:
    for i, p in enumerate(plist):
        f.write(f'{i}\t{pcounts[p]}\t{p}\n')
pass
csvs = [base / n for n in ['BD-Ebov-01 CLINICAL DATABASE.csv', 'BD-Ebov-01 UK Diary.csv', 'BIO-001 Clinical Database.csv', 'BIO-001 Diary.csv', 'BIO-002 Clinical Databas.csv', 'BIO-002 Diary.csv', 'BIO-004 Clinical Database.csv', 'BIO-005 Clinical Database.csv', 'BIO-005 eDiary.csv', 'NIV001 Clinical Database.csv', 'NIV001 Diary.csv', 'ViTaL-01 CLINICAL DATABASE.csv', 'ViTaL-01 Diary.csv']]
recent = {}
for p in sorted(csvs):
    with p.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        cols = reader.fieldnames
        rr = list(reader)
    recent[p.name] = (cols, rr)
    pass

proj_rows = collections.defaultdict(list)
for rn, v in mrows:
    proj_rows[v[0]].append((rn, v))
nonstudy_names = [p for p in plist if any((w in p.lower() for w in ['mastering', 'participant management system', 'optout', 'project dashboards', 'batch locking', 'understanding rsv:', 'warm calling', 'ingr1d']))]
for p in nonstudy_names:
    pass
    pass
    for rn, v in proj_rows[p][:10]:
        pass
pass
for r in reg:
    if any((s in r['Study Name'].lower() for s in ['meningococcal b booster', 'hepb', 'vambox', 'resceu', 'revolve', 'bottleneck', 'aware'])):
        pass
runs = collections.Counter()
prev = None
for rn, v in mrows:
    if v[0] != prev:
        runs[v[0]] += 1
    prev = v[0]
pass
dups = {}
for p, rr in proj_rows.items():
    cc = collections.Counter((v[1] for _, v in rr))
    a = [(k, n) for k, n in cc.items() if n > 1]
    if a:
        dups[p] = a
pass
pass
pass

blocks = []
prev = None
for rn, v in mrows:
    if v[0] != prev:
        blocks.append({'block_id': f'P{len(blocks) + 1:03d}', 'title': v[0], 'rows': []})
    blocks[-1]['rows'].append((rn, v))
    prev = v[0]
same = [b for b in blocks if b['title'] == 'Meningococcal B Booster Vaccine in Young People']
pass
ab = [{v[1]: v for rn, v in b['rows']} for b in same]
pass
difflist = [(f, meta_headers[j], a[j], ab[1][f][j]) for f, a in ab[0].items() if f in ab[1] for j in range(1, 19) if a[j] != ab[1][f][j]]
pass

def family_of(title):
    t = title.casefold()
    if "what's the story" in t:
        return 'STORY'
    if 'be on the team' in t:
        return 'TEAM'
    if '6-in-1 part 2' in t:
        return '6-IN-1 PART 2'
    if '6 in 1' in t:
        return '6-IN-1 (part unspecified)'
    if 'resceu' in t:
        return 'RESCEU'
    if 'revolve' in t:
        return 'REVOLVE'
    if 'vambox' in t:
        return 'VAMBOX'
    if 'plavac' in t or t == 'plague reconsent':
        return 'PLAVAC'
    if 'salvo' in t:
        return 'SALVO'
    if 'nav igate' in t or 'navigate:' in t:
        return 'NAVIGATE'
    if 'bivista' in t:
        return 'BiVISTA'
    if 'bottlenecks' in t:
        return 'Bottlenecks'
    if 'rationale-15' in t:
        return 'RATIONALE-15'
    if 'nathis' in t:
        return 'NatHis-FAST'
    if 'pcv15-20' in t:
        return 'PCV15-20'
    if 'lassa ghana' in t:
        return 'LASSA GHANA'
    for term, label in [('bio-001', 'BIO-001'), ('bio-002', 'BIO-002'), ('bio-004', 'BIO-004'), ('bio-005', 'BIO-005'), ('bio-006', 'BIO-006'), ('niv001', 'NIV001'), ('vital-01', 'ViTaL-01'), ('magic-01', 'MAGIC-01'), ('legacy02', 'LEGACY02'), ('legacy03', 'LEGACY03'), ('legacy04', 'LEGACY04'), ('mers003', 'MERS003'), ('mucosal', 'MUCOSAL'), ('respecct', 'RESPECCT'), ('eclipse', 'ECLIPSE'), ('stellar', 'STELLAR'), ('sis4v', 'SIS4V'), ('aware', 'AWARE'), ('cchf', 'CCHF'), ('vasp', 'VASP'), ('vac 101', 'VAC101'), ('nosevacc', 'NoseVacc')]:
        if term in t:
            return label
    if title == 'Meningococcal B Booster Vaccine in Young People':
        return 'MenB booster (title-defined)'
    if title == 'INGR1D':
        return 'INGR1D'
    if t.startswith('understanding rsv:'):
        return 'Understanding RSV extension'
    return ''
fams = collections.defaultdict(list)
for b in blocks:
    fams[family_of(b['title'])].append(b)
for f, bs in sorted(fams.items()):
    pass
pass
for token in ['BIO', 'NIV', 'VITAL', 'PLAVAC', 'MERS003', 'STORY', 'TEAM', 'SALVO', 'INGR1D', '6-in-1']:
    matches = [r['source_row'] for r in reg if token.casefold() in ' '.join((str(x) for x in r.values())).casefold()]
    pass

pass
excl_titles = {'Oxford Vaccine Group Optout Register': 'Institution-wide mailing/opt-out administration, not a study-specific data-collection design.', 'Project Dashboards, Smart Functions, Smart Tables, & Smart Charts': 'Title identifies a REDCap demonstration of dashboard functionality; clinical-looking example fields do not establish a study.', 'Mastering Clinical Trials Data Management 2024': 'Course registration/feedback: labels request certificate name, affiliation and course attendance.', 'Warm calling': 'Generic contact collection with no identifiable study or clinical data-collection purpose in supplied metadata.', 'REDCap Batch Locking Desktop Application Development': 'Software development/test project: test notes and CRF locking/status fields.', 'REDCap Batch Locking Desktop Application Development 5000 records': 'Software test dataset identified in the title; no participant data are analysed.'}
for b in blocks:
    b['family'] = family_of(b['title'])
    b['start_row'] = b['rows'][0][0]
    b['end_row'] = b['rows'][-1][0]
    b['n_rows'] = len(b['rows'])
    if b['title'] in excl_titles:
        b['status'] = 'exclude_nonstudy'
        b['reason'] = excl_titles[b['title']]
    elif b['title'] == 'Participant Management System':
        b['status'] = 'pending_study_identity'
        b['reason'] = 'Clinical/recruitment and follow-up metadata are present, but a specific study cannot be established from the title; do not label as non-study.'
    elif b['title'].endswith('Development') or b['title'].startswith('Inactive '):
        b['status'] = 'separate_development_inactive'
        b['reason'] = 'Explicit Development or Inactive title; retain as a separate stratum, not additional independent evidence in the primary analysis.'
    elif b['block_id'] == same[1]['block_id']:
        b['status'] = 'separate_repeat_block'
        b['reason'] = f"Exact ordered repetition of all 18 metadata columns in {same[0]['block_id']}; same title, no project IDs. Excluded from the primary count to avoid possible duplicate ingestion; identity unresolved."
    else:
        b['status'] = 'include_study_related'
        b['reason'] = 'Study acronym/title and form content support study-related use; inclusion is provisional pending project-register reconciliation.'
pass
pass
pass

def raw_hash(values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
for b in blocks:
    b['hash_ordered18'] = raw_hash([list(v[1:]) for rn, v in b['rows']])
pass
pass
csv_dir = out / 'tables'
csv_dir.mkdir(exist_ok=True)

def write_csv(path, rows, fields=None):
    rows = list(rows)
    if fields is None:
        fields = list(rows[0]) if rows else []
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)
write_csv(csv_dir / 'study_register_source.csv', reg)
byreg = collections.defaultdict(list)
for r in reg:
    ids = re.findall('\\b(?:NCT\\d{8}|ISRCTN\\d{8})\\b', r['NCT Number'].upper())
    for rid in ids:
        byreg[rid].append(r)
pass
pass
for rid, rs in byreg.items():
    phases = set((r['Phase/Type'].strip() for r in rs if r['Phase/Type'].strip() not in ('', 'NA', 'N/A')))
    if len(phases) > 1:
        pass

def purpose_of(b):
    t = b['title'].casefold()
    if b['status'] == 'exclude_nonstudy':
        return 'Non-study administration / training / software'
    if 'participant management' in t:
        return 'Study operations / participant management'
    if 'diary' in t:
        return 'Participant diary'
    if 'medical record' in t and 'consent' in t:
        return 'Medical-record access consent'
    if 'consent' in t or t == 'plague reconsent' or t.startswith('understanding rsv:'):
        return 'Consent'
    if 'randomisation' in t or 'randomization' in t:
        return 'Randomisation'
    if 'lab database' in t:
        return 'Laboratory'
    if t.startswith('sae '):
        return 'Safety event'
    if any((k in t for k in ['psq', 'pre-screen', 'prescreen', 'online screening'])):
        return 'Pre-screening / recruitment'
    if 'email follow up' in t:
        return 'Follow-up'
    if 'survey' in t or 'questionnaire' in t:
        return 'Participant survey / questionnaire'
    if 'clinical database' in t or '- crfs' in t:
        return 'Clinical / CRF collection'
    if b['family'] == 'TEAM':
        return 'Participant survey / questionnaire' if len(b['rows']) < 40 else 'Participant follow-up / assessment'
    if b['family'] == 'STORY':
        return 'Participant survey / questionnaire'
    if b['family'] == 'RESCEU':
        return 'Participant assessment / diary'
    if b['family'] == 'INGR1D':
        return 'Consent / study screening'
    if b['family'] == 'MenB booster (title-defined)':
        return 'Participant diary'
    if b['family'] == 'VAMBOX':
        return 'Participant diary / follow-up'
    if b['family'] == '6-IN-1 (part unspecified)':
        return 'Clinical / CRF collection'
    return 'Study data collection (purpose to confirm)'
for b in blocks:
    b['purpose'] = purpose_of(b)
cross_rules = {'AWARE': ([13], 'Explicit distinctive AWARE acronym in project and register title/other ID.'), 'Bottlenecks': ([14, 15], 'Distinctive Bottlenecks title; register separates screening and visits.'), 'MenB booster (title-defined)': ([45], 'Exact project title equals register Study Name.'), 'VAMBOX': ([137, 138], 'Distinctive VAMBOX acronym; phase/type field conflicts with summary.'), 'REVOLVE': ([72, 73], 'Distinctive REVOLVE acronym; group rows differ in Phase/Type. Do not merge with RESOLVE solely because an NCT ID is shared.')}
reg_byrow = {r['source_row']: r for r in reg}
crosswalk = []
for b in blocks:
    f = b['family']
    if f == 'RESCEU':
        if 'season three' in b['title'].lower():
            matches, why = ([69], 'Explicit RESCEU case-control season three.')
        elif 'season two' in b['title'].lower():
            matches, why = ([70], 'Explicit RESCEU case-control season two.')
        elif 'Extension' in b['title']:
            matches, why = ([68, 69, 70], 'RESCEU family identifiable; extension not assigned to a particular protocol or season.')
        else:
            matches, why = ([68], 'Explicit RESCEU family; site/healthy-control project context not represented by a unique register row.')
    elif f in cross_rules:
        matches, why = cross_rules[f]
    else:
        matches, why = ([], 'No defensible study link identified in the supplied register using exact titles or distinctive explicit study identifiers.')
    rr = [reg_byrow[j] for j in matches]
    phasevals = sorted(set((r['Phase/Type'].strip() for r in rr if r['Phase/Type'].strip() not in ('', 'NA', 'N/A'))))
    status = 'no_link_in_supplied_register'
    if matches:
        status = 'exact_title_link' if f == 'MenB booster (title-defined)' else 'named_family_link'
    if f == 'VAMBOX':
        status = 'named_family_link_phase_conflict'
    if f == 'REVOLVE':
        status = 'named_family_link_phase_conflict'
    phase_report = phasevals[0] if len(phasevals) == 1 and f not in ('VAMBOX', 'REVOLVE') else 'Conflicting source descriptions' if f in ('VAMBOX', 'REVOLVE') else 'Not linked / not reported'
    b['register_rows'] = matches
    b['link_status'] = status
    b['phase_report'] = phase_report
    crosswalk.append({'block_id': b['block_id'], 'project_title': b['title'], 'provisional_family': f, 'scope_status': b['status'], 'link_status': status, 'Oxford_Studies_rows': '; '.join(map(str, matches)), 'register_study_names': ' | '.join((r['Study Name'] for r in rr)), 'link_basis': why, 'Phase_Type_as_supplied': ' | '.join((f"row {r['source_row']}: {r['Phase/Type']}" for r in rr)), 'phase_for_reporting': phase_report, 'population_as_supplied': ' | '.join((f"row {r['source_row']}: {r['Pediatrics/Adult']}" for r in rr)), 'allocation_as_supplied': ' | '.join((f"row {r['source_row']}: {r['Allocation']}" for r in rr)), 'design_as_supplied': ' | '.join((f"row {r['source_row']}: {r['Study design']}" for r in rr)), 'registration_IDs_as_supplied': ' | '.join((r['NCT Number'].strip() for r in rr)), 'supplied_URLs': ' | '.join((r['URL'] for r in rr)), 'qualification': 'Family-level link is not a verified REDCap-project-to-protocol link. Values transcribed from the supplied workbook; no online verification or correction.'})
pass
pass
pass
maxlens = {h: max((len(v[i]) for _, v in mrows)) for i, h in enumerate(meta_headers)}
pass
pass
pass
write_csv(csv_dir / 'study_crosswalk.csv', crosswalk)
screening = [{k: v for k, v in b.items() if k not in ('rows',)} for b in blocks]
(out / 'screening_rules.json').write_text(json.dumps(screening, ensure_ascii=False, indent=2))
pass

from html.parser import HTMLParser
import html, unicodedata, itertools, math

class PlainHTML(HTMLParser):

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in ('p', 'div', 'br', 'tr', 'td', 'th', 'li', 'table'):
            self.parts.append(' ')

    def handle_endtag(self, tag):
        if tag in ('p', 'div', 'tr', 'td', 'th', 'li', 'table'):
            self.parts.append(' ')

def text_plain(s):
    if '<' in s and re.search('</?[A-Za-z]', s):
        p = PlainHTML()
        try:
            p.feed(s)
            s = ''.join(p.parts)
        except Exception:
            pass
    return ' '.join(html.unescape(s).split())

def compare_cell(a, b, j, fieldtype):
    if j in (3, 5, 7) or (j == 6 and fieldtype != 'calc'):
        return text_plain(a) == text_plain(b)
    return a == b
bytitle = collections.defaultdict(list)
for b in blocks:
    bytitle[b['title']].append(b)
exp_cross = []
exp_changes = []
exp_field_changes = []
for filename, (headers, rr) in recent.items():
    title = filename[:-4]
    if title == 'BIO-002 Clinical Databas':
        title = 'BIO-002 Clinical Database'
    matches = bytitle.get(title, [])
    if not matches:
        matches = [b for b in blocks if b['title'].casefold() == title.casefold()]
    vals = [tuple([title] + [r.get(h, '') or '' for h in meta_headers[1:]]) for r in rr]
    family = 'BD-Ebov-01' if filename.startswith('BD-Ebov') else family_of(title)
    if not matches:
        exp_cross.append({'study_label': family, 'CSV_file': filename, 'portfolio_block': '', 'match_status': 'Absent from portfolio workbook', 'portfolio_rows': 0, 'CSV_rows': len(rr), 'common_variables': 0, 'only_portfolio': 0, 'only_CSV': len(rr), 'raw_identical_shared_fields': 0, 'raw_differing_shared_fields': 0, 'projection_equal_shared_fields': 0, 'residual_differing_shared_fields': 0, 'raw_differing_cells': 0, 'residual_differing_cells': 0, 'portfolio_source_rows': '', 'note': 'CSV is a separate supplement; not appended to primary portfolio counts.'})
        continue
    for b in matches:
        av = {v[1]: (rn, v) for rn, v in b['rows']}
        bv = {v[1]: (n + 2, v) for n, v in enumerate(vals)}
        common = sorted(av.keys() & bv.keys())
        onlya = sorted(av.keys() - bv.keys())
        onlyb = sorted(bv.keys() - av.keys())
        raw_same = norm_same = raw_cell = resid_cell = 0
        for field in common:
            ar, a = av[field]
            br, bv1 = bv[field]
            rchanges = [j for j in range(1, 19) if a[j] != bv1[j]]
            pchanges = [j for j in range(1, 19) if not compare_cell(a[j], bv1[j], j, bv1[4])]
            raw_same += int(not rchanges)
            norm_same += int(not pchanges)
            raw_cell += len(rchanges)
            resid_cell += len(pchanges)
            for j in pchanges:
                exp_changes.append({'portfolio_block': b['block_id'], 'CSV_file': filename, 'variable': field, 'column': meta_headers[j], 'portfolio_row': ar, 'CSV_row': br, 'portfolio_value': a[j], 'CSV_value': bv1[j], 'finding': 'Difference in supplied representations after the stated text-only projection; not a verified historical change.'})
            if pchanges:
                exp_field_changes.append({'portfolio_block': b['block_id'], 'CSV_file': filename, 'variable': field, 'status': 'shared_variable_with_residual_difference', 'portfolio_row': ar, 'CSV_row': br, 'differing_columns': '; '.join((meta_headers[j] for j in pchanges))})
        for field in onlya:
            exp_field_changes.append({'portfolio_block': b['block_id'], 'CSV_file': filename, 'variable': field, 'status': 'only_in_portfolio', 'portfolio_row': av[field][0], 'CSV_row': '', 'differing_columns': ''})
        for field in onlyb:
            exp_field_changes.append({'portfolio_block': b['block_id'], 'CSV_file': filename, 'variable': field, 'status': 'only_in_CSV', 'portfolio_row': '', 'CSV_row': bv[field][0], 'differing_columns': ''})
        exp_cross.append({'study_label': family, 'CSV_file': filename, 'portfolio_block': b['block_id'], 'match_status': 'Title-linked; versions compared', 'portfolio_rows': len(av), 'CSV_rows': len(bv), 'common_variables': len(common), 'only_portfolio': len(onlya), 'only_CSV': len(onlyb), 'raw_identical_shared_fields': raw_same, 'raw_differing_shared_fields': len(common) - raw_same, 'projection_equal_shared_fields': norm_same, 'residual_differing_shared_fields': len(common) - norm_same, 'raw_differing_cells': raw_cell, 'residual_differing_cells': resid_cell, 'portfolio_source_rows': f"Sheet1 rows {b['start_row']}-{b['end_row']}", 'note': 'Identity linked by supplied title; original project ID, approved version and build dates unavailable. Text projection strips HTML/unescapes/collapses whitespace only in human-readable columns.'})
for x in exp_cross:
    pass
pass
write_csv(csv_dir / 'experimental_export_crosswalk.csv', exp_cross)
write_csv(csv_dir / 'experimental_cell_differences.csv', exp_changes)
write_csv(csv_dir / 'experimental_field_differences.csv', exp_field_changes)

pass
for x in exp_changes[:20]:
    pass
pass
n = 0
for x in exp_changes:
    if x['column'] in ['Branching Logic (Show field only if...)', 'Text Validation Min', 'Text Validation Max', 'Required Field?', 'Field Type']:
        pass
        n += 1
        if n >= 25:
            break
pass

def ws(s):
    return ' '.join(s.split())

def destructive_strip(s):
    return re.sub('<[^>]*>', '', s)

def html_span_is_tag(span):
    return bool(re.match('^</?[A-Za-z][A-Za-z0-9]*(?:\\s|/?>)', span))
integrity_detail = []
integrity_counts = collections.Counter()
for x in exp_changes:
    col = x['column']
    a = x['portfolio_value']
    b = x['CSV_value']
    if col in ('Branching Logic (Show field only if...)', 'Field Annotation') or (col == 'Choices, Calculations, OR Slider Labels' and any((b1['block_id'] == x['portfolio_block'] and next((v[4] for rn, v in b1['rows'] if v[1] == x['variable']), '') == 'calc' for b1 in blocks))):
        if ws(a) == ws(b):
            status = 'Whitespace-only difference'
        elif ws(a) == ws(destructive_strip(b)):
            spans = re.findall('<[^>]*>', b)
            status = 'Matches angle-bracket deletion' if any((not html_span_is_tag(z) for z in spans)) else 'Matches HTML removal'
        else:
            status = 'Other residual difference'
        integrity_counts[col, status] += 1
        if status == 'Matches angle-bracket deletion':
            integrity_detail.append({**x, 'finding': status, 'removed_fragments': ' || '.join(re.findall('<[^>]*>', b)), 'interpretation': 'Source-extract discrepancy consistent with removal of comparison syntax or logic fragments. Processing history and approved original version are not supplied.'})
pass
pass
for x in integrity_detail[:6]:
    pass
write_csv(csv_dir / 'logic_integrity_discrepancies.csv', integrity_detail)

pass
pass
n = 0
for x in exp_changes:
    if x['column'] == 'Choices, Calculations, OR Slider Labels' and ('if(' in x['CSV_value'].lower() or 'datediff(' in x['CSV_value'].lower()):
        pass
        n += 1
        if n == 8:
            break
pass
pass

from collections import defaultdict, Counter
t = time.time()
FIELDS = {'project': 0, 'variable': 1, 'form': 2, 'section': 3, 'type': 4, 'label': 5, 'choices': 6, 'note': 7, 'validation': 8, 'min': 9, 'max': 10, 'identifier': 11, 'branch': 12, 'required': 13, 'alignment': 14, 'question_no': 15, 'matrix': 16, 'rank': 17, 'annotation': 18}
input_types = {'text', 'radio', 'dropdown', 'textarea', 'checkbox', 'yesno'}
field_records = []
form_records = []
project_stats = []
field_by_locator = {}
for b in blocks:
    fieldset = {v[1] for rn, v in b['rows']}
    f2form = {v[1]: v[2] for rn, v in b['rows']}
    effsecs = {}
    bfields = []
    for rn, v in b['rows']:
        if v[3]:
            effsecs[v[2]] = v[3]
        sec = effsecs.get(v[2], '')
        label = ws(unicodedata.normalize('NFC', v[5]))
        payload2 = [v[4], label, v[6], ws(v[7]), v[8], v[9], v[10]]
        payload3 = payload2 + [v[2], sec, v[12], v[13], v[18], v[11], v[16], v[17]]
        rec = {'row': rn, 'block': b['block_id'], 'title': b['title'], 'family': b['family'], 'scope': b['status'], 'purpose': b['purpose'], 'variable': v[1], 'form': v[2], 'type': v[4], 'label': label, 'section': sec, 'sig_prompt': raw_hash(label), 'sig_response': raw_hash(payload2), 'sig_context': raw_hash(payload3), 'sig_export': raw_hash(v[1:]), 'input': v[4] in input_types, 'values': v}
        field_records.append(rec)
        bfields.append(rec)
        field_by_locator[b['block_id'], v[1]] = rec
    forms = defaultdict(list)
    for f in bfields:
        forms[f['form']].append(f)
    for name, fr in forms.items():
        form_records.append({'block_id': b['block_id'], 'project_title': b['title'], 'provisional_family': b['family'], 'scope_status': b['status'], 'project_purpose': b['purpose'], 'form_name': name, 'first_source_row': min((f['row'] for f in fr)), 'last_source_row': max((f['row'] for f in fr)), 'field_rows': len(fr), 'input_field_rows': sum((f['input'] for f in fr)), 'descriptive_rows': sum((f['type'] == 'descriptive' for f in fr)), 'calculated_rows': sum((f['type'] == 'calc' for f in fr)), 'branching_rows': sum((bool(f['values'][12]) for f in fr)), 'annotation_rows': sum((bool(f['values'][18]) for f in fr)), 'section_headers': sum((bool(f['values'][3]) for f in fr)), 'ordered_export_signature': raw_hash([f['sig_export'] for f in fr]), 'signature_warning': 'Literal stored-metadata equality only; input NOHTML transformation can have removed logic.'})
    project_stats.append({'block_id': b['block_id'], 'project_title': b['title'], 'provisional_family': b['family'], 'scope_status': b['status'], 'screening_reason': b['reason'], 'project_purpose': b['purpose'], 'source_start_row': b['start_row'], 'source_end_row': b['end_row'], 'field_rows': len(bfields), 'form_occurrences': len(forms), 'input_field_rows': sum((f['input'] for f in bfields)), 'descriptive_rows': sum((f['type'] == 'descriptive' for f in bfields)), 'calculated_rows': sum((f['type'] == 'calc' for f in bfields)), 'file_rows': sum((f['type'] == 'file' for f in bfields)), 'unique_field_names': len(fieldset), 'blank_label_rows': sum((not f['label'] for f in bfields)), 'blank_label_input_rows': sum((not f['label'] and f['input'] for f in bfields)), 'branching_rows': sum((bool(f['values'][12]) for f in bfields)), 'annotation_rows': sum((bool(f['values'][18]) for f in bfields)), 'required_rows': sum((f['values'][13] == 'y' for f in bfields)), 'validation_type_rows': sum((bool(f['values'][8]) for f in bfields)), 'range_bound_rows': sum((bool(f['values'][9] or f['values'][10]) for f in bfields)), 'matrix_rows': sum((bool(f['values'][16]) for f in bfields)), 'register_rows': '; '.join(map(str, b['register_rows'])), 'register_link_status': b['link_status'], 'reported_phase_type': b['phase_report'], 'ordered_export_signature': b['hash_ordered18'], 'data_status': 'Processed metadata snapshot; original project ID, extraction date and approval status not supplied'})
pass
primary_fields = [r for r in field_records if r['scope'] == 'include_study_related']
primary_forms = [r for r in form_records if r['scope_status'] == 'include_study_related']
pass
pass
write_csv(csv_dir / 'project_inventory.csv', project_stats)
write_csv(csv_dir / 'form_inventory.csv', form_records)
import pickle
pass
pass

pinput = [r for r in primary_fields if r['input'] and r['label']]
siggroups = {}
recurrence = []
for sig, title in [('sig_prompt', 'Prompt text'), ('sig_response', 'Prompt + response metadata'), ('sig_context', 'Prompt + response + recorded context'), ('sig_export', 'All 18 export columns')]:
    gg = defaultdict(list)
    for r in pinput:
        gg[r[sig]].append(r)
    siggroups[sig] = gg
    categories = Counter()
    groupstats = Counter()
    for k, rr in gg.items():
        bb = {x['block'] for x in rr}
        ff = {x['family'] for x in rr}
        cat = 'Between provisional families' if len(ff) > 1 else 'Between blocks in one family' if len(bb) > 1 else 'Within one block only' if len(rr) > 1 else 'Single occurrence'
        categories[cat] += len(rr)
        groupstats[cat] += 1
    for cat in ['Single occurrence', 'Within one block only', 'Between blocks in one family', 'Between provisional families']:
        recurrence.append({'comparison_signature': title, 'recurrence_class': cat, 'field_occurrences': categories[cat], 'signature_groups': groupstats[cat], 'eligible_occurrences': len(pinput), 'scope': 'Primary study-related set; input-type fields with non-empty labels', 'interpretation': 'Literal recurrence in processed metadata; family labels provisional; no semantic equivalence, provenance or re-use acceptance inferred.'})
    pass
family_inventory = []
for fam in sorted({r['family'] for r in primary_fields}):
    bs = [r for r in project_stats if r['scope_status'] == 'include_study_related' and r['provisional_family'] == fam]
    rr = [r for r in primary_fields if r['family'] == fam]
    family_inventory.append({'provisional_family': fam, 'source_blocks': len(bs), 'form_occurrences': sum((x['form_occurrences'] for x in bs)), 'field_rows': len(rr), 'input_field_rows': sum((x['input'] for x in rr)), 'descriptive_rows': sum((x['type'] == 'descriptive' for x in rr)), 'calculated_rows': sum((x['type'] == 'calc' for x in rr)), 'unique_field_names': len({x['variable'] for x in rr}), 'unique_prompt_signatures': len({x['sig_prompt'] for x in rr if x['input'] and x['label']}), 'unique_response_signatures': len({x['sig_response'] for x in rr if x['input'] and x['label']}), 'linked_register_rows': '; '.join(sorted(set((q for b in bs for q in b['register_rows'].split('; ') if q)), key=int)), 'recorded_phase_type': ' | '.join(sorted(set((b['reported_phase_type'] for b in bs)))), 'interpretation': 'Grouping by explicit study acronym/title, not a verified count of distinct clinical protocols.'})
pass
top_defs = []
for key, rr in siggroups['sig_response'].items():
    ff = {r['family'] for r in rr}
    if len(ff) < 2:
        continue
    v = rr[0]['values']
    top_defs.append({'response_signature': key, 'prompt': rr[0]['label'], 'field_type': v[4], 'response_definition': v[6], 'field_note': v[7], 'validation_type': v[8], 'validation_min': v[9], 'validation_max': v[10], 'occurrences': len(rr), 'source_blocks': len({r['block'] for r in rr}), 'provisional_families': len(ff), 'recorded_context_variants': len({r['sig_context'] for r in rr}), 'families': '; '.join(sorted(ff)), 'example_source': f"Sheet1!row {rr[0]['row']}; {rr[0]['block']}; {rr[0]['variable']}", 'interpretation': 'Candidate for contextual review only; identical response metadata does not establish interchangeable questions.'})
top_defs.sort(key=lambda r: (-r['provisional_families'], -r['occurrences'], r['response_signature']))
pass
for x in top_defs[:10]:
    pass
variants = []
for key, rr in siggroups['sig_prompt'].items():
    families = {r['family'] for r in rr}
    resp = {r['sig_response'] for r in rr}
    con = {r['sig_context'] for r in rr}
    if len(resp) < 2 or len(families) < 2:
        continue
    variants.append({'prompt_signature': key, 'prompt': rr[0]['label'], 'occurrences': len(rr), 'source_blocks': len({r['block'] for r in rr}), 'provisional_families': len(families), 'response_variants': len(resp), 'recorded_context_variants': len(con), 'type_variants': '; '.join(sorted({r['type'] for r in rr})), 'example_source_rows': '; '.join((str(r['row']) for r in rr[:5])), 'families': '; '.join(sorted(families)), 'interpretation': 'Same wording has different response or validation metadata; not an adjudicated semantic mismatch.'})
variants.sort(key=lambda x: (-x['provisional_families'], -x['response_variants']))
pass
form_groups = defaultdict(list)
for r in primary_forms:
    form_groups[r['ordered_export_signature']].append(r)
form_recur = []
for key, rr in form_groups.items():
    if len(rr) < 2 or rr[0]['field_rows'] < 3:
        continue
    ff = {r['provisional_family'] for r in rr}
    form_recur.append({'ordered_export_signature': key, 'form_name': rr[0]['form_name'], 'fields_per_form': rr[0]['field_rows'], 'form_occurrences': len(rr), 'source_blocks': len({r['block_id'] for r in rr}), 'provisional_families': len(ff), 'family_names': '; '.join(sorted(ff)), 'block_ids': '; '.join((r['block_id'] for r in rr)), 'example_source_rows': '; '.join((str(r['first_source_row']) for r in rr[:5])), 'interpretation': 'Identical ordered values of all 18 columns in the supplied extract; not an identity or semantic-equivalence claim.'})
form_recur.sort(key=lambda x: (-x['provisional_families'], -x['form_occurrences'], -x['fields_per_form']))
pass
for x in form_recur[:10]:
    pass
write_csv(csv_dir / 'recurrence_summary.csv', recurrence)
write_csv(csv_dir / 'family_inventory.csv', family_inventory)
write_csv(csv_dir / 'recurring_response_definitions.csv', top_defs)
write_csv(csv_dir / 'same_prompt_different_definitions.csv', variants)
write_csv(csv_dir / 'identical_stored_forms.csv', form_recur)

block_groups = defaultdict(list)
for b in blocks:
    block_groups[b['hash_ordered18']].append(b)
block_repeat = []
for sig, bs in block_groups.items():
    if len(bs) > 1:
        block_repeat.append({'ordered_export_signature': sig, 'block_count': len(bs), 'rows_per_block': bs[0]['n_rows'], 'title_count': len({b['title'] for b in bs}), 'block_ids': '; '.join((b['block_id'] for b in bs)), 'project_titles': ' | '.join((b['title'] for b in bs)), 'families': '; '.join(sorted({b['family'] for b in bs})), 'treatment': 'Different-title/site blocks retained as separate contexts. Only the documented repeated same-title block is separate from primary analysis.'})
pass
write_csv(csv_dir / 'identical_stored_project_blocks.csv', block_repeat)
feature_specs = [('Non-empty branching expression', lambda v: bool(v[12])), ('Calculated field type', lambda v: v[4] == 'calc'), ('Non-empty field annotation', lambda v: bool(v[18])), ('Numeric/date validation type recorded', lambda v: bool(v[8])), ('At least one min/max bound recorded', lambda v: bool(v[9] or v[10])), ('Required flag set to y', lambda v: v[13] == 'y'), ('Identifier flag set to y', lambda v: v[11] == 'y'), ('Matrix group recorded', lambda v: bool(v[16])), ('Section header recorded on row', lambda v: bool(v[3])), ('Field note recorded', lambda v: bool(v[7])), ('Non-empty supplied choices/calculation column', lambda v: bool(v[6])), ('Empty label', lambda v: not v[5].strip())]
features = []
for name, test in feature_specs:
    matched = [f for f in primary_fields if test(f['values'])]
    features.append({'feature': name, 'field_rows': len(matched), 'denominator': len(primary_fields), 'source_blocks': len({r['block'] for r in matched}), 'scope': 'Primary study-related set', 'qualification': 'Presence in processed source only; not completeness, executability or validation evidence.'})
ftsummary = [{'field_type_as_supplied': typ, 'field_rows': n, 'denominator': len(primary_fields), 'analytical_group': 'Input-capable field' if typ in input_types else 'Descriptive' if typ == 'descriptive' else 'Calculated' if typ == 'calc' else 'File attachment', 'qualification': 'Not a count of unique questions or clinical observations.'} for typ, n in Counter((f['type'] for f in primary_fields)).most_common()]
pass
write_csv(csv_dir / 'metadata_feature_coverage.csv', features)
write_csv(csv_dir / 'field_type_summary.csv', ftsummary)
purpose_summary = []
for purpose in sorted({b['project_purpose'] for b in project_stats if b['scope_status'] == 'include_study_related'}):
    ps = [b for b in project_stats if b['scope_status'] == 'include_study_related' and b['project_purpose'] == purpose]
    purpose_summary.append({'project_purpose': purpose, 'source_blocks': len(ps), 'form_occurrences': sum((p['form_occurrences'] for p in ps)), 'field_rows': sum((p['field_rows'] for p in ps)), 'input_field_rows': sum((p['input_field_rows'] for p in ps)), 'basis': 'Provisional title/content review; not Chapter 5 automated classification.'})
write_csv(csv_dir / 'project_purpose_summary.csv', purpose_summary)
phase_summary = []
for phase in sorted({b['reported_phase_type'] for b in project_stats if b['scope_status'] == 'include_study_related'}):
    ps = [b for b in project_stats if b['scope_status'] == 'include_study_related' and b['reported_phase_type'] == phase]
    phase_summary.append({'phase_type_reporting_state': phase, 'source_blocks': len(ps), 'provisional_families': len({p['provisional_family'] for p in ps}), 'field_rows': sum((p['field_rows'] for p in ps)), 'denominator_blocks': 233, 'basis': 'Supplied Oxford Studies.xlsx only; unresolved/conflicting descriptions not corrected.'})
write_csv(csv_dir / 'linked_phase_coverage.csv', phase_summary)
reg_issues = []
for rid, rs in byreg.items():
    if len(rs) > 1:
        reg_issues.append({'issue': 'Repeated registration identifier', 'source_rows': '; '.join((str(r['source_row']) for r in rs)), 'identifier': rid, 'detail': ' | '.join((f"{r['Study Name']}: {r['Phase/Type']}" for r in rs)), 'interpretation': 'May denote cohorts, related projects or inconsistent entries; not independent studies solely because there are separate rows.'})
for idx in [9, 137, 138]:
    r = reg_byrow[idx]
    reg_issues.append({'issue': 'Phase/type field differs from or omits phase stated in summary', 'source_rows': str(idx), 'identifier': r['NCT Number'].strip(), 'detail': f"Phase/Type={r['Phase/Type']!r}; Summary={r['Summary']}", 'interpretation': 'Retain both supplied descriptions; author/primary-document review required. No external correction made.'})
for idx in [77, 78, 120, 122]:
    r = reg_byrow[idx]
    if idx in [77, 78]:
        reg_issues.append({'issue': 'Study-name and Other Study ID differ', 'source_rows': str(idx), 'identifier': r['NCT Number'].strip(), 'detail': f"{r['Study Name']} | {r['Other Study ID Numbers']}", 'interpretation': 'Do not use the entry to force a project link without clarification.'})
write_csv(csv_dir / 'study_register_review_queries.csv', reg_issues)
pass

def nl_to_pipe(s):
    return '|'.join((x.strip() for x in s.splitlines()))
integrity_all = []
common_expression_cells = Counter()
for x in exp_cross:
    if not x['portfolio_block']:
        continue
    b = next((bb for bb in blocks if bb['block_id'] == x['portfolio_block']))
    av = {v[1]: (rn, v) for rn, v in b['rows']}
    fname = x['CSV_file']
    hdr, rs = recent[fname]
    for ci, r in enumerate(rs, 2):
        f = r[meta_headers[1]]
        if f not in av:
            continue
        ar, a = av[f]
        for j in (6, 12, 18):
            if j == 6 and a[4] != 'calc':
                continue
            bval = r.get(meta_headers[j], '') or ''
            aval = a[j]
            if not (aval.strip() or bval.strip()):
                continue
            col = meta_headers[j]
            common_expression_cells[col] += 1
            if aval == bval:
                st = 'Identical strings'
            elif ws(aval) == ws(bval):
                st = 'Whitespace-only difference'
            elif ws(aval) == ws(destructive_strip(bval)) and any((not html_span_is_tag(z) for z in re.findall('<[^>]*>', bval))):
                st = 'Matches angle-bracket deletion'
            elif j == 6 and ws(aval) == ws(nl_to_pipe(bval)):
                st = 'Matches newline-to-pipe substitution'
            elif j == 6 and ws(aval) == ws(nl_to_pipe(destructive_strip(bval))) and any((not html_span_is_tag(z) for z in re.findall('<[^>]*>', bval))):
                st = 'Matches angle-bracket deletion plus newline-to-pipe substitution'
            else:
                st = 'Other difference'
            integrity_all.append({'portfolio_block': b['block_id'], 'CSV_file': fname, 'variable': f, 'column': col, 'portfolio_row': ar, 'CSV_row': ci, 'status': st, 'portfolio_value': aval, 'CSV_value': bval, 'removed_fragments': ' || '.join(re.findall('<[^>]*>', bval)) if 'angle-bracket' in st else '', 'interpretation': 'Paired-source discrepancy classification only. The exact preprocessing history and original approved versions remain unverified.'})
int_summary = []
for (col, st), n in sorted(Counter(((r['column'], r['status']) for r in integrity_all)).items()):
    int_summary.append({'column': col, 'comparison_outcome': st, 'paired_cells': n, 'paired_nonempty_denominator': common_expression_cells[col], 'basis': 'Variables present in both a title-linked portfolio block and a supplied CSV; a cell is included if either value is non-empty.'})
pass
for r in int_summary:
    pass
int_conc = [r for r in integrity_all if 'angle-bracket' in r['status'] or 'newline-to-pipe' in r['status']]
pass
write_csv(csv_dir / 'expression_integrity_summary.csv', int_summary)
write_csv(csv_dir / 'paired_expression_audit.csv', integrity_all)
write_csv(csv_dir / 'expression_processing_discrepancies.csv', int_conc)
chosen = []
for fname, var, col in [('BIO-001 Clinical Database.csv', 'ae_ddiff_vacc1', meta_headers[12]), ('BIO-001 Clinical Database.csv', 'c10_am_diapb_range', meta_headers[12]), ('BIO-001 Clinical Database.csv', 'ae_causality', meta_headers[18]), ('BIO-001 Clinical Database.csv', 'c14_am_bc_alt_ae', meta_headers[6])]:
    a = next((r for r in integrity_all if r['CSV_file'] == fname and r['variable'] == var and (r['column'] == col)), None)
    if a:
        chosen.append(a)
pass
write_csv(csv_dir / 'expression_integrity_examples.csv', chosen)
current_exp_families = ['BIO-001', 'BIO-002', 'BIO-004', 'BIO-005', 'NIV001', 'ViTaL-01', 'BD-Ebov-01']
exp_studies = []
for f in current_exp_families:
    bs = [b for b in blocks if b['family'] == f]
    cs = [c for c in exp_cross if c['study_label'] == f]
    exp_studies.append({'study_label': f, 'portfolio_source_blocks': len(bs), 'primary_portfolio_blocks': sum((b['status'] == 'include_study_related' for b in bs)), 'portfolio_field_rows_all_strata': sum((b['n_rows'] for b in bs)), 'matched_individual_CSVs': sum((bool(c['portfolio_block']) for c in cs)), 'individual_CSVs_supplied': len(cs), 'individual_CSV_field_rows': sum((c['CSV_rows'] for c in cs)), 'register_link_in_Oxford_Studies': 'Not identified in supplied register', 'build_dates': 'Not supplied', 'executed_test_evidence': 'Not supplied', 'attributable_time_records': 'Not supplied', 'approved_version_ID': 'Not supplied', 'Chapter_5_experiment_use': 'Author identifies these as experimental studies; no train/test/held-out manifest supplied', 'status': 'Retain experimental CSVs separately; do not append to portfolio or infer temporal direction from file order.'})
write_csv(csv_dir / 'experimental_study_readiness.csv', exp_studies)

scope_sets = [('S0 supplied workbook', set((b['block_id'] for b in blocks))), ('S1 non-study projects excluded', set((b['block_id'] for b in blocks if b['status'] != 'exclude_nonstudy'))), ('S2 primary study-related set', set((b['block_id'] for b in blocks if b['status'] == 'include_study_related'))), ('S3 primary plus named development/inactive', set((b['block_id'] for b in blocks if b['status'] in ('include_study_related', 'separate_development_inactive'))))]
scope_metrics = []
for label, ids in scope_sets:
    rr = [r for r in field_records if r['block'] in ids]
    bs = [b for b in blocks if b['block_id'] in ids]
    scope_metrics.append({'scope': label, 'source_blocks': len(ids), 'distinct_project_titles': len({b['title'] for b in bs}), 'provisional_named_families': len({b['family'] for b in bs if b['family']}), 'field_rows': len(rr), 'form_occurrences': sum((r['block_id'] in ids for r in form_records)), 'distinct_form_names': len({r['form'] for r in rr}), 'distinct_field_names': len({r['variable'] for r in rr}), 'input_field_rows': sum((r['input'] for r in rr)), 'descriptive_rows': sum((r['type'] == 'descriptive' for r in rr)), 'calculated_rows': sum((r['type'] == 'calc' for r in rr)), 'file_rows': sum((r['type'] == 'file' for r in rr)), 'qualification': 'Source blocks are not verified project IDs; named families are not confirmed distinct studies.'})
pass
write_csv(csv_dir / 'scope_sensitivity.csv', scope_metrics)
manifest = []
for name in ['All_Studies_Metadata NOHTML.xlsx', 'Oxford Studies.xlsx'] + sorted(recent):
    p = base / name
    props = {}
    if p.suffix == '.xlsx':
        root = ET.fromstring(xlsx_structure(p)['props'])
        for ch in root:
            props[ch.tag.split('}')[-1]] = ch.text or ''
    manifest.append({'source_id': f'SRC{len(manifest) + 1:02d}', 'filename': name, 'size_bytes': p.stat().st_size, 'SHA256': hashlib.sha256(p.read_bytes()).hexdigest(), 'workbook_created_property': props.get('created', ''), 'workbook_modified_property': props.get('modified', ''), 'role': 'Portfolio metadata' if name.startswith('All_') else 'Study-information source' if name == 'Oxford Studies.xlsx' else 'Separately supplied experimental dictionary', 'qualification': 'Workbook properties describe document metadata, not verified export, build, approval or observation dates.'})
write_csv(csv_dir / 'source_manifest.csv', manifest)
queries = [('Q01', 'High', 'Source fidelity', 'All_Studies_Metadata NOHTML.xlsx', 'Restore access to an unstripped metadata export or the original preprocessing procedure. Do not repair expressions by inference.', 'Paired CSV checks identify exact deletion-pattern matches in logic-bearing cells.'), ('Q02', 'High', 'Project identity', 'All_Studies_Metadata NOHTML.xlsx', 'Provide project IDs, source-system identifiers, export dates and a project-to-study register.', 'Study Name is a title column; one title appears in two identical blocks.'), ('Q03', 'High', 'Eligibility approval', 'Project inventory', 'Confirm proposed non-study exclusions and the treatment of development/inactive projects.', 'Six non-study blocks excluded; one unidentified clinical participant-management block held pending.'), ('Q04', 'High', 'Study coverage', 'Oxford Studies.xlsx', 'Supply recent study context for unlinked families; review named-family links before treating them as protocol-level matches.', 'Only six provisional families have source-supported links; seven experimental study labels are not identified in this register.'), ('Q05', 'High', 'Experiment linkage', 'Seven experimental studies', 'Record whether portfolio material overlaps Chapter 5 development/training/held-out data before any modelling or tuning.', 'This analysis runs only deterministic descriptive comparisons; no Chapter 5 classification or semantic-linking experiment was executed.'), ('Q06', 'High', 'Operational outcomes', 'Operational subset', 'Provide study-specific build/UAT dates, activity records, validation artefacts and staff cost categories.', 'Metadata snapshots do not provide attributable staff effort, executed test results or expenditure.'), ('Q07', 'Medium', 'Repeated title', 'Meningococcal B Booster Vaccine in Young People', 'Confirm whether the repeated 384-row blocks represent duplicate ingestion or two projects sharing a title.', 'P005 and P104 are exactly identical across all 18 metadata columns.'), ('Q08', 'Medium', 'Unlinked study operations', 'Participant Management System', 'Identify the study/protocol and project purpose.', 'Clinical and follow-up content is present; not excluded as non-study merely because the title is generic.'), ('Q09', 'Medium', 'Document context', 'Oxford Studies.xlsx', 'Review phase/type inconsistencies, including VAMBOX, and preserve the source statements until resolved.', 'VAMBOX summary states phase I/IIa whereas the Phase/Type cell says Observational in row 138.'), ('Q10', 'Medium', 'Export differences', 'Experimental CSV crosswalk', 'Establish approved versions and source chronology before treating field differences as amendments.', 'BIO-005 and ViTaL clinical dictionaries differ in variable membership; preprocessing also differs systematically.'), ('Q11', 'Medium', 'Population scope', 'STORY and TEAM collections', 'Confirm whether site copies and cohorts belong to shared protocols and define study-level denominators.', 'Site-specific title groups substantially increase occurrence counts.'), ('Q12', 'Medium', 'Earlier chapter counts', 'Chapter 4 registration corpus', 'Reconcile this snapshot with the separately reported 418-project/341729-field corpus before comparing totals.', 'Current source contains 181606 rows and 243 distinct title strings; no assertion that it is the same extraction.')]
query_rows = [dict(zip(['query_id', 'priority', 'topic', 'affected_source', 'action', 'evidence'], x)) for x in queries]
write_csv(csv_dir / 'author_review_queries.csv', query_rows)
scope_flow = []
for st in ['include_study_related', 'exclude_nonstudy', 'separate_development_inactive', 'separate_repeat_block', 'pending_study_identity']:
    bs = [b for b in blocks if b['status'] == st]
    scope_flow.append({'screening_status': st, 'source_blocks': len(bs), 'field_rows': sum((b['n_rows'] for b in bs)), 'form_occurrences': sum((p['form_occurrences'] for p in project_stats if p['scope_status'] == st)), 'interpretation': 'Analyst screening for this report; all records retained in source inventory.'})
write_csv(csv_dir / 'scope_flow.csv', scope_flow)
pass

pair_report = []
for r in exp_cross:
    ir = [x for x in integrity_all if x['CSV_file'] == r['CSV_file']]
    pair_report.append({'Study': r['study_label'], 'CSV file': r['CSV_file'], 'Portfolio block': r['portfolio_block'] or 'Absent', 'Portfolio rows': r['portfolio_rows'], 'CSV rows': r['CSV_rows'], 'Shared variable names': r['common_variables'], 'Only in portfolio': r['only_portfolio'], 'Only in CSV': r['only_CSV'], 'Angle-deletion pattern cells': sum(('angle-bracket' in x['status'] for x in ir)), 'Interpretation': 'Compared separately; preprocessing differs and approved version chronology is not established.' if r['portfolio_block'] else 'Not present in portfolio snapshot; retain the supplied CSV as a separate supplement.'})
write_csv(csv_dir / 'experimental_overlap_summary.csv', pair_report)
member_path = csv_dir / 'field_occurrence_signatures.csv'
with member_path.open('w', encoding='utf-8-sig', newline='') as f:
    w = csv.writer(f)
    w.writerow(['source_row', 'block_id', 'project_title', 'provisional_family', 'scope_status', 'form_name', 'variable', 'field_type', 'input_type_flag', 'nonempty_label_flag', 'prompt_signature', 'response_signature', 'recorded_context_signature', 'export18_signature'])
    for r in field_records:
        w.writerow([r['row'], r['block'], r['title'], r['family'], r['scope'], r['form'], r['variable'], r['type'], int(r['input']), int(bool(r['label'])), r['sig_prompt'], r['sig_response'], r['sig_context'], r['sig_export']])
qa = []

def qa_check(test, observed, expected):
    passed = observed == expected
    qa.append({'test': test, 'observed': str(observed), 'expected': str(expected), 'outcome': 'PASS' if passed else 'FAIL'})
    assert passed, (test, observed, expected)
qa_check('Scope strata conserve all source rows', sum((r['field_rows'] for r in scope_flow)), len(mrows))
qa_check('Scope strata conserve source blocks', sum((r['source_blocks'] for r in scope_flow)), len(blocks))
qa_check('Form counts conserve source rows', sum((r['field_rows'] for r in form_records)), len(mrows))
qa_check('Primary field-type counts conserve primary rows', sum((r['field_rows'] for r in ftsummary)), len(primary_fields))
qa_check('Primary family counts conserve primary rows', sum((r['field_rows'] for r in family_inventory)), len(primary_fields))
qa_check('Input labels: nonempty plus missing', len(pinput) + sum((r['input'] and (not r['label']) for r in primary_fields)), sum((r['input'] for r in primary_fields)))
for metric in set((r['comparison_signature'] for r in recurrence)):
    qa_check('Recurrence categories conserve denominator: ' + metric, sum((r['field_occurrences'] for r in recurrence if r['comparison_signature'] == metric)), len(pinput))
for r in exp_cross:
    if r['portfolio_block']:
        qa_check('Portfolio variable reconciliation: ' + r['CSV_file'], r['common_variables'] + r['only_portfolio'], r['portfolio_rows'])
        qa_check('CSV variable reconciliation: ' + r['CSV_file'], r['common_variables'] + r['only_CSV'], r['CSV_rows'])
qa_check('One source block assigned per metadata row', len({r['row'] for r in field_records}), len(mrows))
qa_check('Primary phase states conserve included blocks', sum((r['source_blocks'] for r in phase_summary)), 233)
qa_check('Repeated title block has identical payload', same[0]['hash_ordered18'], same[1]['hash_ordered18'])
write_csv(csv_dir / 'quality_assurance_checks.csv', qa)
pass
findings = [('F01', '6.3.1', 'Source corpus', '181606 rows; 244 contiguous source blocks; 243 distinct titles; 3291 block-specific form occurrences.', 'scope_sensitivity.csv (S0)', 'Counts describe the supplied snapshot, not independently verified REDCap project IDs or an organisational census.'), ('F02', '6.3.1', 'Primary analytical scope', '233 study-related source blocks; 175956 rows; 3169 form occurrences; 41 provisional named families.', 'scope_flow.csv; project_inventory.csv; family_inventory.csv', 'Screening is documented and provisional. Named families are not a count of confirmed distinct studies.'), ('F03', '6.3.1', 'Fields are not unique questions', '128967 input-type rows, 39369 descriptive rows, 7478 calculated rows and 142 file rows in primary set.', 'field_type_summary.csv', 'Retain field occurrences and context; do not report total rows as independent clinical questions.'), ('F04', '6.3.1', 'Study-context linkage', '29 primary blocks link to six named families in Oxford Studies; 204 blocks have no supported link.', 'study_crosswalk.csv; linked_phase_coverage.csv', 'Phase/type reporting is limited to supplied matched descriptions; unresolved and conflicting values remain explicit.'), ('F05', '6.3.1 / 6.3.2', 'Experimental overlap', 'Six of seven experimental study labels occur in the portfolio; 11 of 13 CSVs have title-linked blocks. BD-Ebov-01 is absent.', 'experimental_overlap_summary.csv', 'Do not double-count the separate CSVs or assume they are the same approved version.'), ('F06', '6.3.2 / 6.4.5', 'Extraction integrity', '11072 paired logic-bearing cells show exact angle-deletion-pattern matches, including 2291 calculated expressions with newline-to-pipe substitution.', 'expression_integrity_summary.csv; expression_processing_discrepancies.csv', 'An extraction-quality finding, not an original database defect or a failure of the repository. Obtain raw metadata before behavioural/semantic conclusions.'), ('F07', '6.4.1', 'Provisional recurrence', '49951 of 128897 non-empty labelled input-type occurrences share a response-metadata signature across at least two provisional families.', 'recurrence_summary.csv', 'Literal recurrence in the supplied processed extract only; not an assessed re-use rate, semantic equivalence or evidence of copying.'), ('F08', '6.4.1', 'Context dependence of counts', '64220 occurrences recur across families by prompt; 49951 by prompt-plus-response; 14441 by the recorded-context signature.', 'recurrence_summary.csv', 'Illustrates dependence on the declared comparison rule; the context signature contains potentially damaged logic and is not a semantic assessment.'), ('F09', '6.4.1', 'Similar wording with differing definitions', '878 cross-family prompt groups have multiple response-metadata definitions.', 'same_prompt_different_definitions.csv', 'Review candidates; not evidence that the definitions are erroneous or unsuitable.'), ('F10', '6.4.1', 'Site-copy concentration', 'STORY accounts for 42 primary blocks and 41259 field rows.', 'family_inventory.csv', 'Avoid treating repeated site implementations as independent study-level replications.'), ('F11', '6.4.1 / case selection', 'Whole-form candidates', '115 repeated stored-form signature groups with at least three fields; 15 span multiple provisional families.', 'identical_stored_forms.csv', 'Case-screening candidates only. Equality in processed metadata does not establish faithful source equivalence.'), ('F12', '6.4.2–6.4.4', 'Outcomes not supplied', 'No attributable staff-time, unit-cost, executed-validation or correction-to-adoption histories supplied in these two workbooks.', 'experimental_study_readiness.csv; author_review_queries.csv', 'No operational savings, confirmed retained learning, semantic relations or data comparability outcomes are estimated in this report.')]
finding_rows = [dict(zip(['finding_id', 'chapter_location', 'finding', 'result', 'supporting_table', 'interpretation_limit'], x)) for x in findings]
write_csv(csv_dir / 'chapter_reporting_map.csv', finding_rows)
pass
print(f"Completed {len(qa)} reconciliation checks; CSV tables are in {csv_dir}")

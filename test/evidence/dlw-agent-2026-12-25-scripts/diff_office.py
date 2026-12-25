import collections, io, shutil, sys, zipfile
sys.path.insert(0, '.')
from lxml import etree
from scanner import Plan, make_safe_folder
source, work = sys.argv[1], sys.argv[2]
shutil.copytree(source, work)
words = ('bar, col, center, auto, solid, clust, minor, major, left, out, cross, next, gap, page, land, single, rect, '
         'line, true, false, accent, sng, ctr, nil, default, standard, low')
report = make_safe_folder(work, Plan(words))
for item in report.files:
    print(item.path, item.status)
for name in ('a.pptx', 'b.docx'):
    changed = collections.Counter()
    with zipfile.ZipFile(f'{source}/{name}') as a, zipfile.ZipFile(f'{work}/{name}') as b:
        for part in a.namelist():
            if not part.endswith(('.xml', '.rels')):
                continue
            before, after = etree.fromstring(a.read(part)), etree.fromstring(b.read(part))
            for x, y in zip(before.iter(), after.iter()):
                if not isinstance(x.tag, str):
                    continue
                tag = etree.QName(x).localname
                if (x.text or '').strip() and x.text != y.text:
                    changed[tag, 'text', x.text[:40]] += 1
                for key, value in x.attrib.items():
                    if y.get(key) != value:
                        changed[tag, etree.QName(key).localname, value[:40]] += 1
    print(name, len(changed))
    for key in sorted(changed):
        print('  ', *key, changed[key])

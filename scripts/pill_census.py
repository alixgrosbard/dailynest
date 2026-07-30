"""Count kid-pill vs Family-pill vs no-pill rows in DELIVERED digest HTML."""
import re, sys, json
def census(html):
    rows = re.split(r'<!--dn-row-->', html)[1:]
    out = {'rows':0,'family':0,'named':0,'nopill':0,'names':{}}
    for r in rows:
        out['rows'] += 1
        pills = re.findall(r'border-radius:100px;[^>]*>([^<]{1,40})</span>', r)
        pills = [p.strip() for p in pills if p.strip()]
        if not pills: out['nopill'] += 1
        elif any(p.lower()=='family' for p in pills): out['family'] += 1
        else:
            out['named'] += 1
            for p in pills: out['names'][p] = out['names'].get(p,0)+1
    return out
if __name__ == '__main__':
    d = json.load(open(sys.argv[1]))
    print(json.dumps(census(d['html']), indent=1))

"""UTC deterministic virtual schedules. No audiovisual data is fetched or stored."""
import bisect, hashlib, random, collections, re, unicodedata
from datetime import datetime, timezone
ANCHOR = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())

def norm(s):
    s = unicodedata.normalize('NFKC', s).casefold()
    s = re.sub(r'\b(?:full episodes?|hd|fhd|4k|official|cartoons? for kids|compilation|english|español|deutsch|português)\b', ' ', s)
    return ' '.join(re.findall(r'[^\W_]+', s, re.UNICODE))

def deduplicate(rows, source_order):
    rank = {v:i for i,v in enumerate(source_order)}
    accepted, title_lengths = [], collections.defaultdict(list)
    for x in sorted(rows, key=lambda x:(rank.get(x['source'], 99999), x['v'])):
        title = norm(x['title'])
        if title and any(abs(x['d'] - d) <= 3 for d in title_lengths[title]): continue
        if title: title_lengths[title].append(x['d'])
        accepted.append(x)
    return accepted

def build_cycle(key, index, start, videos, previous=None):
    rng = random.Random(int.from_bytes(hashlib.sha256(f'{key}:{index}'.encode()).digest(),'big'))
    groups = collections.defaultdict(list)
    for row in sorted(videos, key=lambda x:x['v']): groups[row['b']].append(row)
    for items in groups.values(): rng.shuffle(items)
    count = len(videos); remaining = count; order=[]; offset=0
    last_bucket = previous.get('b') if previous else None
    last_video = previous.get('v') if previous else None
    # Keep compilation spacing across the boundary, not merely inside the cycle.
    last_comp = previous.get('last_comp', -10**18) if previous else -10**18
    warnings=collections.Counter()
    while remaining:
        candidates=[]
        for b, items in groups.items():
            if not items: continue
            valid=[i for i,x in enumerate(items) if x['v'] != last_video and (not x['c'] or start+offset-last_comp>=7200)]
            if valid:
                comp=[i for i in valid if items[i]['c']]
                candidates.append((b,(comp or valid)[-1]))
        different=[p for p in candidates if p[0]!=last_bucket]
        if different: candidates=different
        if not candidates:
            # Constraints can be mathematically incompatible with complete coverage.
            candidates=[(b,len(items)-1) for b,items in groups.items() if items]
            different=[p for p in candidates if p[0]!=last_bucket]
            if different: candidates=different
        # Place eligible long compilations as soon as the cooldown permits, so
        # they do not all accumulate at the end; otherwise weighted round robin.
        b,i=max(candidates,key=lambda p:(groups[p[0]][p[1]]['c'] and start+offset-last_comp>=7200,len(groups[p[0]]),rng.random()))
        x=groups[b].pop(i); remaining-=1
        if b==last_bucket: warnings['adjacent_bucket']+=1
        if x['v']==last_video: warnings['adjacent_video']+=1
        if x['c']:
            if start+offset-last_comp<7200: warnings['compilation_spacing']+=1
            last_comp=start+offset
        order.append({k:x[k] for k in ('v','d','b','c')}); offset+=x['d']; last_bucket=b; last_video=x['v']
    assert len(order)==count and len({x['v'] for x in order})==count
    return {'index':index,'start_sec':start,'length_sec':offset,'items':order,'last_comp':last_comp,'warnings':dict(warnings)}

def end(c): return c['start_sec']+c['length_sec']

def schedule(key, videos, previous_cycles, now, horizon=48*3600):
    if not videos: return []
    # Once published a cycle is immutable. Carry the active and all still-promised cycles
    # forward; add new uploads at the first unscheduled boundary. Explicit starts avoid L jumps.
    cycles=[c for c in previous_cycles if end(c)>now and c['start_sec']<=now+horizon]
    cycles.sort(key=lambda c:c['start_sec'])
    L=sum(x['d'] for x in videos)
    if not cycles or cycles[0]['start_sec']>now:
        i=max(0,(now-ANCHOR)//L); start=ANCHOR+i*L
        cycles=[build_cycle(key,i,start,videos)]
    while len(cycles)<2 or end(cycles[-1])<now+horizon:
        prev=cycles[-1]; last={**prev['items'][-1],'last_comp':prev.get('last_comp',-10**18)}
        cycles.append(build_cycle(key,prev['index']+1,end(prev),videos,last))
    return cycles

def locate(cycles,t):
    for c in cycles:
        if c['start_sec']<=t<end(c):
            prefixes=[0]
            for x in c['items']: prefixes.append(prefixes[-1]+x['d'])
            i=bisect.bisect_right(prefixes,t-c['start_sec'])-1
            return c,i,t-c['start_sec']-prefixes[i]
    return None

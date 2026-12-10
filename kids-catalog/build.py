#!/usr/bin/env python3
"""Build daily, embeddable-only YouTube channel schedules using documented APIs.
No video downloads, scraping YouTube, or access to user accounts. Secrets via env.
"""
import argparse, collections, datetime as dt, hashlib, html.parser, json, os, re, sys, time, urllib.parse as U, urllib.request as R, urllib.error, xml.etree.ElementTree as ET
from pathlib import Path
from zoneinfo import ZoneInfo
from schedule import ANCHOR, deduplicate, schedule, end, norm
from live_sources import refresh as refresh_live
BASE=Path(__file__).resolve().parent
NOW=int(time.time()); DAY=86400
UA='BoolTVPlusKidsCatalog/1.5 (public catalog; contact: https://github.com/booltvch-rgb/booltv-plus)'
KEY=os.environ.get('YT_API_KEY','')
QMAX=min(2900,int(os.environ.get('KIDS_QUOTA_LIMIT','2900')))
Q=0
SEARCH_CALLS=0
SEARCH_MAX=3
API_STOP=None
SEARCH_STOP=None
REPORT={'generated_at':dt.datetime.fromtimestamp(NOW,dt.timezone.utc).isoformat(),'quota_budget':QMAX,'discovery':[],'sources':[],'warnings':[]}
class Budget(Exception): pass
class ScanDeferred(Exception): pass
class SearchDeferred(Exception): pass

def quota_day(now=NOW):
    return dt.datetime.fromtimestamp(now,ZoneInfo('America/Los_Angeles')).date().isoformat()

def api_reasons(error):
    """Read only machine-readable error codes; never log URL, key or API message."""
    try:
        body=json.loads(error.read(65536))
        e=body.get('error',{})
        raw=[x.get('reason','') for x in e.get('errors',[]) if isinstance(x,dict)]
        raw += [x.get('reason','') for x in e.get('details',[]) if isinstance(x,dict)]
        return sorted(set(x for x in raw if isinstance(x,str) and re.fullmatch(r'[A-Za-z0-9_]{1,80}',x))) or ['unknown']
    except Exception: return ['unknown']

def classify_api_error(method,status,reasons):
    codes={x.replace('_','').lower() for x in reasons}
    quota={'quotaexceeded','dailylimitexceeded','resourceexhausted','ratelimitexceeded','userratelimitexceeded','servinglimitexceeded','limitexceeded','dailylimitexceededunreg'}
    credential={'keyinvalid','apikeyinvalid','apikeyserviceblocked','apikeyipaddressblocked','apikeyhttpreferrerblocked','accessnotconfigured','servicedisabled','iprefererblocked','autherror','unauthorized','permissiondenied','insufficientpermissions'}
    resource={'playlistitemsnotaccessible','playlistforbidden','channelforbidden','videoforbidden','forbidden','playlistnotfound','channelnotfound','videonotfound'}
    if status==401 or codes & credential: return 'global'
    if codes & quota or status==429: return 'search' if method=='search' else 'global'
    if status==403 and not codes.issubset(resource): return 'global'
    return 'resource'

def reviewed(item):
    return any(item.get(k) for k in ('reviewed_channel_ids','reviewed_handles','reviewed_usernames','reviewed_playlist_ids'))

FIRST_KEYS=['he-tutitu','pingu','shaun-the-sheep','grizzy-lemmings','he-masha','he-cocomelon','booba','oddbods','om-nom-stories','mio-mao']
def initial_order(item):
    return (not reviewed(item), FIRST_KEYS.index(item['key']) if item['key'] in FIRST_KEYS else len(FIRST_KEYS), item['key'])


def read_json(p, default):
    try: return json.loads(p.read_text('utf-8'))
    except (OSError, ValueError): return default

def write_json(p, obj):
    p.parent.mkdir(parents=True,exist_ok=True); tmp=p.with_suffix(p.suffix+'.tmp'); tmp.write_text(json.dumps(obj,ensure_ascii=False,separators=(',',':')),'utf-8'); tmp.replace(p)

def get(url,params=None,as_json=True):
    if params: url+='?'+U.urlencode(params)
    for i in range(3):
        try:
            req=R.Request(url,headers={'User-Agent':UA,'Accept':'application/json' if as_json else 'text/html'})
            with R.urlopen(req,timeout=20) as r:
                data=r.read(5_000_001)
                if len(data)>5_000_000: raise ValueError('response too large')
                return json.loads(data) if as_json else data.decode('utf-8','replace')
        except urllib.error.HTTPError as e:
            if e.code not in (429,500,502,503,504) or i==2: raise RuntimeError(f'HTTP {e.code} from {U.urlsplit(url).hostname}') from None
        except (OSError,ValueError) as e:
            if i==2: raise RuntimeError(f'network/parse failure from {U.urlsplit(url).hostname}') from None
        time.sleep(2**i)

def mw(lang,**params): return get(f'https://{lang}.wikipedia.org/w/api.php',{'format':'json','formatversion':2,**params})
def pages(lang,**params):
    while True:
        j=mw(lang,**params); yield j.get('query',{})
        if not j.get('continue'): break
        params.update(j['continue'])

def cat(lang,title,depth=0,seen=None):
    seen=set() if seen is None else seen
    if (lang,title) in seen: return set()
    seen.add((lang,title)); results=set(); subs=[]
    for p in pages(lang,action='query',list='categorymembers',cmtitle=title,cmlimit=500,cmtype='page|subcat'):
        for m in p.get('categorymembers',[]):
            if m['ns']==0: results.add(m['title'])
            elif m['ns']==14: subs.append(m['title'])
    REPORT['discovery'].append({'category':title,'language':lang,'pages':len(results),'subcategories':len(subs),'depth':depth})
    if depth<2:
        for s in subs: results.update(cat(lang,s,depth+1,seen))
    return results

def chunks(seq,n=50):
    seq=list(seq)
    for i in range(0,len(seq),n): yield seq[i:i+n]

def wiki_pages(lang,titles):
    for batch in chunks(sorted(titles),35):
        result={}
        for p in pages(lang,action='query',titles='|'.join(batch),redirects=1,prop='pageprops|categories|extlinks',ppprop='wikibase_item',cllimit=500,ellimit=500):
            for r in p.get('pages',[]):
                x=result.setdefault(r.get('pageid',r['title']),{'title':r['title'],'qid':r.get('pageprops',{}).get('wikibase_item'),'categories':[],'links':[]})
                x['categories']+= [v['title'] for v in r.get('categories',[])]
                x['links']+= [v.get('url',v.get('*','')) for v in r.get('extlinks',[])]
        yield from result.values()

def wd(ids):
    out={}
    for batch in chunks(sorted(set(ids)),40):
        j=get('https://www.wikidata.org/w/api.php',{'action':'wbgetentities','ids':'|'.join(batch),'props':'claims|labels|sitelinks','languages':'en|he','format':'json'})
        out.update(j.get('entities',{}))
    return out

def claim(entity,p):
    out=[]
    for c in entity.get('claims',{}).get(p,[]):
        if c.get('rank')=='deprecated': continue
        value=c.get('mainsnak',{}).get('datavalue',{}).get('value')
        if isinstance(value,dict): value=value.get('id',value.get('time',''))
        if isinstance(value,str) and value: out.append(value)
    return out

def label(e,lang='en'): return e.get('labels',{}).get(lang,{}).get('value','')

CHILD=re.compile(r"children|preschool|pre-school|kindergarten|for kids|jeunesse|enfants|maternelle|kinder|vorschul|детск|дошколь|pro děti|dětsk",re.I)
ADULT=re.compile(r'adult animation|adult animated|adult television|adult comedy|hentai|erotic|для взрослых|für erwachsene|pour adultes',re.I)

def discover(config):
    seeds=[dict(x) for x in config['series']]+[dict(x) for x in config.get('additional_candidates',[])]
    allpages=collections.defaultdict(list)
    root='Category:Animated television series without speech'
    categories={'en':root}
    for p in pages('en',action='query',titles=root,prop='langlinks',lllimit=500):
        for r in p.get('pages',[]):
            for x in r.get('langlinks',[]):
                if x.get('lang') in ('fr','ru','cs','de'): categories[x['lang']]=x.get('title',x.get('*',''))
    for lang,title in categories.items():
        if not title: continue
        try:
            titles=cat(lang,title)
            if lang=='en': titles.update(x.get('wiki',x['name_en']) for x in seeds)
            for p in wiki_pages(lang,titles):
                if p['qid']: allpages[p['qid']].append(p)
        except Exception as e: REPORT['warnings'].append(f'Wikipedia {lang}: {type(e).__name__}: {e}')
    entities=wd(allpages)
    # Match the seed via QID or its exact English Wikipedia sitelink, including redirected pages.
    seed_by_q={}; unmatched=[]
    for seed in seeds:
        wiki=norm(seed.get('wiki',seed['name_en']))
        q=seed.get('qid') or next((q for q,e in entities.items() if norm(e.get('sitelinks',{}).get('enwiki',{}).get('title',''))==wiki or norm(label(e))==norm(seed['name_en'])),None)
        if q: seed_by_q[q]=seed
        else: unmatched.append(seed)
    genre_ids={q for e in entities.values() for q in claim(e,'P136')}; genres=wd(genre_ids) if genre_ids else {}
    result=[]; excluded={norm(x) for x in config['excluded_series']}
    for q, e in entities.items():
        ps=allpages[q]; seed=seed_by_q.get(q); name=label(e) or ps[0]['title']; review=config.get('reviewed_discovery',{}).get(q,{})
        if norm(name) in excluded or (seed and norm(seed['name_en']) in excluded):
            REPORT['discovery'].append({'qid':q,'title':name,'status':'excluded-dialogue'});continue
        category_text=' '.join(c for p in ps for c in p['categories'])+' '+' '.join(label(genres.get(x,{})) for x in claim(e,'P136'))
        if ADULT.search(category_text):
            REPORT['discovery'].append({'qid':q,'title':name,'status':'excluded-adult'});continue
        if (not seed or seed.get('review_pending')) and not review and not CHILD.search(category_text):
            REPORT['discovery'].append({'qid':q,'title':name,'status':'not-proven-child-audience'});continue
        # A category also contains episode pages; only a series/curated seed is eligible.
        if (not seed or seed.get('review_pending')) and not review and not re.search(r'television series|animated series|series|séries|fernsehserie|мультсериал|seriál',category_text,re.I):
            REPORT['discovery'].append({'qid':q,'title':name,'status':'not-proven-series'});continue
        item={**(seed or {'key':q.lower(),'name_en':name,'name_he':label(e,'he') or name,'age':'','aliases':[name],'channel_ids':[],'handles':[]}),**review,'qid':q}
        item.setdefault('language_group','silent')
        if not seed:
            item.update({k:v for k,v in config.get('selection_defaults',{}).items() if k in ('min_videos','min_total_seconds')})
        item['wikidata']={p:claim(e,p) for p in ('P2397','P856','P364','P495','P580','P582','P571','P576','P136')}
        item['wiki_links']=list(dict.fromkeys(v for p in ps for v in p['links'] if v))
        item['official_sites']=list(dict.fromkeys([item.get('official_site','')]+claim(e,'P856')))
        result.append(item)
    for item in unmatched:
        if item.get('review_pending'):
            REPORT['discovery'].append({'title':item['name_en'],'status':'unresolved-review-candidate'});continue
        item['wikidata']={};item['wiki_links']=[];item['official_sites']=[item.get('official_site','')];result.append(item)
    # Never silently lose a seed because Wikipedia had a temporary outage.
    return sorted(result,key=lambda x:x['key'])

def with_hebrew(discovered,config):
    # Hebrew editions are intentionally separate from Wikidata's language-free category.
    # Never inherit foreign-language official handles from a shared Wikidata ID.
    by_key={x['key']:x for x in discovered if x.get('language_group','silent')!='hebrew'}
    for row in config.get('hebrew_series',[]):
        by_key[row['key']]={**row,'language_group':'hebrew','wikidata':{},'wiki_links':[],'official_sites':[row.get('official_site','')]}
    for row in config.get('curated_channels',[]):
        by_key[row['key']]={**row,'wikidata':{},'wiki_links':[],'official_sites':[row.get('official_site','')]}
    return list(by_key.values())

class Links(html.parser.HTMLParser):
    def __init__(self): super().__init__();self.links=[]
    def handle_starttag(self,t,attrs):
        if t=='a': self.links += [v for k,v in attrs if k=='href' and v]

def yt_ref(url):
    try:
        u=U.urlsplit(url if '://' in url else 'https://'+url.lstrip('/')); h=u.hostname or ''; p=U.unquote(u.path).strip('/').split('/')
        if h.lower() not in ('youtube.com','www.youtube.com','m.youtube.com'): return None
        if len(p)>1 and p[0]=='channel' and re.fullmatch(r'UC[A-Za-z0-9_-]{22}',p[1]): return ('id',p[1])
        if p[0].startswith('@') and len(p[0])>1: return ('forHandle',p[0])
        if len(p)>1 and p[0]=='user': return ('forUsername',p[1])
    except (ValueError,IndexError): pass
    return None

def official_refs(item):
    refs=set()
    for site in item.get('official_sites',[item.get('official_site','')]):
        if not site or not site.startswith('https://'): continue
        # Only publisher sites supplied by Wikidata/curator; never follow arbitrary YouTube pages.
        u=U.urlsplit(site)
        if not u.hostname or u.hostname in ('localhost','127.0.0.1') or u.hostname.endswith(('.local','.internal')) or yt_ref(site): continue
        try:
            parser=Links();parser.feed(get(site,as_json=False)); refs.update(x for link in parser.links if (x:=yt_ref(U.urljoin(site,link))))
        except Exception: continue
    return refs

def yt(method,**params):
    global Q,SEARCH_CALLS,API_STOP,SEARCH_STOP
    if API_STOP: raise Budget(API_STOP)
    is_search=method=='search'
    if is_search and (SEARCH_STOP or SEARCH_CALLS>=SEARCH_MAX):
        raise SearchDeferred(SEARCH_STOP or 'search budget reached')
    # Conservative internal budget (also compatible with older quota accounting).
    # Google now has separate search and metadata buckets; count search calls separately.
    cost=100 if is_search else 1
    if Q+cost>QMAX: raise Budget('daily local quota ceiling reached')
    Q+=cost
    if is_search: SEARCH_CALLS+=1
    url='https://www.googleapis.com/youtube/v3/'+method
    rq=R.Request(url+'?'+U.urlencode({'key':KEY,**params}),headers={'User-Agent':UA})
    try:
        with R.urlopen(rq,timeout=30) as r: return json.load(r)
    except urllib.error.HTTPError as e:
        reasons=api_reasons(e)
        scope=classify_api_error(method,e.code,reasons)
        msg=f'YouTube {method}: HTTP {e.code} ({",".join(reasons)})'
        REPORT.setdefault('api_errors',[]).append({'method':method,'http':e.code,'reasons':reasons,'scope':scope})
        print(msg,flush=True)
        if scope=='global':
            API_STOP=msg
            raise Budget(msg) from None
        if scope=='search':
            SEARCH_STOP=msg
            raise SearchDeferred(msg) from None
        raise RuntimeError(msg) from None
    except OSError: raise RuntimeError(f'YouTube {method}: network failure') from None

def ypages(method,**params):
    while True:
        j=yt(method,maxResults=50,**params); yield j.get('items',[])
        if not j.get('nextPageToken'): break
        params['pageToken']=j['nextPageToken']

DURATION=re.compile(r'^P(?:(\d+)D)?T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$')
BAD=re.compile(r'#shorts\b|\b(?:trailer|teaser|promo|behind the scenes|making of|sneak peek|commercial|advertisement|unboxing|interview|tutorial|reaction|gameplay|voiceover|narrated|subscribe|live stream|livestream)\b',re.I)
def duration(s):
    m=DURATION.fullmatch(s or '')
    return sum(int(a or 0)*b for a,b in zip(m.groups(),(86400,3600,60,1))) if m else 0

def eligible(v,item,source,playlist_map,blocked):
    vid=v['id'];s=v.get('snippet',{});st=v.get('status',{});c=v.get('contentDetails',{});title=s.get('title','');d=duration(c.get('duration'));reg=c.get('regionRestriction',{})
    if vid in blocked: return None,'blocked-manual'
    if st.get('privacyStatus')!='public' or st.get('embeddable') is not True: return None,'not-public-embeddable'
    if c.get('contentRating',{}).get('ytRating')=='ytAgeRestricted': return None,'age-restricted'
    if 'IL' in reg.get('blocked',[]) or ('allowed' in reg and 'IL' not in reg['allowed']): return None,'region-IL'
    if s.get('liveBroadcastContent','none')!='none' or v.get('liveStreamingDetails'): return None,'live-or-archive'
    if d<max(61,item.get('min_duration',61)) or d>604800 or BAD.search(title): return None,'short-promo-or-other'
    if item.get('language_group')=='hebrew':
        lang=(s.get('defaultAudioLanguage') or '').lower().replace('_','-').split('-')[0]
        if lang and lang not in ('he','iw','und','zxx'): return None,'non-hebrew-audio-metadata'
        if re.search(r'טריילר|פרומו|הצצה|טעימה|בקרוב|מאחורי הקלעים|סרטון פרסומת|מתוך פרק',title): return None,'hebrew-promo-or-clip'
    if not title or any(x.casefold() in title.casefold() for x in item.get('exclude_title_terms',[])): return None,'title-excluded'
    playlists=playlist_map.get(vid,[]); denied=set(item.get('exclude_playlist_ids',[])); allowed=set(item.get('playlist_ids',[]))
    if denied.intersection(playlists): return None,'excluded-playlist'
    if item.get('require_reviewed_playlist') and not allowed.intersection(playlists): return None,'requires-curated-series-playlist'
    terms=item.get('required_title_terms',[])
    # Mixed publisher sources must match either an explicit reviewed playlist ID,
    # the series name in the title, or a narrowly named publisher-owned playlist.
    def contains_term(text, names):
        text=norm(text)
        return any(norm(x) and (' '+norm(x)+' ') in (' '+text+' ') for x in names)
    title_match=contains_term(title,terms)
    pl_names=source.get('playlist_titles',{})
    named_playlists={pid for pid in playlists if contains_term(pl_names.get(pid,''),item.get('playlist_title_terms',[]))}
    if source.get('mixed') and not (allowed.intersection(playlists) or title_match or named_playlists): return None,'mixed-channel-not-curated'
    if terms and not (title_match or named_playlists or allowed.intersection(playlists)): return None,'title-not-series'
    if allowed and not allowed.intersection(playlists): return None,'outside-approved-playlists'
    if item.get('prefer_full_episodes') and d<420 and not re.search(r'פרק\s*(?:מלא|\d+)|פרקים מלאים|full\s+episodes?|עונה\s*\d+',title,re.I): return None,'short-clip-not-full-episode'
    bucket=next((p for p in sorted(playlists) if p in allowed or p in named_playlists),next(iter(sorted(playlists)),'uploads'))
    pub=s.get('publishedAt','')[:4]
    thumbs=s.get('thumbnails',{});image=next((thumbs[x]['url'] for x in ('medium','high','default') if thumbs.get(x,{}).get('url')),'')
    return {'v':vid,'d':d,'b':f'{source["id"]}|{bucket}|{pub}','c':d>item.get('compilation_threshold_sec',1200) or bool(re.search(r'\bcompilation\b|אוסף|מקבץ',title,re.I)),'title':title,'image':image,'source':source['id'],'made_for_kids':st.get('madeForKids',False)},''

def resolve(item,state,reviewed_only=False,allow_search=False):
    sources=[]
    official=official_refs(item) if not reviewed_only and (item.get('language_group')!='hebrew' or not reviewed(item)) else set()
    manual_ids=set(item.get('reviewed_channel_ids',[]));manual_handles=set(item.get('reviewed_handles',[]));manual_users=set(item.get('reviewed_usernames',[]))
    wdids=set(item.get('wikidata',{}).get('P2397',[]))
    # Explicitly reviewed references first; do not spend the first-run budget on speculative matches.
    ref_order=[('id',x) for x in sorted(manual_ids)]+[('forHandle',h) for h in sorted(manual_handles)]+[('forUsername',u) for u in sorted(manual_users)]
    if not reviewed_only:
        ref_order += [('id',x) for x in item.get('channel_ids',[])+sorted(wdids)]
        ref_order += [('forHandle',h) for h in item.get('handles',[])]
        ref_order += [('forUsername',u) for u in item.get('usernames',[])]
    # A publisher-linked playlist can prove its own owner without treating the
    # rest of that publisher's uploads as the requested series.
    for pid in item.get('reviewed_playlist_ids',[]):
        if pid not in item.get('playlist_ids',[]): continue
        pc=state.setdefault('playlist_owners',{})
        hit=pc.get(pid,{})
        if NOW-hit.get('at',0)>=7*DAY:
            pl=next(iter(yt('playlists',part='snippet',id=pid).get('items',[])),{})
            hit={'at':NOW,'owner':pl.get('snippet',{}).get('channelId','')};pc[pid]=hit
        owner=hit.get('owner','')
        if owner and re.fullmatch(r'UC[A-Za-z0-9_-]{22}',owner):
            manual_ids.add(owner);ref_order.append(('id',owner))
    ref_order += sorted(official)
    if not reviewed_only: ref_order += [x for v in item.get('wiki_links',[]) if (x:=yt_ref(v))]
    seen=set()
    cache=state.setdefault('refs',{})
    for kind,value in dict.fromkeys(ref_order):
        if kind=='id' and not re.fullmatch(r'UC[A-Za-z0-9_-]{22}',value): continue
        key=kind+':'+value
        if key in cache and NOW-cache[key].get('at',0)<7*DAY: chan=cache[key].get('channel')
        else:
            j=yt('channels',part='snippet,contentDetails,statistics',**{kind:value});chan=next(iter(j.get('items',[])),None);cache[key]={'at':NOW,'channel':chan}
        if not chan: continue
        cid=chan['id'];snippet=chan.get('snippet',{});title=snippet.get('title',''); desc=snippet.get('description','');
        approved=(cid in manual_ids or (kind=='forHandle' and value in manual_handles) or (kind=='forUsername' and value in manual_users) or (kind,value) in official or ('id',cid) in official)
        if item.get('language_group')=='hebrew' and cid not in manual_ids and value not in manual_handles and value not in manual_users:
            # Only configured Hebrew references, never another language's publisher channel.
            approved=approved and (value in item.get('handles',[]) or cid in item.get('channel_ids',[]))
        aliases=item.get('aliases',[item['name_en']]); named=any(norm(a) in norm(title) for a in aliases if norm(a))
        curated=bool(item.get('playlist_ids') or item.get('playlist_title_terms'))
        if not approved or (not named and not curated and cid not in manual_ids and value not in manual_handles and value not in manual_users):
            REPORT['sources'].append({'key':item['key'],'channel_id':cid,'title':title,'status':'candidate-needs-official-verification-or-series-playlist'});continue
        if cid in seen: continue
        seen.add(cid);sources.append({'id':cid,'channel':chan,'mixed':bool(item.get('mixed_publisher')) or (not named and cid not in manual_ids and value not in manual_handles and value not in manual_users),'evidence':item.get('evidence') or next(iter(item.get('official_sites',[])),''),'logo':snippet.get('thumbnails',{}).get('high',{}).get('url',snippet.get('thumbnails',{}).get('default',{}).get('url',''))})
    if not sources:
        # An expensive search is only for review, never auto-trust the search ranking.
        searched=state.setdefault('searched',{})
        if allow_search and item['key'] not in searched and Q+100<=QMAX-200:
            try:
                j=yt('search',part='snippet',type='channel',q=item['name_en']+' official',maxResults=5)
                searched[item['key']]={'at':NOW,'candidates':[{'id':x.get('id',{}).get('channelId'),'title':x.get('snippet',{}).get('title')} for x in j.get('items',[])]}
            except SearchDeferred: pass
        REPORT['sources'].append({'key':item['key'],'status':'no-verified-channel','search_candidates':searched.get(item['key'],{}).get('candidates',[])})
    return sources

def scan_channel(source, old, pending):
    """One raw channel snapshot shared by all its virtual series. Persist cursors
    on budget exhaustion; resume tomorrow instead of repeating massive uploads."""
    cid=source['id']; start_quota=Q; slice_limit=100
    if not pending:
        ch=next(iter(yt('channels',part='snippet,contentDetails,statistics',id=cid).get('items',[])),None)
        if not ch: return None
        full=not old or NOW-old.get('full_at',0)>=7*DAY
        pending.update({'full':full,'at':NOW,'stage':'uploads','token':'','ids':[],'overlap':0,
                        'expected':int(ch.get('statistics',{}).get('videoCount',0)),
                        'up':ch['contentDetails']['relatedPlaylists']['uploads'],
                        'playlist_map':{} if full else dict(old.get('playlist_map',{})),
                        'playlist_titles':{} if full else dict(old.get('playlist_titles',{})),
                        'details':{} if full else dict(old.get('details',{})),
                        'playlists':[],'playlist_index':0,'detail_index':0})
    def request(method,**kw):
        if Q-start_quota>=slice_limit: raise ScanDeferred('channel slice reached; cursor saved')
        pending['at']=NOW
        return yt(method,**kw)
    def paged(method,token,**kw):
        return request(method,maxResults=50,**kw,**({'pageToken':token} if token else {}))
    full=pending['full']; old_ids=set(old.get('ids',[]))
    while pending['stage']=='uploads':
        j=paged('playlistItems',pending['token'],part='contentDetails',playlistId=pending['up'])
        ids=[x.get('contentDetails',{}).get('videoId') for x in j.get('items',[]) if x.get('contentDetails',{}).get('videoId')]
        pending['ids'].extend(ids); pending['token']=j.get('nextPageToken','')
        if not full: pending['overlap']=pending['overlap']+1 if ids and all(i in old_ids for i in ids) else 0
        if not pending['token'] or (not full and pending['overlap']>=2):
            pending['ids']=list(dict.fromkeys(pending['ids']+(old.get('ids',[]) if not full else [])))
            pending['stage']='playlist-list' if full else 'details';pending['token']=''
    while pending['stage']=='playlist-list':
        j=paged('playlists',pending['token'],part='snippet',channelId=cid)
        for pl in j.get('items',[]):
            pid=pl['id'];pending['playlists'].append(pid);pending['playlist_titles'][pid]=pl.get('snippet',{}).get('title','')
        pending['token']=j.get('nextPageToken','')
        if not pending['token']: pending['stage']='playlist-items'
    if pending['stage']=='playlist-items':
        all_ids=set(pending['ids']);pl=pending['playlists']
        while pending['playlist_index']<len(pl):
            pid=pl[pending['playlist_index']];j=paged('playlistItems',pending['token'],part='contentDetails',playlistId=pid)
            for x in j.get('items',[]):
                v=x.get('contentDetails',{}).get('videoId')
                if v in all_ids: pending['playlist_map'].setdefault(v,[]).append(pid)
            pending['token']=j.get('nextPageToken','')
            if not pending['token']: pending['playlist_index']+=1
        pending['stage']='details'
    if pending['stage']=='details':
        # Recompute wanted from persisted results, including deleted IDs which were checked.
        done=set(pending.get('checked',[])); details=pending['details']
        wanted=[i for i in pending['ids'] if i not in details and i not in done]
        for batch in chunks(wanted):
            j=request('videos',part='contentDetails,status,snippet,liveStreamingDetails',id=','.join(batch))
            for v in j.get('items',[]):
                v['snippet']={k:v['snippet'].get(k) for k in ('title','publishedAt','thumbnails','liveBroadcastContent','defaultAudioLanguage','defaultLanguage') if k in v.get('snippet',{})}
                details[v['id']]=v
            pending.setdefault('checked',[]).extend(batch)
        pending['stage']='done'
    return {'ids':pending['ids'],'details':pending['details'],'playlist_map':pending['playlist_map'],'playlist_titles':pending['playlist_titles'],
            'full_at':NOW if full else old['full_at'],'last_scan':NOW,'logo':source['logo'],'expected':pending['expected'],'full':full}

def bootstrap_scan(source,pages=3):
    """Small verified initial window; never presented as a completed uploads scan.
    The independent resumable full scan still enumerates every upload and playlist.
    """
    cid=source['id']
    uploads=source.get('channel',{}).get('contentDetails',{}).get('relatedPlaylists',{}).get('uploads')
    if not uploads: return None
    ids=[]; token=''
    for _ in range(pages):
        j=yt('playlistItems',part='contentDetails',playlistId=uploads,maxResults=50,**({'pageToken':token} if token else {}))
        ids += [i.get('contentDetails',{}).get('videoId') for i in j.get('items',[]) if i.get('contentDetails',{}).get('videoId')]
        token=j.get('nextPageToken','')
        if not token: break
    ids=list(dict.fromkeys(ids)); details={}
    for batch in chunks(ids):
        j=yt('videos',part='contentDetails,status,snippet,liveStreamingDetails',id=','.join(batch))
        for v in j.get('items',[]):
            # The metadata must confirm the exact reviewed uploader.
            if v.get('snippet',{}).get('channelId')==cid: details[v['id']]=v
    return {'ids':ids,'details':details,'playlist_map':{},'playlist_titles':{},'logo':source.get('logo',''),'last_scan':NOW,
            'expected':int(source.get('channel',{}).get('statistics',{}).get('videoCount',0)),'full':False,'bootstrap':True}

def save_series(saved,item,accepted,source_ids,logo,coverage):
    key=item['key']; prior=saved.get(key,{})
    cycles=schedule(key,accepted,prior.get('cycles',[]),NOW)
    saved[key]={'item':{k:item.get(k,'') for k in ('key','qid','name_he','name_en','age','country','language_group')},
                'source_channels':source_ids,'logo':logo,'cycles':cycles,'videos':{x['v']:x for x in accepted},
                'last_scan':NOW,'coverage':coverage}

def filter_scan(item,source,scan,blocked):
    reasons=collections.Counter();videos=[];source={**source,'playlist_titles':scan.get('playlist_titles',{})}
    for i in scan['ids']:
        if i not in scan['details']: reasons['deleted-private-unavailable']+=1;continue
        v,why=eligible(scan['details'][i],item,source,scan['playlist_map'],blocked)
        if v: videos.append(v)
        else: reasons[why]+=1
    REPORT['sources'].append({'key':item['key'],'channel_id':source['id'],'status':'scanned','full':scan.get('full',False),'uploads_count':len(scan['ids']),'public_video_count':scan.get('expected'), 'counts_match':len(scan['ids'])==scan.get('expected'), 'eligible':len(videos),'excluded':dict(reasons)})
    return videos

def enough_content(item,videos):
    return len(videos)>=item.get('min_videos',1) and sum(v['d'] for v in videos)>=item.get('min_total_seconds',1)

def iso(t): return dt.datetime.fromtimestamp(t,dt.timezone.utc).isoformat().replace('+00:00','Z')
def xml_time(t): return dt.datetime.fromtimestamp(t,dt.timezone.utc).strftime('%Y%m%d%H%M%S +0000')
def publish(out,channels,metadata):
    out.mkdir(parents=True,exist_ok=True)
    doc={'version':2,'generated_at':iso(NOW),'anchor':iso(ANCHOR),'channels':channels}
    write_json(out/'kids-channels.json',doc);write_json(out/'kids-videos.json',metadata)
    # Single atomic snapshot for clients; separate outputs remain for XMLTV or integrations.
    write_json(out/'kids-catalog.json',{**doc,'videos':metadata})
    tv=ET.Element('tv',{'generator-info-name':'BOOLTV PLUS local virtual schedule (not a YouTube live channel)'})
    for ch in channels:
        c=ET.SubElement(tv,'channel',{'id':'kids:'+ch['key']});ET.SubElement(c,'display-name',{'lang':'he'}).text=ch['name_he'];ET.SubElement(c,'display-name',{'lang':'en'}).text=ch['name_en']
        if ch.get('logo'): ET.SubElement(c,'icon',{'src':ch['logo']})
        for cycle in ch.get('cycles',[]):
            t=cycle['start_sec']
            for x in cycle['items']:
                stop=t+x['d']; m=metadata.get(x['v'])
                if m and stop>NOW and t<NOW+DAY:
                    p=ET.SubElement(tv,'programme',{'channel':'kids:'+ch['key'],'start':xml_time(t),'stop':xml_time(stop)});ET.SubElement(p,'title').text=m['title'];ET.SubElement(p,'desc').text=('Fallback schedule only • ' if ch.get('live_sources') else '')+'YouTube • '+ch['name_en']
                t=stop
    ET.ElementTree(tv).write(out/'kids-epg.xml',encoding='utf-8',xml_declaration=True)

def approved_registry(config):
    # Only explicitly reviewed channels may enter the automatic scan.
    # Keep the registry version-controlled; discovery reports never extend it.
    excluded={norm(x) for x in config.get('excluded_series',[])}
    seeds=[x for x in config['series']+config.get('additional_candidates',[])
           if not x.get('review_pending') and norm(x['name_en']) not in excluded]
    return [x for x in with_hebrew(seeds,config) if reviewed(x) and not x.get('review_pending')]

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--sources',type=Path,default=BASE/'sources.json');ap.add_argument('--state',type=Path,default=BASE/'.state/state.json');ap.add_argument('--out',type=Path,default=BASE/'out');ap.add_argument('--discover-only',action='store_true');a=ap.parse_args()
    global Q,SEARCH_CALLS,API_STOP,SEARCH_STOP
    config=read_json(a.sources,{}); state=read_json(a.state,{})
    if not KEY and not a.discover_only: sys.exit('Missing YT_API_KEY GitHub Secret. No catalog was generated.')
    day=quota_day(); ledger=state.get('quota_ledger',{})
    if ledger.get('day')==day:
        Q=max(0,int(ledger.get('estimated_units',0)))
        SEARCH_CALLS=max(0,int(ledger.get('search_calls',0)))
    start_q=Q; start_search=SEARCH_CALLS
    def checkpoint():
        state['quota_ledger']={'day':day,'estimated_units':Q,'search_calls':SEARCH_CALLS}
        write_json(a.state,state)
    # Discovery is explicit, read-only and separate from publication.
    discovered=approved_registry(config)
    REPORT['approved_series']=len(discovered)
    if a.discover_only:
        try:
            candidates=discover(config)
            approved={x['key'] for x in discovered}
            REPORT['review_candidates']=[{k:x.get(k) for k in ('key','name_en','qid','handles','channel_ids','official_sites')} for x in candidates if x['key'] not in approved]
        except Exception as e:
            REPORT['warnings'].append('discovery failed: '+type(e).__name__)
        write_json(a.out/'kids-report.json',REPORT)
        print('Discovery report only; reviewed registry and published catalog unchanged.')
        return
    scans=state.setdefault('channel_scans',{}); pending_scans=state.setdefault('pending_scans',{})
    boot_scans=state.setdefault('bootstrap_scans',{}); attempts=state.setdefault('series_attempts',{})
    saved=state.setdefault('series',{}); blocked=set(config.get('blocked_video_ids',[])); channels=[]; metadata={}
    # Stage 1: give each reviewed channel a small real, API-validated initial schedule.
    # Do not wait for a huge library's complete scan before any channel can be viewed.
    boot_limit=min(QMAX, Q+450)
    for item in sorted(discovered,key=initial_order):
        key=item['key']
        if API_STOP or Q>=boot_limit: break
        if not reviewed(item) or key in saved or item.get('require_reviewed_playlist') or item.get('playlist_ids'): continue
        try:
            sources=resolve(item,state,reviewed_only=True)
            accepted=[]; source_ids=[]; logo=''
            for source in sources:
                if Q>=boot_limit: break
                cid=source['id']; scan=scans.get(cid) or boot_scans.get(cid)
                if scan is None or (scan.get('bootstrap') and NOW-scan.get('last_scan',0)>=DAY):
                    scan=bootstrap_scan(source)
                    if scan: boot_scans[cid]=scan
                if not scan: continue
                source_ids.append(cid); accepted+=filter_scan(item,source,scan,blocked); logo=logo or scan.get('logo','')
            accepted=deduplicate(list({x['v']:x for x in accepted}.values()),source_ids)
            if enough_content(item,accepted):
                save_series(saved,item,accepted,source_ids,logo,'initial-window')
                REPORT['sources'].append({'key':key,'status':'initial-schedule-ready','eligible':len(accepted)})
        except Budget as e:
            REPORT['warnings'].append('initial scan paused: '+str(e));break
        except Exception as e:
            REPORT['warnings'].append(f'initial {key}: {type(e).__name__}: {e}')
        finally: checkpoint()
    # Stage 2: enumerate ALL uploads, playlists and metadata. Fair round-robin of series
    # and persisted cursors, with bounded slices per large channel.
    attempted=set()
    for item in sorted(discovered,key=lambda x:(not reviewed(x),attempts.get(x['key'],0),initial_order(x))):
        if API_STOP or Q>=QMAX: break
        key=item['key']; prior=saved.get(key,{})
        attempts[key]=NOW
        try:
            sources=resolve(item,state,reviewed_only=True,allow_search=False)
            if not sources:
                # A failed or empty resolution is not proof that a formerly valid channel vanished.
                continue
            accepted=[]; source_ids=[]; logo=''; complete=True
            for source in sources:
                cid=source['id'];old=scans.get(cid,{})
                scan=old if old and NOW-old.get('last_scan',0)<12*3600 else None
                if scan is None and cid not in attempted:
                    attempted.add(cid);pending=pending_scans.setdefault(cid,{})
                    try:
                        scan=scan_channel(source,old,pending)
                        if scan is not None:
                            scans[cid]=scan; boot_scans.pop(cid,None)
                            pending_scans.pop(cid,None)
                    except ScanDeferred:
                        REPORT['sources'].append({'key':key,'channel_id':cid,'status':'partial-scan-resume-next-run'})
                        scan=old or None
                if scan is None: scan=old or None
                if cid in pending_scans or scan is None: complete=False
                if scan is None: continue
                source_ids.append(cid);accepted+=filter_scan(item,source,scan,blocked);logo=logo or scan.get('logo','')
                checkpoint()
            if not complete and prior:
                # Retain the previously validated window/full catalog while remaining sources are scanned.
                accepted += [v for v in prior.get('videos',{}).values() if v['v'] not in blocked]
                source_ids=list(dict.fromkeys(source_ids+prior.get('source_channels',[])))
                logo=logo or prior.get('logo','')
            accepted=deduplicate(list({x['v']:x for x in accepted if x['v'] not in blocked}.values()),source_ids)
            if enough_content(item,accepted):
                coverage='full-uploads' if complete else prior.get('coverage','initial-window')
                # Do not extend the age of stale data just because a scan was deferred.
                if complete or not prior or set(v['v'] for v in accepted)!=set(prior.get('videos',{})):
                    save_series(saved,item,accepted,source_ids,logo,coverage)
            elif complete:
                saved.pop(key,None)
                REPORT['sources'].append({'key':key,'status':'insufficient-eligible-content','eligible':len(accepted),'duration_sec':sum(v['d'] for v in accepted)})
        except Budget as e:
            REPORT['warnings'].append(f'full scan paused at {key}: {e}');break
        except Exception as e:
            REPORT['warnings'].append(f'{key}: {type(e).__name__}: {e}')
        finally: checkpoint()
    # Live source lookups are optional and come AFTER the official uploads. Search has a
    # deliberately tiny budget; the source-level verifier still applies all existing restrictions.
    live=refresh_live(config,state,yt,NOW,REPORT,lambda: 0 if API_STOP else QMAX-Q,max_cost=150,allow_search=False)
    checkpoint()
    # Only publish recently refreshed entries. Preserve clocks through temporary API failures.
    discovered_keys={x['key'] for x in discovered}
    by_discovery={x['key']:x for x in discovered}
    for key,s in sorted(saved.items()):
        if key not in discovered_keys or NOW-s.get('last_scan',0)>7*DAY: continue
        vids={v:x for v,x in s['videos'].items() if v not in blocked}
        if not vids: continue
        cycles=schedule(key,list(vids.values()),s['cycles'],NOW);s['cycles']=cycles
        c={**s['item'],'language_group':by_discovery[key].get('language_group','silent'),'logo':s['logo'],'source_channels':s['source_channels'],'cycle':cycles[0],'next_cycle':cycles[1],'cycles':cycles}
        c['live_sources']=live.get(key,[]);c['coverage']=s.get('coverage','unknown')
        channels.append(c);metadata.update({v:{k:x[k] for k in ('title','image','source','made_for_kids')} for v,x in vids.items()})
        for cy in cycles:
            if cy.get('warnings'): REPORT['warnings'].append({'key':key,'cycle':cy['index'],'constraints':cy['warnings']})
    # Live-first channels remain selectable even before their virtual uploads scan completes.
    existing={c['key'] for c in channels}
    for key, sources in live.items():
        if not sources or key in existing or key not in by_discovery: continue
        row=by_discovery[key]; info=saved.get(key,{})
        channels.append({**{k:row.get(k,'') for k in ('key','qid','name_he','name_en','age','country','language_group')},'logo':info.get('logo') or state.get('live_series_logos',{}).get(key,''),'source_channels':info.get('source_channels',[]),'cycles':[],'live_sources':sources})
    # Trim stale raw data; don't publish partial or empty replacement on total failure.
    state.pop('scans',None)
    state['channel_scans']={k:v for k,v in scans.items() if NOW-v.get('full_at',0)<30*DAY}
    state['pending_scans']={k:v for k,v in pending_scans.items() if v and NOW-v.get('at',NOW)<30*DAY}
    state['bootstrap_scans']={k:v for k,v in boot_scans.items() if NOW-v.get('last_scan',0)<7*DAY}
    state['series']={k:v for k,v in saved.items() if NOW-v.get('last_scan',0)<30*DAY}
    state['refs']={k:v for k,v in state.get('refs',{}).items() if NOW-v.get('at',0)<30*DAY}
    state['searched']={k:({'at':v['at'],'candidates':[]} if NOW-v.get('at',0)>=30*DAY else v) for k,v in state.get('searched',{}).items()}
    REPORT.update({'quota_used':Q,'published_channels':len(channels),'published_videos':len(metadata),'seed_count':len(config['series']),'additional_silent_candidates':len(config.get('additional_candidates',[])),'hebrew_seeds':len(config.get('hebrew_series',[])),'live_first_channels':sum(bool(c.get('live_sources')) for c in channels),'published_by_language':dict(collections.Counter(c.get('language_group') or 'silent' for c in channels))})
    REPORT.update({'quota_day_pt':day,'estimated_units_this_run':Q-start_q,'search_calls_this_run':SEARCH_CALLS-start_search,
                   'api_stop_reason':API_STOP,'search_stop_reason':SEARCH_STOP,
                   'coverage':dict(collections.Counter(c.get('coverage','live-only') for c in channels)),
                   'pending_full_scans':len(state['pending_scans'])})
    checkpoint();write_json(a.out/'kids-report.json',REPORT)
    print('Diagnostics:',json.dumps({k:REPORT[k] for k in ('published_channels','published_videos','coverage','estimated_units_this_run','api_stop_reason','search_stop_reason','pending_full_scans')},ensure_ascii=False),flush=True)
    if API_STOP or not channels or not metadata:
        sys.exit('No verified virtual schedule; report saved; previous publication unchanged.')
    publish(a.out,channels,metadata)
    print(f'Published {len(channels)} channels / {len(metadata)} eligible video references / {Q} quota units')
if __name__=='__main__': main()

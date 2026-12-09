"""Refresh designated live channels with the official YouTube Data API.
Native candidates are reviewed public HLS URLs, never extracted from YouTube or
obtained via region spoofing, DRM bypass, user tokens or fabricated ad parameters.
"""
import re
from urllib.parse import urlsplit

ID=re.compile(r'^[A-Za-z0-9_-]{11}$')
CID=re.compile(r'^UC[A-Za-z0-9_-]{22}$')

def eligible_live(v, owners, terms, excludes=()):
    s=v.get('snippet',{}); st=v.get('status',{}); c=v.get('contentDetails',{}); live=v.get('liveStreamingDetails',{})
    title=s.get('title',''); folded=title.casefold(); reg=c.get('regionRestriction',{})
    return (bool(ID.fullmatch(v.get('id',''))) and s.get('channelId') in owners
        and st.get('privacyStatus')=='public' and st.get('embeddable') is True
        and s.get('liveBroadcastContent')=='live' and bool(live.get('actualStartTime')) and not live.get('actualEndTime')
        and c.get('contentRating',{}).get('ytRating')!='ytAgeRestricted'
        and 'IL' not in reg.get('blocked',[]) and ('allowed' not in reg or 'IL' in reg['allowed'])
        and (not terms or any(t.casefold() in folded for t in terms))
        and not any(t.casefold() in folded for t in excludes))

def native_sources(rule):
    out=[]
    for x in rule.get('fast',[]):
        u=urlsplit(x.get('url',''))
        # No external playlist redirects or access credentials. No explicit region-restricted source.
        if u.scheme!='https' or not u.hostname or u.username or u.password or u.fragment or not u.path.lower().endswith('.m3u8') or x.get('reference_only'): continue
        if x.get('regions') and 'IL' not in x['regions']: continue
        if not x.get('evidence') or not x.get('directory'): continue
        out.append({'kind':'hls','url':x['url'],'provider':x['provider'],'title':rule.get('name_en',''),'evidence':x['evidence']})
    return out

def refresh(config,state,yt,now,report,quota_left,max_cost=1000,allow_search=True):
    """Each official owner searched at most once/day; refresh known IDs first.
    Re-verify all published live IDs on every successful run; cached live results
    expire after 30 hours in the app. Shared owners use one search across rules.
    """
    rules=config.get('live_channels',{}); stored=state.setdefault('live_source_searches',{}); owners={}; known={}; found={}; output={}; spent=0
    def request(method,**kwargs):
        nonlocal spent
        cost=100 if method=='search' else 1
        if spent+cost>max_cost or quota_left()<cost: return None
        spent+=cost;return yt(method,**kwargs)
    for key,rule in rules.items():
        owners[key]=set(x for x in rule.get('youtube_channel_ids',[]) if CID.fullmatch(x)); known[key]=set(x for x in rule.get('known_live_ids',[]) if ID.fullmatch(x)); output[key]=native_sources(rule)
        for h in rule.get('youtube_handles',[]):
            try:
                cache=state.setdefault('live_owner_refs',{}); cid=cache.get(h,'')
                if not CID.fullmatch(cid):
                    r=request('channels',part='snippet',forHandle=h)
                    cid=next(iter((r or {}).get('items',[])),{}).get('id','')
                    if CID.fullmatch(cid): cache[h]=cid
                if CID.fullmatch(cid): owners[key].add(cid)
            except Exception as e: report['warnings'].append(f'Live owner {key}: {type(e).__name__}')
    all_owners=set().union(*owners.values()) if owners else set()
    # Channel thumbnails for entries that are live-only while uploads are pending.
    logos=state.setdefault('live_logos',{})
    missing=[c for c in sorted(all_owners) if now-logos.get(c,{}).get('at',0)>=7*86400]
    for i in range(0,len(missing),50):
        try:
            r=request('channels',part='snippet',id=','.join(missing[i:i+50]))
            for ch in (r or {}).get('items',[]):
                thumbs=ch.get('snippet',{}).get('thumbnails',{})
                logo=next((thumbs.get(k,{}).get('url') for k in ('high','medium','default') if thumbs.get(k,{}).get('url')),'')
                if logo: logos[ch['id']]={'at':now,'url':logo}
        except Exception as e: report['warnings'].append(f'Live logos: {type(e).__name__}')
    state['live_series_logos']={key:next((logos[c]['url'] for c in sorted(cs) if c in logos),'') for key,cs in owners.items()}
    search_owners=set().union(*(owners[k] for k,v in rules.items() if v.get('search_live',True))) if rules else set()
    # Fair ordering: owners never searched or with oldest search first.
    for cid in sorted(search_owners,key=lambda c:(stored.get(c,{}).get('at',0),c)):
        prev=stored.get(cid,{})
        found[cid]=set(prev.get('ids',[]))
        if not allow_search or now-prev.get('at',0)<20*3600 or spent+100+5>max_cost or quota_left()<105: continue
        try:
            r=request('search',part='snippet',channelId=cid,type='video',eventType='live',maxResults=50)
            if r is not None:
                ids=[x.get('id',{}).get('videoId','') for x in r.get('items',[])]; found[cid]={i for i in ids if ID.fullmatch(i)}
                stored[cid]={'at':now,'ids':sorted(found[cid])}
                if r.get('nextPageToken'): report['warnings'].append(f'Live owner {cid}: more than 50 concurrent live streams; review required')
        except Exception as e: report['warnings'].append(f'Live search {cid}: {type(e).__name__}')
    ids=sorted(set().union(*known.values(),*found.values())) if rules else []
    details={}
    for i in range(0,len(ids),50):
        try:
            r=request('videos',part='snippet,status,contentDetails,liveStreamingDetails',id=','.join(ids[i:i+50]))
            if r is not None: details.update({v['id']:v for v in r.get('items',[])})
        except Exception as e: report['warnings'].append(f'Live video validation: {type(e).__name__}')
    for key,rule in rules.items():
        accepted=[v for v in details.values() if rule.get('search_live',True) and eligible_live(v,owners[key],rule.get('live_title_terms',[]),rule.get('live_exclude_terms',[]))]
        # Prefer previously known dedicated broadcast, then newest live event.
        accepted.sort(key=lambda v:(v['id'] not in known[key],v['id']))
        for v in accepted:
            output[key].append({'kind':'youtube_live','video_id':v['id'],'provider':'YouTube','title':v['snippet']['title'],'verified_at':now})
        report['sources'].append({'key':key,'status':'live-source-review','native_candidates':len(native_sources(rule)),'verified_youtube_live':len(accepted),'provider_pages':rule.get('provider_pages',[]),'provider_region_note':rule.get('provider_region_note','')})
    report['live_quota_used']=spent
    return output

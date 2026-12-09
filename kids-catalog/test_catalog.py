import unittest, tempfile, json, pathlib, copy, unittest.mock as mock
from schedule import ANCHOR, build_cycle, schedule, locate, end, deduplicate
import build

def video(i, bucket, d=400, comp=False, title=None, source='a'):
    return {'v':f'{i:011d}','d':d,'b':bucket,'c':comp,'title':title or f'Episode {i}','source':source,'image':'','made_for_kids':True}

class Tests(unittest.TestCase):
    def test_every_item_once_and_no_adjacent_when_feasible(self):
        items=[video(i,str(i%4)) for i in range(32)]
        a=build_cycle('test',7,ANCHOR,items); b=build_cycle('test',7,ANCHOR,items)
        self.assertEqual(a,b);self.assertCountEqual([i['v'] for i in a['items']],[i['v'] for i in items]);self.assertFalse(a['warnings'])
        self.assertTrue(all(x['b']!=y['b'] for x,y in zip(a['items'],a['items'][1:])))
        c=build_cycle('test',8,end(a),items,a['items'][-1]);self.assertNotEqual(c['items'],a['items']);self.assertNotEqual(a['items'][-1]['v'],c['items'][0]['v'])
    def test_boundary_and_clock(self):
        items=[video(i,str(i%3),300+i) for i in range(20)];now=ANCHOR+123456
        c=schedule('test',items,[],now)
        for x in c[:2]:
            for delta in (0,1,x['length_sec']-1):
                s,i,off=locate(c,x['start_sec']+delta)
                self.assertEqual(sum(z['d'] for z in s['items'][:i])+off,delta)
            self.assertEqual(locate(c,end(x))[2],0)
        self.assertEqual(locate(c,now),locate(c,now))
        newer=schedule('test',items+[video(999,'new')],c,now+2)
        self.assertEqual(c[0],newer[0]);self.assertEqual(c[1],newer[1])
        self.assertTrue(any('00000000999'==x['v'] for cy in newer[len(c):] for x in cy['items']) or len(newer)==len(c))
    def test_compilation_spacing_and_impossible_report(self):
        items=[video(i,str(i%3),900) for i in range(30)]+[video(31,'a',1300,True),video(32,'b',1300,True)]
        c=build_cycle('test',0,ANCHOR,items);starts=[];t=ANCHOR
        for x in c['items']:
            if x['c']: starts.append(t)
            t+=x['d']
        self.assertTrue(all(b-a>=7200 for a,b in zip(starts,starts[1:])))
        d=build_cycle('test',1,ANCHOR,[video(1,'a',1300,True),video(2,'a',1300,True)])
        self.assertEqual(len(d['items']),2);self.assertIn('adjacent_bucket',d['warnings']);self.assertIn('compilation_spacing',d['warnings'])
    def test_dedup(self):
        items=[video(1,'x',300,title='A Day HD',source='primary'),video(2,'y',302,title='A Day',source='backup'),video(3,'x',310,title='A Day',source='primary')]
        self.assertEqual({x['v'] for x in deduplicate(items,['primary','backup'])},{items[0]['v'],items[2]['v']})
    def test_filter(self):
        v={'id':'a'*11,'status':{'embeddable':True,'privacyStatus':'public','madeForKids':True},'snippet':{'title':'Episode 1','publishedAt':'2026-01-02','liveBroadcastContent':'none'},'contentDetails':{'duration':'PT5M'}}
        source={'id':'UC'+'a'*22}; self.assertTrue(build.eligible(v,{},source,{},set())[0])
        for change in [lambda x:x['status'].update(embeddable=False),lambda x:x['contentDetails'].update(duration='PT60S'),lambda x:x['contentDetails'].update(regionRestriction={'blocked':['IL']}),lambda x:x['snippet'].update(title='Trailer'),lambda x:x['snippet'].update(liveBroadcastContent='upcoming'),lambda x:x.update(liveStreamingDetails={'actualEndTime':'2026-01-01'})]:
            a=copy.deepcopy(v);change(a);self.assertIsNone(build.eligible(a,{},source,{},set())[0])
        self.assertIsNone(build.eligible(v,{'require_reviewed_playlist':True},source,{},set())[0])
    def test_recursive_category(self):
        def pages(lang,**kw):
            name=kw['cmtitle'];depth=int(name[-1]) if name[-1].isdigit() else 0
            yield {'categorymembers':[{'title':f'page{depth}','ns':0},{'title':f'cat{depth+1}','ns':14}]}
        with mock.patch.object(build,'pages',pages): self.assertEqual(build.cat('en','cat0'),{'page0','page1','page2'})
    def test_pagination_and_publish(self):
        def fake(method,**kw): return {'items':[1,2],'nextPageToken':'p2'} if 'pageToken' not in kw else {'items':[3]}
        with mock.patch.object(build,'yt',fake):self.assertEqual(list(build.ypages('playlistItems',playlistId='x')),[[1,2],[3]])
        now=build.NOW;vs=[video(i,str(i%3),3600) for i in range(6)];cycles=schedule('test',vs,[],now)
        with tempfile.TemporaryDirectory() as p:
            out=pathlib.Path(p); meta={x['v']:x for x in vs};build.publish(out,[{'key':'test','name_he':'test','name_en':'test','cycles':cycles,'cycle':cycles[0],'next_cycle':cycles[1]}],meta)
            self.assertEqual(json.loads((out/'kids-catalog.json').read_text())['videos'],meta);self.assertIn('programme', (out/'kids-epg.xml').read_text())
    def test_quota_limit(self):
        old=build.Q
        try:
            build.Q=build.QMAX-99
            with self.assertRaises(build.Budget):build.yt('search',q='test')
            self.assertEqual(build.Q,build.QMAX-99)
        finally:build.Q=old

    def test_hebrew_config_scope_and_unique_registry(self):
        cfg=json.loads((build.BASE/'sources.json').read_text())
        entries=cfg['series']+cfg['additional_candidates']+cfg['hebrew_series']
        self.assertEqual(len(entries),len({e['key'] for e in entries}))
        self.assertEqual(len(cfg['series']),23)
        self.assertIn('Masha and the Bear',cfg['excluded_series'])
        combined=build.with_hebrew(cfg['series'],cfg)
        he={e['key']:e for e in combined if e['language_group']=='hebrew'}
        self.assertIn('he-masha',he)
        self.assertEqual(he['he-tutitu']['channel_ids'],['UCdRrIH4BGFjGLYrFYFG8Icg'])
        self.assertFalse(he['he-masha']['wikidata'])
        self.assertEqual(len(he),34)
    def test_content_minimum(self):
        item={'min_videos':20,'min_total_seconds':7200}
        self.assertFalse(build.enough_content(item,[video(i,'x',600) for i in range(19)]))
        self.assertFalse(build.enough_content(item,[video(i,'x',100) for i in range(20)]))
        self.assertTrue(build.enough_content(item,[video(i,'x',360) for i in range(20)]))
    def test_hebrew_and_mixed_source_filter(self):
        item={'language_group':'hebrew','required_title_terms':['דורה'],'playlist_title_terms':['דורה'],'min_duration':300,'prefer_full_episodes':True,'compilation_threshold_sec':1800}
        source={'id':'UC'+'a'*22,'mixed':True,'playlist_titles':{'p':'דורה - פרקים מלאים'}}
        v={'id':'x'*11,'status':{'embeddable':True,'privacyStatus':'public'},'snippet':{'title':'דורה פרק מלא','defaultAudioLanguage':'iw','liveBroadcastContent':'none'},'contentDetails':{'duration':'PT24M'}}
        got,why=build.eligible(v,item,source,{},set());self.assertTrue(got);self.assertFalse(got['c'])
        v['snippet']['title']='הרפתקה ביער';self.assertIsNone(build.eligible(v,item,source,{},set())[0]);self.assertTrue(build.eligible(v,item,source,{'x'*11:['p']},set())[0])
        v['snippet']['defaultAudioLanguage']='en';self.assertIsNone(build.eligible(v,item,source,{'x'*11:['p']},set())[0])
        v['snippet'].update(defaultAudioLanguage='he',title='דורה הצצה לפרק');self.assertIsNone(build.eligible(v,item,source,{},set())[0])
    def test_resumable_scan_and_shared_filter(self):
        source={'id':'UC'+'a'*22,'logo':'','mixed':False};pending={};calls=[]
        def fake(method,**kw):
            calls.append((method,kw));
            if method=='channels':return {'items':[{'contentDetails':{'relatedPlaylists':{'uploads':'UU'}},'statistics':{'videoCount':'2'}}]}
            if method=='playlistItems':
                if kw['playlistId']=='UU' and 'pageToken' not in kw:return {'items':[{'contentDetails':{'videoId':'a'*11}}],'nextPageToken':'next'}
                if kw['playlistId']=='UU':return {'items':[{'contentDetails':{'videoId':'b'*11}}]}
            if method=='playlists':return {'items':[]}
            if method=='videos':return {'items':[{'id':x,'snippet':{'title':'Episode '+x[0],'liveBroadcastContent':'none'},'status':{'embeddable':True,'privacyStatus':'public'},'contentDetails':{'duration':'PT10M'}} for x in kw['id'].split(',')]}
            raise AssertionError(method)
        def cut(method,**kw):
            if method=='playlistItems' and kw.get('pageToken')=='next':raise build.Budget('test quota')
            return fake(method,**kw)
        with mock.patch.object(build,'yt',cut):
            with self.assertRaises(build.Budget):build.scan_channel(source,{},pending)
        self.assertEqual(pending['token'],'next');self.assertEqual(pending['ids'],['a'*11])
        with mock.patch.object(build,'yt',fake):scan=build.scan_channel(source,{},pending)
        self.assertEqual(scan['ids'],['a'*11,'b'*11]);self.assertEqual(scan['expected'],2)
        before=len(calls)
        self.assertEqual(len(build.filter_scan({'key':'all'},source,scan,set())),2)
        self.assertEqual(len(build.filter_scan({'key':'one','required_title_terms':['Episode a']},source,scan,set())),1)
        self.assertEqual(len(calls),before)

    def test_error_reason_and_global_stop(self):
        import io
        from urllib.error import HTTPError
        error=HTTPError('https://example.invalid/?key=secret',403,'Forbidden',{},io.BytesIO(b'{"error":{"errors":[{"reason":"quotaExceeded","message":"secret"}]}}'))
        self.assertEqual(build.api_reasons(error),['quotaExceeded'])
        self.assertEqual(build.classify_api_error('channels',403,['quotaExceeded']),'global')
        self.assertEqual(build.classify_api_error('search',403,['quotaExceeded']),'search')
        self.assertEqual(build.classify_api_error('playlistItems',403,['playlistItemsNotAccessible']),'resource')
        self.assertEqual(build.classify_api_error('channels',403,['API_KEY_SERVICE_BLOCKED']),'global')
        error=HTTPError('https://example.invalid/?key=secret',403,'Forbidden',{},io.BytesIO(b'{"error":{"errors":[{"reason":"quotaExceeded"}]}}'))
        with mock.patch.object(build,'Q',0),mock.patch.object(build,'API_STOP',None),mock.patch.object(build.R,'urlopen',side_effect=error) as request:
            with self.assertRaises(build.Budget): build.yt('channels',id='x')
            with self.assertRaises(build.Budget): build.yt('videos',id='x')
            self.assertEqual(request.call_count,1)
            self.assertNotIn('secret',build.API_STOP)
    def test_bootstrap_is_verified_partial_and_prioritizes_reviewed(self):
        cid='UC'+'a'*22
        source={'id':cid,'channel':{'contentDetails':{'relatedPlaylists':{'uploads':'UU'}},'statistics':{'videoCount':'600'}},'logo':''}
        def fake(method,**kw):
            if method=='playlistItems':
                return {'items':[{'contentDetails':{'videoId':'a'*11}},{'contentDetails':{'videoId':'b'*11}}],'nextPageToken':'next'}
            if method=='videos':
                return {'items':[{'id':'a'*11,'snippet':{'channelId':cid}},{'id':'b'*11,'snippet':{'channelId':'other'}}]}
            raise AssertionError(method)
        with mock.patch.object(build,'yt',fake): scan=build.bootstrap_scan(source,pages=1)
        self.assertTrue(scan['bootstrap']);self.assertFalse(scan['full'])
        self.assertEqual(set(scan['details']),{'a'*11})
        self.assertEqual(scan['expected'],600)
        self.assertLess(build.initial_order({'key':'he-tutitu','reviewed_channel_ids':[cid]}),build.initial_order({'key':'aaa'}))

    def test_daily_registry_excludes_unreviewed_discovery(self):
        cfg=json.loads((build.BASE/'sources.json').read_text())
        rows=build.approved_registry(cfg)
        self.assertTrue(all(build.reviewed(x) for x in rows))
        self.assertIn('he-tutitu',{x['key'] for x in rows})
        self.assertIn('pingu',{x['key'] for x in rows})
        self.assertNotIn('bernard',{x['key'] for x in rows})
        self.assertEqual(len(rows),len({x['key'] for x in rows}))
        item=next(x for x in rows if x['key']=='pingu')
        with mock.patch.object(build,'official_refs',side_effect=AssertionError('discovery not allowed')), mock.patch.object(build,'yt',return_value={'items':[]}) as api:
            build.resolve(item,{},reviewed_only=True,allow_search=False)
            self.assertTrue(all(c.args[0]!='search' for c in api.call_args_list))

if __name__=='__main__': unittest.main()

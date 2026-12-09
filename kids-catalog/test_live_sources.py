import unittest
import live_sources as l

C='UC'+'a'*22
OTHER='UC'+'b'*22
V='A'*11
X='B'*11
NOW=1800000000

def item(vid=V,cid=C,title='Tom and Jerry Live',**kw):
    a={'id':vid,'snippet':{'channelId':cid,'title':title,'liveBroadcastContent':'live'},'status':{'privacyStatus':'public','embeddable':True},'contentDetails':{},'liveStreamingDetails':{'actualStartTime':'2026-01-01T00:00:00Z'}}
    a.update(kw);return a

class LiveTests(unittest.TestCase):
    def test_active_public_owned_embeddable_only(self):
        self.assertTrue(l.eligible_live(item(),{C},['Tom and Jerry']))
        for v in (item(cid=OTHER),item(title='Looney Tunes'),item(status={'privacyStatus':'private','embeddable':True}),item(status={'privacyStatus':'public','embeddable':False}),item(contentDetails={'regionRestriction':{'blocked':['IL']}}),item(contentDetails={'regionRestriction':{'allowed':['US']}}),item(liveStreamingDetails={'actualStartTime':'x','actualEndTime':'x'}),item(snippet={'channelId':C,'title':'Tom and Jerry','liveBroadcastContent':'upcoming'})):
            self.assertFalse(l.eligible_live(v,{C},['Tom and Jerry']))
        self.assertFalse(l.eligible_live(item(title='Tom and Jerry with Looney Tunes'),{C},['Tom and Jerry'],['Looney Tunes']))
    def test_hls_no_proxy_or_region_bypass(self):
        base={'provider':'FAST','url':'https://example.com/live.m3u8','evidence':'https://example.com','directory':'https://example.com/catalog'}
        self.assertEqual(len(l.native_sources({'fast':[base]})),1)
        for x in ({**base,'regions':['US']},{**base,'reference_only':True},{**base,'url':'http://example.com/live.m3u8'},{**base,'url':'https://user:password@example.com/live.m3u8'},{**base,'url':'https://example.com/watch'},{**base,'evidence':''}): self.assertFalse(l.native_sources({'fast':[x]}))
    def test_shared_owner_and_actual_reverification(self):
        calls=[]
        def api(method,**p):
            calls.append(method)
            if method=='channels': return {'items':[{'id':C,'snippet':{'thumbnails':{'high':{'url':'https://example.com/logo.png'}}}}]}
            if method=='search': return {'items':[{'id':{'videoId':V}},{'id':{'videoId':X}}]}
            return {'items':[item(),item(X,title='Tom and Jerry with Looney Tunes')]}
        config={'live_channels':{'tom':{'youtube_channel_ids':[C],'live_title_terms':['Tom and Jerry'],'live_exclude_terms':['Looney Tunes']},'mix':{'youtube_channel_ids':[C],'live_title_terms':['Looney Tunes']}}}
        state={};report={'sources':[],'warnings':[]}
        got=l.refresh(config,state,api,NOW,report,lambda:2900)
        self.assertEqual(calls.count('search'),1);self.assertEqual([x['video_id'] for x in got['tom']],[V]);self.assertEqual([x['video_id'] for x in got['mix']],[X]);self.assertEqual(report['live_quota_used'],102)
        self.assertEqual(state['live_series_logos']['tom'],'https://example.com/logo.png')
        calls.clear();got=l.refresh(config,state,api,NOW+3600,report,lambda:2900)
        self.assertNotIn('search',calls);self.assertEqual(calls,['videos'])
    def test_quota_reserve_and_no_stale_live(self):
        calls=[]
        config={'live_channels':{'tom':{'youtube_channel_ids':[C],'known_live_ids':[V],'live_title_terms':['Tom and Jerry']}}}
        def api(method,**p):calls.append(method);return {'items':[]}
        got=l.refresh(config,{},api,NOW,{'sources':[],'warnings':[]},lambda:5,max_cost=5)
        self.assertNotIn('search',calls);self.assertFalse(got['tom'])
    def test_hls_before_youtube(self):
        rule={'youtube_channel_ids':[C],'known_live_ids':[V],'fast':[{'url':'https://example.com/live.m3u8','provider':'FAST','evidence':'https://example.com','directory':'https://example.com/list'}]}
        def api(method,**p):return {'items':[item()]} if method=='videos' else {'items':[]}
        got=l.refresh({'live_channels':{'a':rule}},{},api,NOW,{'sources':[],'warnings':[]},lambda:2900)
        self.assertEqual([x['kind'] for x in got['a']],['hls','youtube_live'])
    def test_daily_refresh_revalidates_known_live_without_search(self):
        calls=[]
        def api(method,**params):
            calls.append(method)
            return {'items':[item()]} if method=='videos' else {'items':[]}
        config={'live_channels':{'tom':{'youtube_channel_ids':[C],'known_live_ids':[V]}}}
        got=l.refresh(config,{},api,NOW,{'sources':[],'warnings':[]},lambda:2900,allow_search=False)
        self.assertNotIn('search',calls)
        self.assertEqual([x['video_id'] for x in got['tom']],[V])
if __name__=='__main__':unittest.main()

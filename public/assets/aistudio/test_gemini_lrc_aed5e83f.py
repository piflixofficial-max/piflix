import os, sys, json, shutil, tempfile, subprocess, io, contextlib
tmp=tempfile.mkdtemp(); here=os.path.dirname(os.path.abspath(__file__))
for f in ('kaggle_pipeline.py','lyrics_core.py','autosync.py'): shutil.copy(os.path.join(here,f),tmp)
sys.path.insert(0,tmp); os.chdir(tmp)
import kaggle_pipeline as K
ok=lambda l,c:print(('PASS ' if c else 'FAIL ')+l)

# ---------- 1. merge rules ----------
orig=['tum hi ho','meri aashiqui','kuch aur']
r=K.merge_gemini_lines(orig,['Tum hi ho','meri aashiqui hai','completely different words here'])
ok('small fix accepted, case-only change ignored, rewrite rejected (original kept)',r and r[0]==['tum hi ho','meri aashiqui hai','kuch aur'] and r[1]==1)
ok('wrong line count -> unusable',K.merge_gemini_lines(orig,['a','b']) is None and K.merge_gemini_lines(orig,'text') is None)
ok('empty answer line keeps the original',K.merge_gemini_lines(['abc def'],[''])[0]==['abc def'])
ok('other script (translation/transliteration) rejected',K.merge_gemini_lines(['tum hi ho'],['तुम ही हो'])[0]==['tum hi ho'])
ok('dict-shaped lines accepted',K.merge_gemini_lines(['tum hi ho'],[{'text':'tum hee ho'}])[1]==1)

# ---------- fake Gemini ----------
calls=[]; behaviour={'mode':'fix'}
class Resp:
    def __init__(s,code,body): s.status_code=code; s._b=body
    def raise_for_status(s):
        if s.status_code>=400: raise RuntimeError(f'HTTP {s.status_code} for url ...key={K.GEMINI_API_KEY}')
    def json(s): return s._b
def fake_post(url,json=None,headers=None,timeout=None):
    calls.append({'url':url,'payload':json,'headers':headers})
    m=behaviour['mode']
    if m=='429once' and len(calls)==1: return Resp(429,{})
    if m=='boom': raise RuntimeError(f'connection failed: {url} key={K.GEMINI_API_KEY}')
    prompt=json['contents'][0]['parts'][1]['text']
    start=prompt.index('Existing lyrics (JSON):\n')+len('Existing lyrics (JSON):\n')
    lines=__import__('json').loads(prompt[start:])
    if m=='short': out=lines[:-1]
    else: out=[l.replace('aashikee','aashiqui') for l in lines]
    return Resp(200,{'candidates':[{'content':{'parts':[{'text':__import__('json').dumps({'lines':out})}]}}]})
K.requests.post=fake_post; K.time.sleep=lambda s:None
K.GEMINI_API_KEY='SECRET-KEY-123'

# a real 8 s song file + sidecar lyrics
song=os.path.join(tmp,'Artist - Song.mp3')
subprocess.run(['ffmpeg','-y','-loglevel','error','-f','lavfi','-i','sine=frequency=440:duration=8','-q:a','9',song],check=True)
os.utime(song,(1600000000,1600000000))
lrc_path=song[:-4]+'.lrc'
open(lrc_path,'w',encoding='utf-8').write('[ti:Song]\n[00:01.00]tum hi ho aashikee\n[00:03.50]meri aashikee ka\n[00:06.00]koi sur nahi\n')
proxy=os.path.join(tmp,'p.mp3'); K.make_proxy(song,proxy)
item={'id':1,'title':'Song','artist':'Artist','album':'','file_path':song}

# ---------- 2. request shape ----------
out=K.gemini_check_lyrics(proxy,'Song','Artist',['tum hi ho aashikee','meri aashikee ka'])
c=calls[-1]
ok('3.5 request: key in header, NOT in url; audio + lyric lines in the prompt',c['headers']=={'x-goog-api-key':'SECRET-KEY-123'} and 'SECRET' not in c['url']
   and 'inlineData' in c['payload']['contents'][0]['parts'][0] and 'tum hi ho aashikee' in c['payload']['contents'][0]['parts'][1]['text'])
ok('gemini-3.x: no temperature sent',  'temperature' not in c['payload']['generationConfig'] and 'gemini-3.5-flash' in c['url'])
K.GEMINI_MODEL='gemini-2.5-flash'; K.gemini_check_lyrics(proxy,'S','A',['x y']); ok('older model keeps temperature 0.1',calls[-1]['payload']['generationConfig'].get('temperature')==0.1)
K.GEMINI_MODEL='gemini-3.8-flash'; K.gemini_check_lyrics(proxy,'S','A',['x y']); ok('PIFLIX_GEMINI_MODEL switch (3.8) reaches the URL','gemini-3.8-flash' in calls[-1]['url'])
K.GEMINI_MODEL='gemini-3.5-flash'
ok('corrections returned',out and out[0]==['tum hi ho aashiqui','meri aashiqui ka'] and out[1]==2)

# ---------- 3. resilience ----------
calls.clear(); behaviour['mode']='429once'; r=K.gemini_check_lyrics(proxy,'S','A',['aashikee']); ok('429 then success: retried, result used',len(calls)==2 and r and r[1]==1)
behaviour['mode']='boom'; buf=io.StringIO()
with contextlib.redirect_stdout(buf): r=K.gemini_check_lyrics(proxy,'S','A',['aashikee'])
ok('network error: skipped, key redacted in the log',r is None and 'SECRET' not in buf.getvalue() and '***' in buf.getvalue())
behaviour['mode']='short'; buf=io.StringIO()
with contextlib.redirect_stdout(buf): r=K.gemini_check_lyrics(proxy,'S','A',['a b','c d'])
ok('wrong line count from Gemini: ignored with a message',r is None and 'ignored' in buf.getvalue())
behaviour['mode']='fix'

# ---------- 4. stage_batch with an existing .lrc ----------
calls.clear(); stage=os.path.join(tmp,'stage'); buf=io.StringIO()
with contextlib.redirect_stdout(buf): token,man=K.stage_batch([item],stage,'user',use_gemini=True)
m=man[0]; disk=json.load(open(os.path.join(stage,'manifest.json'),encoding='utf-8'))['items'][0]
ok('--gemini + .lrc: Gemini was called once with that .lrc text',len(calls)==1 and 'tum hi ho aashikee' in calls[0]['payload']['contents'][0]['parts'][1]['text'])
ok('manifest: words corrected, ORIGINAL timestamps kept, count recorded',[(l['t'],l['text']) for l in disk['lrc_lines']]==[(1.0,'tum hi ho aashiqui'),(3.5,'meri aashiqui ka'),(6.0,'koi sur nahi')] and disk['gemini_fixed']==2)
ok('log shows before/after examples to check by ear','corrected' in buf.getvalue() and 'aashikee' in buf.getvalue())
calls.clear(); token,man2=K.stage_batch([item],os.path.join(tmp,'stage2'),'user',use_gemini=False)
ok('without --gemini nothing is sent and the .lrc is untouched',len(calls)==0 and man2[0]['gemini_fixed']==0 and man2[0]['lrc_lines'][0]['text']=='tum hi ho aashikee')

# ---------- 5. plain .txt ----------
os.remove(lrc_path); open(song[:-4]+'.txt','w',encoding='utf-8').write('tum hi ho aashikee\nmeri aashikee ka\n')
with contextlib.redirect_stdout(io.StringIO()): _,man3=K.stage_batch([item],os.path.join(tmp,'stage3'),'user',use_gemini=True)
ok('--gemini + plain .txt: corrected lines go to the aligner',man3[0]['txt_lines']==['tum hi ho aashiqui','meri aashiqui ka'] and man3[0]['gemini_fixed']==2)
open(lrc_path,'w',encoding='utf-8').write('[ti:Song]\n[00:01.00]tum hi ho aashikee\n[00:03.50]meri aashikee ka\n[00:06.00]koi sur nahi\n'); os.remove(song[:-4]+'.txt')

# ---------- 6. apply: timing already fine, nothing trimmed, Gemini fixed words -> file must be rewritten ----------
with contextlib.redirect_stdout(io.StringIO()): _,man=K.stage_batch([item],os.path.join(tmp,'stage4'),'user',use_gemini=True)
before=(os.path.getsize(song),os.stat(song).st_mtime_ns)
K.init_state_db(); conn=K.sqlite3.connect(K.STATE_DB)
res={'items':[{'id':1,'ok':True,'head_cut':0.0,'tail_cut':man[0]['duration'],'lrc':{'kind':'unchanged','lines':None},'note':''}]}
with contextlib.redirect_stdout(io.StringIO()): n=K.apply_results(res,man,conn)
txt=open(lrc_path,encoding='utf-8').read()
ok('apply "unchanged" + Gemini fix: .lrc rewritten with corrected words and original times','aashiqui' in txt and 'aashikee' not in txt and '[00:01.00]tum hi ho aashiqui' in txt)
ok('audio file itself untouched (no trim)',before==(os.path.getsize(song),os.stat(song).st_mtime_ns) and n==1)
# without Gemini fix the old behaviour is unchanged: "unchanged" + no trim -> file not rewritten
open(lrc_path,'w',encoding='utf-8').write('[00:01.00]original text\n')
with contextlib.redirect_stdout(io.StringIO()): _,man=K.stage_batch([item],os.path.join(tmp,'stage5'),'user',use_gemini=False)
with contextlib.redirect_stdout(io.StringIO()): K.apply_results(res,man,K.sqlite3.connect(K.STATE_DB))
ok('no Gemini fix + unchanged + no trim: .lrc left alone (old behaviour)',open(lrc_path,encoding='utf-8').read()=='[00:01.00]original text\n')

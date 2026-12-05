import asyncio,base64,inspect,json,os,re,sys,time,urllib.parse
import websockets


def connect(url, headers, **kw):
    """websockets 12 usa extra_headers; 14+ usa additional_headers. Mismo criterio que nix_streams."""
    try:
        params = inspect.signature(websockets.connect).parameters
    except (TypeError, ValueError):
        params = {}
    name = 'additional_headers' if 'additional_headers' in params else 'extra_headers'
    return websockets.connect(url, **{name: headers}, **kw)
S=sys.argv[1]; PROV=sys.argv[2]; CFG=sys.argv[3] if len(sys.argv)>3 else 'default'
CH=0.05  # 50 ms por bloque, a ritmo de tiempo real
# Este arnes alimenta el audio en bucle cerrado con la propia red del equipo, mientras que en una
# llamada real el audio atraviesa Twilio y el cierre del turno se mide contra la grabacion dual.
# Medido el 24-nov con el MISMO modelo (-agent): harness 445 ms vs produccion 826 ms => el harness
# SUBESTIMA ~380 ms. Sirve para comparar proveedores entre si, NUNCA para afirmar la latencia real.
SESGO_HARNESS_MS = 380
def env_key(name):
    k=os.environ.get(name,'')
    if not k: raise SystemExit('Falta la variable de entorno '+name)
    return k
def el_key():
    return env_key('ELEVENLABS_API_KEY')
def setup(sr):
    if PROV=='deepgram':
        k=env_key('DEEPGRAM_API_KEY')
        lang_tok,_,ep_tok=CFG.rpartition('_') if '_' in CFG else ('es',None,CFG)
        lang={'multi':'multi','es419':'es-419','es':'es','':'es'}.get(lang_tok,'es')
        ep={'ep300':300,'ep500':500,'default':10}.get(ep_tok,300)
        q=dict(model='nova-3',language=lang,encoding='linear16',sample_rate=sr,channels=1,interim_results='true',endpointing=ep,smart_format='true',vad_events='true',utterance_end_ms=1000)
        return 'wss://api.deepgram.com/v1/listen?'+urllib.parse.urlencode(q),{'Authorization':'Token '+k}
    if PROV=='elevenlabs':
        k=el_key()
        mod_tok,_,vad_tok=CFG.rpartition('_') if '_' in CFG else ('v2',None,CFG)
        mid='scribe_v3_live' if mod_tok.startswith('v3') else 'scribe_v2_realtime'
        q=dict(model_id=mid,audio_format=f'pcm_{sr}',commit_strategy='vad')
        if not mod_tok.endswith('nolang'): q['language_code']='es'
        if vad_tok!='default': q['vad_silence_threshold_secs']=vad_tok.replace('vad','')
        return 'wss://api.elevenlabs.io/v1/speech-to-text/realtime?'+urllib.parse.urlencode(q),{'xi-api-key':k}
    if PROV=='assemblyai':
        k=env_key('ASSEMBLYAI_API_KEY')
        model,mode=CFG.split('/') if '/' in CFG else ('universal-3-6-pro','balanced')
        q=dict(speech_model=model,encoding='pcm_s16le',sample_rate=sr,language_codes='es')
        if mode!='none': q['mode']=mode
        return 'wss://streaming.assemblyai.com/v3/ws?'+urllib.parse.urlencode(q),{'Authorization':k}
async def run(clip):
    sr=clip['sr']; raw=open(clip['file'],'rb').read()
    speech_end=clip['speech_s']  # s desde el inicio del clip
    url,hdr=setup(sr); ev=[]; t0=None
    async with connect(url,hdr,max_size=None) as ws:
        async def recv():
            try:
                async for m in ws:
                    if isinstance(m,bytes): continue
                    ev.append((time.monotonic(),json.loads(m)))
            except Exception as e: ev.append((time.monotonic(),{'_close':str(e)[:120]}))
        rt=asyncio.create_task(recv()); await asyncio.sleep(0.6)
        n=int(sr*CH)*2; t0=time.monotonic()
        for i in range(0,len(raw),n):
            ch=raw[i:i+n]
            if PROV=='elevenlabs': await ws.send(json.dumps({'message_type':'input_audio_chunk','audio_base_64':base64.b64encode(ch).decode(),'sample_rate':sr}))
            else: await ws.send(ch)
            await asyncio.sleep(max(0,t0+(i//n+1)*CH-time.monotonic()))
        await asyncio.sleep(1.0)
        try:
            if PROV=='deepgram': await ws.send(json.dumps({'type':'CloseStream'}))
            elif PROV=='assemblyai': await ws.send(json.dumps({'type':'Terminate'}))
            elif PROV=='elevenlabs': await ws.send(json.dumps({'message_type':'input_audio_chunk','audio_base_64':'','commit':True,'sample_rate':sr}))
        except Exception: pass
        await asyncio.sleep(1.5)
        await ws.close(); await rt
    return ev,t0,speech_end
def analyze(ev,t0,speech_end):
    T=lambda t:t-t0
    first_partial=None;final=None;text='';segs=[];raw_types=set()
    for t,m in ev:
        ty=m.get('type') or m.get('message_type');raw_types.add(str(ty))
        if PROV=='deepgram' and ty=='Results':
            tr=m['channel']['alternatives'][0]['transcript']
            if tr and first_partial is None: first_partial=T(t)
            if m.get('is_final') and tr: segs.append(tr)
            if m.get('speech_final') and T(t)>=speech_end-0.3 and final is None: final=T(t); text=' '.join(segs)
        elif PROV=='elevenlabs':
            tx=m.get('text','')
            if ty=='partial_transcript' and tx and first_partial is None: first_partial=T(t)
            if ty in('committed_transcript','committed_transcript_with_timestamps') and tx:
                segs.append(tx)
                if T(t)>=speech_end-0.3 and final is None: final=T(t); text=' '.join(segs)
        elif PROV=='assemblyai' and ty=='Turn':
            tx=m.get('transcript','')
            if tx and first_partial is None: first_partial=T(t)
            if m.get('end_of_turn') and tx and T(t)>=speech_end-0.3 and final is None: final=T(t); text=tx
    if final is None and segs: text=' '.join(segs)
    return dict(first_partial_after_start=first_partial,final_after_speech_end=(None if final is None else round(final-speech_end,2)),text=text,types=sorted(raw_types))
async def main():
    clips=[c for c in json.load(open(S+'/stt/clips.json')) if not(c['call']=='63a555' and c['turn']==3)]
    if os.environ.get('CLIPFILTER'):
        want={tuple(x.split(':')) for x in os.environ['CLIPFILTER'].split(',')}
        clips=[c for c in clips if (c['call'],str(c['turn'])) in want]
    if len(sys.argv)>4: clips=clips[:int(sys.argv[4])]
    out=[]
    last=0
    for c in clips:
        if PROV=='assemblyai':
            w=13-(time.monotonic()-last)
            if w>0 and last: await asyncio.sleep(w)
            last=time.monotonic()
        try:
            ev,t0,se=await run(c); r=analyze(ev,t0,se)
            err=[m for _,m in ev if m.get('_close') or str(m.get('type') or m.get('message_type','')).lower().find('error')>=0]
            if err and not r['text']: r['error']=str(err[0])[:300]
        except Exception as e: r=dict(error=str(e)[:300])
        r.update(call=c['call'],turn=c['turn'],twilio=c['twilio'],speech_s=round(c['speech_s'],2)); out.append(r)
        print(c['call'],c['turn'],'|',r.get('final_after_speech_end'),'|',(r.get('text') or r.get('error',''))[:75],flush=True)
    json.dump(out,open(f"{S}/stt/res_{PROV}_{CFG.replace('/','_')}{os.environ.get('RESSUFFIX','')}.json",'w'),ensure_ascii=False,indent=1)
asyncio.run(main())

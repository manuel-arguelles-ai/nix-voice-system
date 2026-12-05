import asyncio,json,os,re,sys,time,base64,urllib.parse,websockets
S=sys.argv[1]
exec(open(S+'/harness.py').read().split("async def run")[0].replace("S=sys.argv[1]; PROV=sys.argv[2]; CFG=sys.argv[3] if len(sys.argv)>3 else 'default'","PROV='x';CFG='default'"))
clip=json.load(open(S+'/clips.json'))[1]
raw=open(clip['file'],'rb').read()[:8000*2*4]
async def dg(lang):
    k=env_key('DEEPGRAM_API_KEY')
    q=dict(model='nova-3',language=lang,encoding='linear16',sample_rate=8000,channels=1,interim_results='true',endpointing=300)
    async with websockets.connect('wss://api.deepgram.com/v1/listen?'+urllib.parse.urlencode(q),additional_headers={'Authorization':'Token '+k}) as ws:
        for i in range(0,len(raw),800): await ws.send(raw[i:i+800]); await asyncio.sleep(0.05)
        await ws.send(json.dumps({'type':'CloseStream'}))
        out=[]
        try:
            async for m in ws:
                d=json.loads(m)
                if d.get('type')=='Metadata': out.append(('Metadata',d))
                if d.get('type')=='Results' and 'model_info' in d.get('metadata',{}): out.append(('model_info',d['metadata']['model_info']))
        except Exception as e: out.append(('fin',str(e)[:80]))
        return out
async def el():
    k=el_key()
    q=dict(model_id='scribe_v2_realtime',audio_format='pcm_8000',language_code='es',commit_strategy='vad',vad_silence_threshold_secs='0.5')
    async with websockets.connect('wss://api.elevenlabs.io/v1/speech-to-text/realtime?'+urllib.parse.urlencode(q),additional_headers={'xi-api-key':k}) as ws:
        first=json.loads(await asyncio.wait_for(ws.recv(),10)); return first
async def main():
    for lang in ('es','multi'):
        r=await dg(lang)
        print('DEEPGRAM language=',lang)
        for t,d in r[:3]: print('  ',t,json.dumps(d)[:260])
    print('ELEVENLABS primer mensaje:',json.dumps(await el())[:400])
asyncio.run(main())

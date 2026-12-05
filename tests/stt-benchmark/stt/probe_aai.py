import asyncio,json,sys,urllib.parse,websockets
S=sys.argv[1]
exec(open(S+'/harness.py').read().split("async def run")[0].replace("S=sys.argv[1]; PROV=sys.argv[2]; CFG=sys.argv[3] if len(sys.argv)>3 else 'default'","PROV='x';CFG='default'"))
K=env_key('ASSEMBLYAI_API_KEY')
async def t(model,extra):
    q=dict(speech_model=model,encoding='pcm_s16le',sample_rate=8000); q.update(extra)
    try:
        async with websockets.connect('wss://streaming.assemblyai.com/v3/ws?'+urllib.parse.urlencode(q),additional_headers={'Authorization':K}) as ws:
            m=json.loads(await asyncio.wait_for(ws.recv(),10))
            return m.get('type'),json.dumps(m.get('configuration',m))[:230]
    except Exception as e: return 'ERR',str(e)[:200]
async def main():
    for model,extra in (('assemblyai-stt-3-7-realtime',{'language_codes':'es'}),('assemblyai-stt-3-7-realtime',{}),('universal-streaming-multilingual',{}),('universal-3-6-pro',{'language_codes':'es'}),('assemblyai-stt-3-7-realtime-agent',{'language_codes':'es'})):
        print(model,extra,'->',await t(model,extra))
asyncio.run(main())

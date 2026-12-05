import asyncio,json,sys,urllib.parse,websockets
S=sys.argv[1]
exec(open(S+'/harness.py').read().split("async def run")[0].replace("S=sys.argv[1]; PROV=sys.argv[2]; CFG=sys.argv[3] if len(sys.argv)>3 else 'default'","PROV='x';CFG='default'"))
async def t(mid,lang):
    q=dict(model_id=mid,audio_format='pcm_8000',commit_strategy='vad',vad_silence_threshold_secs='0.5')
    if lang: q['language_code']=lang
    try:
        async with websockets.connect('wss://api.elevenlabs.io/v1/speech-to-text/realtime?'+urllib.parse.urlencode(q),additional_headers={'xi-api-key':el_key()}) as ws:
            m=json.loads(await asyncio.wait_for(ws.recv(),8)); return m.get('message_type'),m.get('config',{}).get('language_code'),str(m)[:160] if m.get('message_type')!='session_started' else 'ok'
    except Exception as e: return 'ERR',str(e)[:140],''
async def main():
    for mid in ('scribe_v2_realtime','scribe_v3_realtime','scribe_v3_live','scribe_v3'):
        print(mid, await t(mid,'es'))
    print('scribe_v2_realtime sin idioma', await t('scribe_v2_realtime',None))
asyncio.run(main())

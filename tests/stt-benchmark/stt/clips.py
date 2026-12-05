import json,os,re,subprocess,sys,wave,struct
S=sys.argv[1]
def ts(s):
    h,m,x=s.split(':');return int(h)*3600+int(m)*60+float(x)
calls={};cur=None
for l in open('/tmp/nix-voice-system.log',errors='ignore'):
    m=re.match(r'(\d\d:\d\d:\d\d\.\d{3}) (.*)',l.rstrip())
    if not m: continue
    t,x=ts(m.group(1)),m.group(2)
    mm=re.search(r'\(SID: (CA\w+)\)',x)
    if 'Llamada entrante' in x and mm and mm.group(1) not in calls: cur=mm.group(1);calls[cur]=dict(recv=[],resp=[],said=[],rec=None)
    if cur in calls:
        d=calls[cur]
        if 'Grabación dual iniciada' in x: d['rec']=t
        if '🎤 Usuario dijo' in x: d['recv'].append(t);d['said'].append(x.split(': ',1)[1])
        if '🤖 Nix responde' in x: d['resp'].append(t)
def voice(f,noise='-38dB',dd=0.6):
    o=subprocess.run(['ffmpeg','-i',f,'-af',f'silencedetect=noise={noise}:d={dd}','-f','null','-'],capture_output=True,text=True).stderr
    a=[float(x) for x in re.findall(r'silence_start: ([\d.]+)',o)];e=[float(x) for x in re.findall(r'silence_end: ([\d.]+)',o)]
    return [(e[i-1] if i else 0.0,s) for i,s in enumerate(a) if s-(e[i-1] if i else 0.0)>0.25]
meta=[]
for suf in ('78ea5b','63a555'):
    sid=[k for k in calls if k.endswith(suf)][0];d=calls[sid];D=f"{S}/an/{suf}"
    A=voice(D+'/a.wav');B=voice(D+'/b.wav');t0=d['rec']
    w=wave.open(D+'/a.wav');sr=w.getframerate();pcm=w.readframes(w.getnframes());w.close()
    print(suf,'sr',sr,'dur',len(pcm)/2/sr)
    prev_end=0.0
    if B:
        prev_end=B[0][1]
        for s_,e_ in B[1:]:
            if s_-prev_end<1.5: prev_end=e_
            else: break
    for i,(rv,rp) in enumerate(zip(d['recv'],d['resp'])):
        rv-=t0;rp-=t0
        segs=[(s,e) for s,e in A if s>=prev_end-0.2 and e<=rv+0.3]
        if not segs: print('  turno',i+1,'sin voz detectada');continue
        k=len(segs)-1
        while k>0 and segs[k][0]-segs[k-1][1]<1.8: k-=1
        us=max(0,segs[k][0]-0.3);ue=segs[-1][1]+0.2
        # fin de la respuesta de Nix en este turno (para el siguiente)
        bs=[(s,e) for s,e in B if s>=rp-0.15]
        if bs:
            end=bs[0][1]
            for s,e in bs[1:]:
                if s-end<1.5: end=e
                else: break
            prev_end=end
        a0=int(us*sr)*2;a1=int(ue*sr)*2
        sp=pcm[a0:a1]+b'\x00\x00'*int(3.0*sr)
        fn=f"{S}/stt/clips/{suf}_t{i+1}.raw";open(fn,'wb').write(sp)
        meta.append(dict(call=suf,turn=i+1,file=fn,sr=sr,speech_s=(ue-us),twilio=d['said'][i]))
        print(f"  t{i+1}: voz {ue-us:4.1f}s | Twilio: {d['said'][i][:60]}")
json.dump(meta,open(S+'/stt/clips.json','w'),ensure_ascii=False,indent=1)

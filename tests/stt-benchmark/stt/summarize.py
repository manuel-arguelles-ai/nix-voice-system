import json,glob,statistics as st,sys,re,os
S=sys.argv[1]
R={os.path.basename(f)[4:-5]:json.load(open(f)) for f in sorted(glob.glob(S+'/stt/res_*.json'))}
def norm(t): return re.sub(r'[^a-záéíóúñü ]','',t.lower())
print(f"{'config':26} {'n':>3} {'sin final':>9} {'mediana':>8} {'p90':>6} {'mín':>5} {'máx':>5}  Nix(t2-4 de 6)")
for k,rs in R.items():
    L=[r['final_after_speech_end'] for r in rs if r.get('final_after_speech_end') is not None]
    miss=sum(1 for r in rs if r.get('final_after_speech_end') is None)
    nixset=[r for r in rs if r['turn'] in (2,3,4)]
    nix=sum(1 for r in nixset if 'nix' in norm(r.get('text','')))
    if L:
        L2=sorted(L);p90=L2[min(len(L2)-1,int(len(L2)*0.9))]
        print(f"{k:26} {len(rs):>3} {miss:>9} {st.median(L):>7.2f}s {p90:>5.2f}s {min(L):>4.2f}s {max(L):>4.2f}s  {nix}/{len(nixset)}")
    else: print(f"{k:26} {len(rs):>3} {miss:>9}   sin datos", rs[0].get('error','')[:100])
print()
keys=list(R)
rows={}
for k in keys:
    for r in R[k]: rows.setdefault((r['call'],r['turn']),{'twilio':r['twilio']})[k]=r.get('text') or ('ERR '+r.get('error','')[:40])
for (c,t),d in sorted(rows.items()):
    print(f"[{c} t{t}] Twilio : {d['twilio']}")
    for k in keys: print(f"   {k:22}: {d.get(k,'—')}")

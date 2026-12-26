"""Synthesizes the built-in click packs into sounds/packs/ (needs numpy; only for development).

Every click is computed: a bank of short, inharmonic resonances (the switch and case), a low 'thock',
a little contact noise and a few dark early reflections. No recordings are used.

    py tools/make_sounds.py
"""
import os, shutil, wave

import numpy as np

SR=48000
def filt(x,lo,hi,slope=2):
    n=len(x)*2; X=np.fft.rfft(x,n); f=np.fft.rfftfreq(n,1/SR)+1e-9
    X*=1/np.sqrt((1+(lo/f)**(2*slope))*(1+(f/hi)**(2*slope)))
    return np.fft.irfft(X,n)[:len(x)]
def strike(rng,p,t0=0.0,gain=1.0,n=int(.14*SR)):
    t=np.arange(n)/SR-t0; on=t>=0; tt=np.where(on,t,0)
    atk=p['atk']/1000
    env0=np.where(on,1-np.exp(-(tt/atk)**2),0)
    # body: dense inharmonic modes under a log-frequency bell, so it reads as material and not as a note
    y=np.zeros(n); k=p.get('modes',26)
    fs=np.exp(np.linspace(np.log(p['lo']),np.log(p['hi']),k)+rng.normal(0,.045,k))
    for f in fs:
        a=np.exp(-.5*(np.log2(f/p['cen'])/p['wid'])**2)*np.exp(rng.normal(0,.22))
        tau=p['tau']/1000*(p['cen']/f)**.65
        y+=a*np.exp(-tt/tau)*np.sin(2*np.pi*f*tt+rng.uniform(-.5,.5))*on
    y=y/np.abs(y).max()
    # low 'thock' with a slight downward glide
    th=p.get('thock',0)
    if th:
        f0=p['tf']*(1+.18*np.exp(-tt/.006)); ph=2*np.pi*np.cumsum(f0)/SR
        y+=th*np.exp(-tt/(p['tt']/1000))*np.sin(ph-ph[np.argmax(on)])*on
    # contact texture
    nz=filt(rng.normal(0,1,n),p['nlo'],p['nhi']); nz/=np.abs(nz).max()
    y+=p['noise']*nz*np.exp(-tt/(p['ntau']/1000))*on
    return gain*y*env0
def click(p,seed,kind='press'):
    rng=np.random.default_rng(seed); p=dict(p); j=1+rng.normal(0,.012)
    for k in('cen','lo','hi','tf'):
        if k in p: p[k]*=j
    if kind=='release':
        for k in('cen','lo','hi','nlo','tf'):
            if k in p: p[k]*=p.get('rel_up',1.28)
        for k in('tau','ntau','tt'):
            if k in p: p[k]*=.72
        p['thock']=p.get('thock',0)*.45
    y=strike(rng,p,.0015)
    if p.get('second'):   # stem touches, then the cap settles
        y+=strike(rng,{**p,'thock':p.get('thock',0)*.5},.0015+p['second'][0]/1000*(1+rng.normal(0,.08)),p['second'][1])
    # tiny, dark early reflections: gives air without an audible room
    n=len(y); ir=np.zeros(n); d=rng.integers(int(.004*SR),int(.026*SR),14)
    ir[d]=rng.choice([-1,1],14)*np.exp(-d/SR/.011); wet=np.fft.irfft(np.fft.rfft(y,2*n)*np.fft.rfft(ir,2*n))[:n]
    y=y+p.get('air',.10)*filt(wet,250,3500)
    y=filt(y,p.get('hp',70),p['top'],2)
    y*=np.clip(1-(np.arange(n)/SR-.10)/.035,0,1)
    return y
def pressed(p,how):
    """The same switch pressed lightly or bottomed out: a light press is darker, rounder and shorter,
    a hard one has more thock and more contact. (how: 'soft' or 'hard')"""
    k=dict(soft=dict(cen=.86,hi=.74,top=.74,nhi=.76,noise=.50,atk=1.6,tau=.84,thock=.78,ntau=.9,air=.8),
           hard=dict(cen=1.05,hi=1.15,top=1.20,nhi=1.15,noise=1.45,atk=.82,tau=1.10,thock=1.28,tt=1.12,air=1.15))[how]
    return {n:v*k.get(n,1) if not isinstance(v,tuple) else v for n,v in p.items()}
def loud(y):  # A-weighted energy, for level matching
    f=np.fft.rfftfreq(8192,1/SR); Y=np.abs(np.fft.rfft(y[:8192],8192))**2; f2=f*f
    A=(12194**2*f2**2/((f2+20.6**2)*np.sqrt((f2+107.7**2)*(f2+737.9**2))*(f2+12194**2)+1e-9))*1.2589
    return np.sqrt((Y*A*A).sum())
P={
 # the thocky, creamy three
 'Butter':dict(atk=.42,cen=470,wid=.62,lo=230,hi=2300,tau=9.5,modes=22,thock=.25,tf=212,tt=13,noise=.11,nlo=600,nhi=2500,ntau=2.2,top=3500,air=.13,hp=95,rel_up=1.35),
 'Thock':dict(atk=.40,cen=340,wid=.70,lo=170,hi=2000,tau=11.5,modes=22,thock=.33,tf=176,tt=16,noise=.13,nlo=500,nhi=2300,ntau=2.4,top=3000,air=.15,hp=80,second=(6.0,.16),rel_up=1.4),
 'Marble':dict(atk=.32,cen=700,wid=.42,lo=360,hi=2500,tau=10,modes=16,thock=.22,tf=235,tt=12,noise=.09,nlo=1100,nhi=3300,ntau=1.4,top=4300,air=.11,hp=120,rel_up=1.3),
 # lighter and brighter
 'Velvet':dict(atk=.5,cen=640,wid=.85,lo=260,hi=3400,tau=7.5,thock=.17,tf=205,tt=11,noise=.20,nlo=900,nhi=3400,ntau=2.4,top=4600,hp=110),
 'Silk':dict(atk=.35,cen=1200,wid=.95,lo=380,hi=5400,tau=5.2,thock=.12,tf=260,tt=9,noise=.32,nlo=1600,nhi=5400,ntau=1.8,top=7200,air=.08,hp=130),
 'Pebble':dict(atk=.30,cen=860,wid=.5,lo=420,hi=3000,tau=8.5,modes=16,thock=.16,tf=290,tt=10,noise=.15,nlo=1500,nhi=4500,ntau=1.3,top=5800,hp=130),
 'Cedar':dict(atk=.30,cen=500,wid=1.05,lo=200,hi=3800,tau=9.5,thock=.24,tf=165,tt=15,noise=.27,nlo=800,nhi=4000,ntau=2.2,top=5200,second=(5.5,.24),air=.14,hp=100),
 'Satin':dict(atk=.22,cen=1700,wid=.8,lo=600,hi=6500,tau=3.4,thock=.10,tf=320,tt=7,noise=.34,nlo=2200,nhi=6500,ntau=1.0,top=8200,air=.06,rel_up=1.15,hp=150),
 'Cloud':dict(atk=1.0,cen=450,wid=.75,lo=220,hi=2200,tau=8.5,thock=.18,tf=190,tt=13,noise=.24,nlo=450,nhi=2000,ntau=4.5,top=2900,air=.16,hp=110),
}
def desc(y):
    S=np.abs(np.fft.rfft(y,65536))**2; f=np.fft.rfftfreq(65536,1/SR); e=np.cumsum(y*y)/np.sum(y*y); a=np.abs(y)
    b=[round(100*S[(f>=u)&(f<v)].sum()/S.sum()) for u,v in((0,200),(200,800),(800,2500),(2500,6000),(6000,24000))]
    return dict(cen=round((S*f).sum()/S.sum()),bands=b,peak_ms=round(a.argmax()/48,1),e90=round(np.argmax(e>.9)/48,1),crest=round(20*np.log10(a.max()/np.sqrt((y**2).mean())),1))

if __name__ == '__main__':
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'sounds', 'packs')
    shutil.rmtree(root, ignore_errors=True)
    N = 8
    for i, (name, p) in enumerate(P.items()):
        press = [click(p, 1000 * i + s) for s in range(N)]
        rel = [click(p, 1000 * i + 500 + s, 'release') for s in range(N)]
        rng = np.random.default_rng(i)
        press = [y / loud(y) * 10 ** (rng.normal(0, .5) / 20) for y in press]
        rel = [y / loud(y) * .62 * 10 ** (rng.normal(0, .5) / 20) for y in rel]
        g = .80 / max(np.abs(y).max() for y in press + rel)
        sets = [('', 'press', press), ('', 'release', rel)]
        for how, level, n, seed in (('soft', .58, 6, 200), ('hard', 1.16, 5, 300)):
            q = pressed(p, how)
            for kind, k, extra, count in (('press', 1.0, 0, n), ('release', .62, 50, n - 2)):
                ys = [click(q, 1000 * i + seed + extra + s, kind) for s in range(count)]
                ys = [y / loud(y) * k * level * 10 ** (rng.normal(0, .4) / 20) for y in ys]
                top = max(np.abs(y).max() for y in ys) * g
                sets.append((how + '_', kind, [y * min(1, .97 / top) for y in ys]))
        os.makedirs(os.path.join(root, name))
        for how, kind, ys in sets:
            for j, y in enumerate(ys, 1):
                end = min(len(y), int(np.nonzero(np.abs(y) > 1e-4 * np.abs(y).max())[0][-1]) + 48)
                d = (np.clip(y[:end] * g, -1, 1) * 32767).astype('<i2').tobytes()
                with wave.open(os.path.join(root, name, f'{how}{kind}_{j:02d}.wav'), 'wb') as w:
                    w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(d)
        print(f'{name:8}', *(f"{how or 'normal'} {desc(ys[0])['cen']} Hz" for how, kind, ys in sets if kind == 'press'))

"""Separate sensitivity check. No rows enter any of the 90 comparison cells."""
import ctypes as ct,random,shutil,time,csv,threading,sys,subprocess as sp
from pathlib import Path
from statistics import median
from audit import read,write,guard
from analyze import stats,bootstrap
from build import here,save
clock=time.perf_counter_ns
def main(root):
    m=guard(root)
    out=root/'memory-probe'
    out.mkdir(exist_ok=False)
    shutil.copy2(here/'memory_probe.py',root/'driver/memory_probe.py')
    for name in ('inputs.bin','expected.txt'):shutil.copy2(root/name,out/name)
    size=64*1024**2
    src=ct.create_string_buffer(size)
    dst=ct.create_string_buffer(size)
    ct.memset(src,51,size)
    ct.memset(dst,77,size)
    s,d=ct.addressof(src),ct.addressof(dst)
    # Same 32 KiB copy primitive. One auxiliary CPU thread, distinct allocations.
    copy=ct.CDLL(None).memmove
    copy.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_size_t]
    copy.restype=ct.c_void_p
    def traffic(mode,ready,stop,events):
        mask=0 if mode=='local' else size-1
        off=0
        events.append(clock())
        while not stop.is_set():
            for j in range(16):
                copy(d+off,s+off,32768)
                off=(off+32768)&mask
            events.append(clock())
            if len(events)==3:ready.set()
    rng=random.Random(12345)
    modes=['idle','local','stream']
    schedule={}
    with (out/'errors.log').open('w') as err:
        p=sp.Popen([m['binary'],str(out),'4','measure'],stdin=sp.PIPE,stdout=sp.PIPE,stderr=err,text=True,bufsize=1)
        assert p.stdout.readline().strip().startswith('READY 4 ')
        try:
            for trial in range(101):
                rng.shuffle(modes)
                for mode in modes:
                    events=[]
                    if mode!='idle':
                        ready,stop=threading.Event(),threading.Event()
                        th=threading.Thread(target=traffic,args=(mode,ready,stop,events),daemon=True)
                        th.start()
                        assert ready.wait(2.0)
                    time.sleep(.001)
                    seq=len(schedule)
                    start=clock()
                    print(f'detail 2048 64 {seq}',file=p.stdin,flush=True)
                    ack=p.stdout.readline().strip()
                    end=clock()
                    if mode!='idle':
                        stop.set()
                        th.join()
                    assert ack.startswith('OK '),ack
                    schedule[seq]=(mode,trial,start,end,events)
        finally:
            if p.poll() is None:print('stop',file=p.stdin,flush=True)
            assert p.wait()==0
    records=[]
    for r,t in zip(read(out/'spans-4.csv'),read(out/'trials-4.csv')):
        assert int(t['active'])==4 and t['submit']==t['dispatch']==t['wait']=='1' and t['accepted']=='2048'
        mode,trial,a,b,ev=schedule[int(r['trial'])]
        # Host-side round trip contains the Rust span. For any clock origin consistent
        # with that interval, [lo,hi] lies inside commit-return..wait-return.
        lo=b-(int(r['t7_ns'])-int(r['t3_ns']))
        hi=a+int(r['t4_ns'])-int(r['t0_ns'])
        traffic_in_wait=sum(lo<=x<=y<=hi for x,y in zip(ev,ev[1:]))*524288
        records.append(dict(mode=mode,rep=trial,sequence=r['trial'],gpu_ms=int(r['gpu'])/1e6,wait_ms=int(r['wait'])/1e6,
            verify_ms=int(r['verify'])/1e6,bracket_ns=max(0,hi-lo),min_copy_bytes_within_wait=traffic_in_wait,
            traffic_bytes=max(0,len(ev)-1)*524288,thread_span_ns=(ev[-1]-ev[0]) if ev else 0,
            largest_gap_ns=max((y-x for x,y in zip(ev,ev[1:])),default=0)))
    assert len(records)==303
    write(out/'probe-raw.csv',records)
    summary=[]
    for label in ('gpu_ms','wait_ms','verify_ms'):
        data={k:[r[label] for r in records if r['mode']==k and r['rep']>0] for k in modes}
        for k in ('idle','local','stream'):
            rs=[r for r in records if r['mode']==k and r['rep']>0]
            lo,hi=bootstrap(data[k],data['local'],335)
            summary.append(dict(stage=label,mode=k,count=len(rs),**stats(data[k]),
                delta_pct_vs_local=100*(median(data[k])/median(data['local'])-1),
                delta_pct_vs_idle=100*(median(data[k])/median(data['idle'])-1),
                delta_vs_local_lo_ms=lo,delta_vs_local_hi_ms=hi,
                wait_overlap_rounds=sum(r['min_copy_bytes_within_wait']>0 for r in rs),
                copy_in_wait_median_bytes=median(r['min_copy_bytes_within_wait'] for r in rs)))
    write(out/'probe-summary.csv',summary)
    save(out/'scope.json',dict(device='Apple M2',binary=m['binary_sha256'],W=4,T=64,N=2048,
        run='separate detail path, one warmup then 100 interleaved rounds per mode, same verification process, random seed 12345',
        modes='idle: no additional thread. local: one auxiliary host thread copies same 32 KiB between two regions repeatedly. stream: same thread rotates 32 KiB copies across two 64 MiB regions. Independent data, no GPU shared address races.',
        overlap='minimum whole 512 KiB blocks copied in conservative cross-process intersection of the host wait interval; host wait encloses GPU work and scheduling. No DRAM, cache or power counters. Not proof of bandwidth contention.'))
    print('Checked independent memory probe',len(records),'runs. First three summary rows',summary[:3])
    guard(root)
if __name__=='__main__':main(Path(sys.argv[1]).resolve())

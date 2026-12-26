"""Verify every matching signature against the unmodified CPU tree, outside measurement."""
from pathlib import Path
import csv,hashlib,json,sys,subprocess as sp,struct,tempfile
here=Path(__file__).resolve().parent
width={'22':1556,'23':1894,'25':2264}
def build(root,dest):
    common=['rustc','--edition=2024','-C','opt-level=2','-C','target-cpu=native','-L','dependency='+str(dest)]
    libs=[]
    for name in ('keccak256','lean_xmss'):
        out=dest/f'lib{name}.rlib'
        sp.run(common+['--crate-type=rlib','--crate-name',name,'--cfg','feature="std"',str(root/name/'src/lib.rs'),'-o',str(out)]+libs,check=True)
        libs+=['--extern',f'{name}={out}']
    sp.run(common+[str(here/'src/check.rs'),'-o',str(dest/'check')]+libs,check=True)
    return dest/'check'
def verify(v,kind,exe):
    path=here/'raw'/kind/v
    public={i:bytes.fromhex(pk[2:]) for i,c,pk,core in csv.reader((here/'meta'/v/'duties.csv').open())}
    batches={b['step']:bytes.fromhex(b['root'][2:]) for b in csv.DictReader((path/'batches.csv').open()) if b['backend']=='cpu'}
    num=(path/'signed.bin').stat().st_size//width[v]
    with (path/'signed.bin').open('rb') as sigs,(path/'traces.csv').open() as traces,sp.Popen([exe],stdin=sp.PIPE,stdout=sp.PIPE) as p:
        p.stdin.write(struct.pack('<I',num))
        count=0
        for r in csv.DictReader(traces):
            if r['backend']!='cpu':continue
            data=sigs.read(width[v])
            assert len(data)==width[v]
            p.stdin.write(struct.pack('<I',int(r['leaf']))+batches[r['step']]+public[r['index']]+data)
            count+=1
        p.stdin.close()
        assert sigs.read(1)==b'' and p.wait()==0 and int(p.stdout.read())==num==count
    return dict(series=kind,version=v,positive=num,wrong_root_rejected=num)
if __name__=='__main__':
    root=Path(sys.argv[1]) if len(sys.argv)>1 else here.parent.parent
    rows=[]
    for v in width:
        with tempfile.TemporaryDirectory() as temp:
            src=root/('leanVM_0.'+v+'.0')/'crates'
            exe=build(src,Path(temp))
            for k in sys.argv[2:] or ('main','full'):
                r=verify(v,k,exe)
                rows.append(r)
                print(r,flush=True)
    (here/'oracle_results.json').write_text(json.dumps(rows,indent=2))

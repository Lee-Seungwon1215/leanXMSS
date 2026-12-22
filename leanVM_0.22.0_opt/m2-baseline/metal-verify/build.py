from pathlib import Path
import os,sys,subprocess as sp,shutil,json,hashlib,csv,itertools
here=Path(__file__).resolve().parent
repo=here.parents[1] if here.name=='metal-verify' else Path(json.loads((here.parent/'manifest.json').read_text())['project'])
base=repo.parent
prior=base/'metal-hybrid-20261212-1625'
ref=base/'REF_code/wots_leaf_hash__Merkle Authentication Path'
head='9d84a9bf3f07f812c6ad7b7126787defa8db61f4'
input_sha='19ab10b94f0c2d4e67b8c55887121fc7fdf91a4fbd2ca5fc05b9b09571b88e23'
N=(128,256,512,1024,2048)
W=(1,4,8)
T=(32,64,128,256,512)
V=('A','B','C','D','E','F2','F3','F4')
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(p,v):p.write_text(json.dumps(v,indent=2,ensure_ascii=False)+'\n')
def read(p):
    with p.open(encoding='utf-8-sig') as f:return list(csv.DictReader(f))
def write(p,rows):
    rows=list(rows)
    if not rows:return
    with p.open('w',newline='') as f:
        o=csv.DictWriter(f,fieldnames=list(rows[0]));o.writeheader();o.writerows(rows)
def cmd(c,cwd=repo,env=None):return sp.check_output(c,cwd=cwd,text=True,env=env).strip()
def configs():
    for n,w,v in itertools.product(N,W,V):
        for t in itertools.product(*[T if ok else (0,) for ok in (v!='A',v in ('C','D'),v=='D',v in ('E','F2','F3','F4'))]):
            yield (n,w,v,*t,'base')
keys='n w variant tc tl tm tf tuning'.split()
def fields(c):return dict(zip(keys,c))
def old():
    files=[repo/'Cargo.lock',repo/'Cargo.toml',repo/'scripts/tier-rustc',prior/'SHA256SUMS']
    for name in ['lean_xmss','keccak256','experimental_prover/parallel','metal-runtime','allocator']:
        files+=list((repo/'crates'/name).rglob('*'))
    for d in [ref,repo/'m2-baseline/metal-hybrid',repo/'m2-baseline/metal-chains']:
        files+=[p for p in d.rglob('*') if '.git' not in p.parts and 'target' not in p.parts]
    for d in [prior,prior/'full-participation',base/'metal-chain-ends-20261212-1211/confirmation',base/'metal-wots-20261210-152324',base/'metal-least-trial-20261211-172506']:
        files+=[p for p in d.iterdir() if p.suffix in ['.bin','.txt','.csv','.json','.log']]
    return {str(p.relative_to(base)):sha(p) for p in files if p.is_file() and '__pycache__' not in p.parts}
def env_for(out):
    prev=json.loads((prior/'manifest.json').read_text())
    env=dict(prev['env'],CARGO_TARGET_DIR=str(out/'build'))
    full=dict(os.environ,**env)
    full['PATH']=env['CARGO_HOME']+'/bin:'+full['PATH']
    assert cmd(['rustc','-Vv'],env=full)==prev['rustc']
    return env,full
def verify(out):
    m=json.loads((out/'manifest.json').read_text())
    assert cmd(['git','rev-parse','HEAD'])==head==m['head']
    assert sha(m['binary'])==m['binary_sha256'] and sha(out/'inputs.bin')==input_sha
    assert all(sha(out/'src'/p)==s for p,s in m['sources'].items())
    assert old()==json.loads((out/'original-sha.json').read_text())
    return m
def replace(f,old,new):
    s=f.read_text()
    assert s.count(old)==1,(f,old)
    f.write_text(s.replace(old,new))
def build(out):
    out.mkdir(parents=True,exist_ok=True)
    assert not (out/'started').exists()
    assert cmd(['git','rev-parse','HEAD'])==head
    prev=json.loads((prior/'manifest.json').read_text())
    assert prev['head']==head and all(sha(prior/'src'/p)==s for p,s in prev['source_sha256'].items())
    assert prev['inputs_sha256']==sha(prior/'inputs.bin')==sha(prior/'full-participation/inputs.bin')==input_sha
    assert (prior/'expected.txt').read_bytes()==(prior/'full-participation/expected.txt').read_bytes()
    if not (out/'original-sha.json').exists():
        save(out/'original-sha.json',old())
        for name in ('CU-XMSS','CUSPX'):
            assert not cmd(['git','status','--short'],ref/name)
        save(out/'reference-heads.json',{name:cmd(['git','rev-parse','HEAD'],ref/name) for name in ('CU-XMSS','CUSPX')})
    assert old()==json.loads((out/'original-sha.json').read_text())
    for name in ['inputs.bin','expected.txt']:shutil.copy2(prior/name,out/name)
    src=out/'src'
    shutil.copytree(prior/'src',src,dirs_exist_ok=True)
    lib=src/'crates/lean_xmss/src'
    for path in ['scheme.rs','tree.rs','lib.rs','hash.rs','wots.rs','metal_wots.rs','metal_trial.rs','metal_wots/wots.metal','metal_chains/chains.metal']:
        assert sha(lib/path)==sha(repo/'crates/lean_xmss/src'/path)
    h=lib/'metal_chains/hybrid.rs'
    with h.open('a') as f:f.write('\n#[cfg(feature="metal-verify")]\n#[doc(hidden)]\npub mod post;\n')
    mod=h.parent/'hybrid'
    mod.mkdir(exist_ok=True)
    shutil.copy2(here/'post.rs',mod/'post.rs')
    from shader import generate
    (mod/'verify.metal').write_text(generate(lib))
    replace(lib.parent/'Cargo.toml','[features]','[features]\nmetal-verify = ["metal-chains"]')
    b=src/'m2-baseline/metal-hybrid'
    replace(b/'Cargo.toml','m2-hybrid','m2-verify')
    replace(b/'Cargo.toml','"metal-chains"','"metal-verify"')
    replace(src/'Cargo.lock','name = "m2-hybrid"','name = "m2-verify"')
    p=b/'src/main.rs'
    s=p.read_text()
    p.write_text(s[:s.index('fn check_counts')].replace('Ends, Input','Input').replace('Scratch, Stamps, Switch','Scratch, Switch').replace('const TS: [usize; 6] = [0, 64, 32, 128, 256, 512];','')+(here/'main.rs').read_text())
    pp=src/'crates/experimental_prover/parallel/src/observation.rs'
    replace(pp,'STAGES: usize = 6','STAGES: usize = 8')
    replace(pp,'"leaf", "path"]','"leaf", "path", "auth_pack", "compare"]')
    env,full=env_for(out)
    cargo=['cargo','build','--release','--locked','--offline','-j4','--manifest-path',str(src/'Cargo.toml'),'-p','m2-verify']
    sp.run(cargo,env=full,cwd=repo,check=True)
    binary=out/'build/release/m2-verify'
    save(out/'manifest.json',dict(head=head,project=str(repo),base=str(prior),binary=str(binary),binary_sha256=sha(binary),
        rustc=prev['rustc'],env=env,build=cargo,platform=cmd(['sw_vers']),release=prev['release'],allocator=prev['allocator'],
        input_sha256=input_sha,expected=prev['expected_keccak'],key=prev['key'],row_offset=11,
        sources={str(p.relative_to(src)):sha(p) for p in src.rglob('*') if p.is_file()}))
    write(out/'requested.csv',map(fields,configs()))
    shutil.copytree(here,out/'driver',dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__'))
    print('Verified',cmd(['file',str(binary)]),sha(binary),len(list(configs())))
if __name__=='__main__':build(Path(sys.argv[1]).resolve())

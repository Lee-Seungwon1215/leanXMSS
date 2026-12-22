"""Build only the opt-in benchmark snapshot. Never edits an existing crate or measurement."""
from pathlib import Path
import subprocess as sp, shutil, os, json, hashlib, sys
here=Path(__file__).resolve().parent
repo=Path(os.environ.get('LEAN_HYBRID_REPO',here.parents[1]))
if (here.parent/'manifest.json').is_file() and here.name=='driver':
    repo=Path(json.loads((here.parent/'manifest.json').read_text())['project'])
old=repo.parent/'metal-chain-ends-20261212-1211'
prev=old/'confirmation'
head='9d84a9bf3f07f812c6ad7b7126787defa8db61f4'
exe='m2-hybrid'
def sha(f): return hashlib.sha256(Path(f).read_bytes()).hexdigest()
def save(f,data): f.write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n')
def run(cmd,env=None): return sp.check_output(cmd,cwd=repo,env=env,text=True).strip()
def snapshot():
    before=json.loads((prev/'manifest.json').read_text())
    check={k:sha(repo/k) for k in before['source_sha256']}
    changed=[k for k in check if check[k]!=before['source_sha256'][k]]
    if changed: print('different from previous manifest:',changed)
    for base in [repo/'crates/experimental_prover/parallel',repo/'crates/allocator',repo/'m2-baseline/metal-chains']:
        for p in base.rglob('*'):
            if p.is_file() and p.suffix in ('.py','.toml','.rs'): check[str(p.relative_to(repo))]=sha(p)
    for p in [repo/'m2-baseline/main.rs',repo/'Cargo.toml',repo/'Cargo.lock',old/'inputs.bin',prev/'inputs.bin',
              *old.glob('*.csv'),*prev.glob('*.csv'),*prev.glob('*.json'),*old.glob('*.json')]:
        check[str(p)]=sha(p)
    return check,changed

def replace(p,src,to):
    s=p.read_text()
    assert s.count(src)==1,(p,src,s.count(src))
    p.write_text(s.replace(src,to))

def build(out):
    out.mkdir(parents=True,exist_ok=True)
    assert not (out/'started').exists(), 'use a new output for a new build'
    src=out/'src'
    before=json.loads((prev/'manifest.json').read_text())
    assert run(['git','rev-parse','HEAD'])==head==before['head']
    check,changed=snapshot()
    orig=out/'original-sha256.json'
    if orig.exists(): assert check==json.loads(orig.read_text())
    else: save(orig,check)
    assert sha(old/'inputs.bin')==sha(prev/'inputs.bin')==before['input_sha256']
    b=(prev/'inputs.bin').read_bytes()
    assert len(b)==2059*1620
    keys=set()
    for i in range(2048):
        vote=(Path(before['cache'])/f'vote-{i}.bin').read_bytes()
        start=(11+i)*1620
        assert len(vote)==1588 and vote[32:36]==bytes(4)
        assert b[start:start+1620]==vote[:32]+bytes(5*x+1 for x in range(32))+vote[32:]
        keys.add(vote[:32])
    assert len(keys)==2048
    for name in ['inputs.bin','expected.txt']: shutil.copy2(prev/name,out/name)
    assert (out/'expected.txt').read_text().splitlines()==before['expected_keccak']
    print('Verified HEAD, both inputs.bin, cache and 2048 distinct keys',sha(out/'inputs.bin'),flush=True)
    crates=['lean_xmss','experimental_prover/parallel','metal-runtime','allocator','keccak256']
    members=['crates/'+d for d in crates]+['m2-baseline/metal-hybrid']
    for member in members[:-1]:
        shutil.copytree(repo/member,src/member,dirs_exist_ok=True,ignore=shutil.ignore_patterns('target','.git','benches'))
    cmdir=src/members[-1]
    (cmdir/'src').mkdir(parents=True,exist_ok=True)
    root=(repo/'Cargo.toml').read_text()
    (src/'Cargo.toml').write_text('[workspace]\nmembers='+json.dumps(members)+'\nresolver="3"\n\n'+
        root[root.index('[workspace.package]'):root.index('[workspace.dependencies]')]+
        '[workspace.dependencies]\nkeccak256={path="crates/keccak256"}\n'+
        '\n'.join(s for s in root.splitlines() if s.startswith(('rand =','libc =','tikv-jemallocator =','tracing =')))+
        '\n[profile.release]\nlto="thin"\ncodegen-units=1\n')
    k=src/'crates/keccak256/Cargo.toml'
    k.write_text(k.read_text().split('[dev-dependencies]')[0])
    lib=src/'crates/lean_xmss/src'
    replace(lib.parent/'Cargo.toml','[dependencies]','[dependencies]\nparallel = { package="experimental_parallel", path="../experimental_prover/parallel", optional=true }')
    replace(lib.parent/'Cargo.toml','metal-chains = ["std",','metal-chains = ["std","dep:parallel",')
    driver=repo/'m2-baseline/metal-chains'
    (cmdir/'Cargo.toml').write_text((driver/'Cargo.toml').read_text().split('[profile.release]')[0].replace('m2-chain-measure',exe).replace('[workspace]','')+
        'parallel={package="experimental_parallel",path="../../crates/experimental_prover/parallel"}\nmetal-runtime={path="../../crates/metal-runtime",features=["metal"]}\n[lints]\nworkspace=true\n')
    shutil.copy2(repo/'Cargo.lock',src/'Cargo.lock')
    pl=src/'crates/experimental_prover/parallel/src/lib.rs'
    replace(pl,'    let _task = InTask::enter();','    let _task = InTask::enter();\n    let f = |a, b| observation::claim(a, b, &f);')
    with pl.open('a') as f: f.write('\npub mod observation;\n')
    shutil.copy2(here/'observation.rs',pl.parent/'observation.rs')
    rt=src/'crates/metal-runtime/src/lib.rs'
    for marker,hook in [('encoder.dispatchThreads_threadsPerThreadgroup(pass.grid, pass.group);','dispatch'),('command.commit();','commit'),('command.waitUntilCompleted();','wait')]:
        replace(rt,marker,marker+'\n        counters::'+hook+'();')
    with rt.open('a') as f: f.write('\npub mod counters;\n')
    shutil.copy2(here/'counters.rs',rt.parent/'counters.rs')
    mc=lib/'metal_chains.rs'
    # Share the exact original kernel encoding and submit routine with the parallel path.
    s=mc.read_text()
    a=s.index('        if threads != 0 {')
    z=s.index('        // SAFETY: every row was initialized',a)
    body=s[a:z].replace('rows: inputs.len(),','rows,')
    s=s[:a]+'        self.dispatch_batch(threads, inputs.len())?;\n'+s[z:]+ '\nimpl Context {\n    fn dispatch_batch(&self, threads: usize, rows: usize) -> Result<(),String> {\n'+body+'        Ok(())\n    }\n}\npub mod hybrid;\n'
    mc.write_text(s)
    from serial import instrument
    (lib/'metal_chains/hybrid.rs').write_text((here/'hybrid.rs').read_text()+instrument(s))
    helpers=(driver/'src/main.rs').read_text()
    (cmdir/'src/main.rs').write_text((here/'main.rs').read_text().replace('// FIXTURE_HELPERS',helpers[helpers.index('fn votes('):helpers.index('fn select(')]))
    env=before['env'].copy()
    env['CARGO_TARGET_DIR']=str(out/'build')
    full=dict(os.environ,**env)
    full['PATH']=env['CARGO_HOME']+'/bin:'+full['PATH']
    assert run(['rustc','-Vv'],full)==before['rustc']
    cargo=['cargo','build','--offline','--release','-j4','--manifest-path',str(src/'Cargo.toml'),'-p',exe]
    sp.run(cargo,env=full,cwd=repo,check=True)
    binary=out/'build/release'/exe
    print(run(['file',str(binary)]))
    for p in ('metal_chains/chains.metal','metal_wots/wots.metal','wots.rs','scheme.rs','hash.rs','tree.rs'):
        assert sha(lib/p)==sha(repo/'crates/lean_xmss/src'/p)
    assert set((driver/'Cargo.lock').read_text().split('checksum = "')[i].split('"')[0] for i in range(1,(driver/'Cargo.lock').read_text().count('checksum = "')+1)) <= set(s.split('"')[0] for s in (src/'Cargo.lock').read_text().split('checksum = "')[1:])
    save(out/'manifest.json',dict(head=head,project=str(repo),previous=str(prev),previous_source_changes=changed,
        inputs_sha256=sha(out/'inputs.bin'),cache=before['cache'],expected_keccak=before['expected_keccak'][-5:],
        keys=2048,first_row=11,key=before['key'],leaf=0,message_hex=b[11*1620+32:11*1620+64].hex(),
        env=env,build=cargo,binary=str(binary),binary_sha256=sha(binary),allocator='allocator::Jemalloc',
        release={'lto':'thin','codegen-units':1},rustc=before['rustc'],platform=run(['sw_vers']),
        original_snapshot=str(orig),source_sha256={str(p.relative_to(src)):sha(p) for p in src.rglob('*') if p.is_file()}))
    (out/'git-status.txt').write_text(run(['git','status','--short'])+'\n')
    shutil.copytree(here,out/'driver',dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__'))
if __name__=='__main__': build(Path(sys.argv[1]).resolve())

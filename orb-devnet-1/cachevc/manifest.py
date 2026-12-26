"""Check/hash local benchmark sources. Paths in manifests are relative to their version."""
from pathlib import Path
import difflib, hashlib, json, sys
base=Path(__file__).resolve().parent
root=base.parent
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def check(src,create):
    sources=json.loads((base/'meta/sources.json').read_text())
    out={}
    for key,d in sources.items():
        if key.startswith('leanVM_'):
            for name,h in d['sha256'].items():
                p=src/key/name
                assert digest(p)==h,p
    for v in ('22','23','25'):
        old=src/f'leanVM_0.{v}.0_opt'
        now=base/f'lean{v}'
        files=['crypto/xmss/src/lib.rs','validator_client/signing_method/src/pq.rs','validator_client/lighthouse_validator_store/src/izar.rs','validator_client/lighthouse_validator_store/src/izar_tests.rs']
        meta={'lighthouse':{p:digest(root/f'cb{v}'/p) for p in files},'lean':{}}
        patch=''
        for p in sorted((now/'crates').rglob('*')):
            if not p.is_file():continue
            rel=p.relative_to(now)
            assert (old/rel).exists()
            if p.read_bytes()!=(old/rel).read_bytes():
                assert str(rel) in {'crates/lean_xmss/src/'+s+'.rs' for s in ('lib','tree','scheme')}
                patch+=''.join(difflib.unified_diff((old/rel).read_text().splitlines(True),p.read_text().splitlines(True),'a/'+str(rel),'b/'+str(rel)))
                meta['lean'][str(rel)]=digest(p)
        assert len(meta['lean'])==3
        out[v]=meta
        dest=base/'patches'/f'leanVM_0.{v}.0_opt.patch'
        if create:
            dest.parent.mkdir(exist_ok=True)
            dest.write_text(patch)
        else:assert dest.read_text()==patch
    file=base/'meta/instrumented.json'
    if create:
        file.write_text(json.dumps(out,indent=2)+'\n')
        (base/'meta/binaries.json').write_text(json.dumps({v:digest(base/'bin'/f'vc{v}') for v in out},indent=2)+'\n')
    else:assert out==json.loads(file.read_text())
    print('Original source inventory, isolated leanXMSS changes and Lighthouse instrumentation verified.')
if __name__=='__main__': check(Path(sys.argv[1]).resolve() if len(sys.argv)>1 else root.parent,'--record' in sys.argv)

"""Hash portable instrumentation, source inputs and the local executable separately."""
from pathlib import Path
import hashlib, json,sys
here=Path(__file__).resolve().parent
orb=here.parent
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def inputs(v):
    return {name:digest(orb/f'mb{v}'/name) for name in ('crypto/xmss/src/lib.rs','validator_client/signing_method/src/pq.rs',
      'validator_client/lighthouse_validator_store/src/izar.rs','validator_client/lighthouse_validator_store/src/izar_tests.rs')}
if __name__=='__main__':
    if len(sys.argv)==1:
        meta=json.loads((here/'meta/build.json').read_text())
        for v in ('22','23','25'):assert inputs(v)==meta[v]['instrumented']
        print('Verified all twelve instrumented Rust sources.')
    else:
        lean=Path(sys.argv[2]) if len(sys.argv)>2 else orb.parent
        reference=json.loads(Path(sys.argv[1]).read_text())
        meta={}
        for v in ('22','23','25'):
            meta[v]={'instrumented':inputs(v),'binary':digest(here/'bin'/('vc'+v))}
        for name,info in reference.items():
            if name.startswith('leanVM_'):
                assert all(digest(lean/name/p)==h for p,h in info['sha256'].items())
        (here/'meta/build.json').write_text(json.dumps(meta,indent=2))

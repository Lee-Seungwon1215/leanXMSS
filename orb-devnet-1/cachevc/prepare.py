"""Make disposable Lighthouse + leanVM working copies using the earlier orb-devnet-1 setup."""
from pathlib import Path
import shutil,subprocess as sp,sys,re
here=Path(__file__).resolve().parent
orb=here.parent
lean=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else orb.parent
for v in ('25','22','23'):
    old=orb/('lh'+v)
    target=orb/('cb'+v)
    tree=here/('lean'+v)
    if not tree.exists():
        origin=lean/('leanVM_0.'+v+'.0_opt')
        (tree/'crates').mkdir(parents=True)
        shutil.copyfile(origin/'Cargo.toml',tree/'Cargo.toml')
        for crate in ('keccak256','lean_xmss','metal-runtime'):
            shutil.copytree(origin/'crates'/crate,tree/'crates'/crate)
    assert not target.exists()
    sp.run(['git','-c','advice.detachedHead=false','clone','-q','--shared',str(orb/'lighthouse'),str(target)],check=True)
    changes=sp.check_output(['git','-C',str(old),'diff','HEAD','--name-only'],text=True).splitlines()
    assert 'Cargo.lock' in changes and 'crypto/xmss/src/lib.rs' in changes
    for path in changes:shutil.copyfile(old/path,target/path)
    p=target/'Cargo.toml'
    s,n=re.subn('(?m)^lean_xmss = [^\\n]+$', 'lean_xmss = { path = "../cachevc/lean'+v+'/crates/lean_xmss" }',p.read_text())
    assert n==1
    p.write_text(s)

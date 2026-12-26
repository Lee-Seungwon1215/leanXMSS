"""Check that the generated Rust sources match a fresh scripted injection."""
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess as sp
import shutil, sys, os
base=Path(__file__).resolve().parent
os.chdir(base)
for v in ['22','23','25']:
    root=base/('lh'+v)
    changed=set(sp.check_output(['git','diff','--name-only','HEAD'],cwd=root).decode().splitlines())-{'Cargo.lock'}
    with TemporaryDirectory(dir=base) as folder:
        d=Path(folder)
        for item in changed:
            path=d/item
            path.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(base/'lighthouse'/item,path)
        for a in [['lh-adapt/adapt.py',folder,v,'dual'],['lh-bench/inject.py',folder],['net/install.py',folder],['link/inject.py',folder],['link/metal.py',folder]]:
            sp.run([sys.executable,'-B',*a],check=True,stdout=sp.DEVNULL)
        discrepancies=[p for p in changed if (d/p).read_bytes() != (root/p).read_bytes()]
        assert not discrepancies,discrepancies
        print(v, len(changed), 'generated source and manifest changes match')

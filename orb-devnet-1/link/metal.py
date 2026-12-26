"""Isolated dependency shim for rustc E0275 with serde and objc2 0.6.5."""
import sys, shutil
from pathlib import Path
base = Path(__file__).resolve().parent.parent
clone = base/'tools'/'objc2'
if not clone.exists():
    src = next((base/'cargo/registry/src').glob('*/objc2-0.6.5'))
    shutil.copytree(src, clone)
p = clone/'src/rc/retained_traits.rs'
s = p.read_text()
needle = "impl<'a, T: ?Sized> IntoIterator for &'a Retained<T>"
assert s.count(needle) == 1
if '#[cfg(any())]\n'+needle not in s:
    p.write_text(s.replace(needle, '#[cfg(any())]\n'+needle))
repo=Path(sys.argv[1])
p=repo/'Cargo.toml'
s=p.read_text()
if '../tools/objc2' not in s:
    p.write_text(s.replace('[patch.crates-io]', '[patch.crates-io]\nobjc2 = { path = "../tools/objc2" }'))
p=repo/'crypto/xmss/Cargo.toml'
p.write_text(p.read_text().replace('"lean_xmss/metal-timings"]','"lean_xmss/metal-timings", "lean_xmss/metal-verify"]'))

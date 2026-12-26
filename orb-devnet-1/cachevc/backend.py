#!/usr/bin/env python3
"""Add a per-key, per-backend lower Merkle cache to the three disposable copies.

Run after prepare.py. No original checkout, public key, signature format,
on-disk cache, randomizer search implementation or Metal shader is changed.
"""
from pathlib import Path
from textwrap import indent

HERE = Path(__file__).resolve().parent
MARKER = "// cachevc: in-memory subtree cache"
API = '''#[cfg(feature = "std")]
pub use tree::{cache_select, cache_status};
'''

SLOTS = '''// cachevc: in-memory subtree cache
#[cfg(feature = "std")]
use std::sync::{Arc, Mutex};

#[cfg(feature = "std")]
thread_local! {
    static MODE: std::cell::Cell<u8> = const { std::cell::Cell::new(0) };
    static STATUS: std::cell::Cell<u8> = const { std::cell::Cell::new(0) };
}

/// Select the signing thread's cache slot. 0 disables caching, 1/2 select
/// CPU/GPU, 3/4 clear that slot on each lookup. The backend is set separately.
#[cfg(feature = "std")]
pub fn cache_select(mode: u8) {
    assert!(mode <= 4, "unknown subtree cache mode");
    MODE.set(mode);
    STATUS.set(0);
}

/// Result of the most recent signing lookup on this thread: 0 off, 1 miss, 2 hit.
#[cfg(feature = "std")]
pub fn cache_status() -> u8 {
    STATUS.get()
}

// The key owns both slots. No seed, PRF state, chain starts or signatures
// enter this cache. An immutable snapshot pins a hit across WOTS signing.
#[cfg(feature = "std")]
pub(crate) struct LowerBlock {
    index: u32,
    levels: Vec<Vec<Digest>>,
}

#[cfg(feature = "std")]
type Slot = Mutex<Option<Arc<LowerBlock>>>;

#[cfg(feature = "std")]
pub(crate) enum Lookup<'a> {
    Off,
    Miss(&'a Slot),
    Hit(Arc<LowerBlock>),
}

'''

LOOKUP = '''    // Never hold a slot lock over GPU submission, signing or hashing.
    pub(crate) fn lookup(&self, leaf: LeafIndex) -> Lookup<'_> {
        let mode = MODE.get();
        if mode == 0 {
            STATUS.set(0);
            return Lookup::Off;
        }
        let slot = &self.lower_cache[usize::from((mode - 1) % 2)];
        let mut current = slot.lock().expect("subtree cache lock");
        if mode >= 3 {
            *current = None;
        }
        if let Some(block) = current.as_ref().filter(|b| b.index == above(leaf, CACHED_LEVEL)) {
            STATUS.set(2);
            return Lookup::Hit(Arc::clone(block));
        }
        STATUS.set(1);
        Lookup::Miss(slot)
    }

'''

PUBLISH = '''        let path = collect_path(&lower);
        if let Lookup::Miss(slot) = lookup {
            // A pruned key may start after block zero, or span partial blocks.
            let index = above(leaf, CACHED_LEVEL);
            let offset = (index - above(*self.leaves.start(), CACHED_LEVEL)) as usize;
            let mut lower = lower;
            let top = lower.pop().expect("missing subtree root");
            assert!(top.as_slice() == [self.upper[0][offset]], "subtree root mismatch");
            debug_assert_eq!(lower.len(), CACHED_LEVEL);
            let block = Arc::new(LowerBlock { index, levels: lower });
            *slot.lock().expect("subtree cache lock") = Some(block);
        }
        path
'''


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"expected one source anchor {old!r}, got {text.count(old)}")
    return text.replace(old, new, 1)


def transform(tree, scheme, lib, version):
    seed_type, seed = ("SchemeSeed", "&seed") if version == "22" else ("SecretKey", "seed")
    lib = replace(lib, "mod tree;\n", "mod tree;\n" + API)
    tree = replace(tree, "/// A key's tree over", SLOTS + "/// A key's tree over")
    tree = replace(tree, "    upper: Vec<Vec<Digest>>,\n",
                   "    upper: Vec<Vec<Digest>>,\n    lower_cache: [Slot; 2],\n")
    tree = replace(tree, "Self { leaves, upper }",
                   "Self { leaves, upper, lower_cache: Default::default() }")
    tree = replace(tree, "    /// The path of `leaf`", LOOKUP + "    /// The path of `leaf`")
    tree = replace(tree, f"    pub(crate) fn path(&self, pp: &PublicParam, seed: &{seed_type}, leaf: LeafIndex)",
                   f"""    pub(crate) fn path(
        &self,
        pp: &PublicParam,
        seed: &{seed_type},
        leaf: LeafIndex,
        lookup: &Lookup<'_>,
    )""")
    # Reuse the exact original sibling selection (including surrogate nodes)
    # on hits, misses and the original path. Keep the version's leaf builder.
    begin = tree.index("        let under = subtree_leaves(&self.leaves, leaf);\n")
    split = tree.index("\n", begin) + 1
    path = tree.index("        core::array::from_fn(|level| {", split)
    end = tree.index("\n    }\n", path)
    collect = tree[path:end].replace("        core::array::from_fn", "            core::array::from_fn")
    collect = collect.split("\n", 1)
    tree = (tree[:split] + """        let collect_path = |lower: &[Vec<Digest>]| {
""" + collect[0] + "\n" + indent(collect[1], "    ") + """
        };
        if let Lookup::Hit(block) = lookup {
            return collect_path(&block.levels);
        }
""" + tree[split:path] + PUBLISH + tree[end+1:])
    scheme = replace(scheme, "    let sign_one = || {",
                     "    let lookup = sk.tree.lookup(leaf_index);\n    let sign_one = || {")
    scheme = replace(scheme, f"sk.tree.path(pp, {seed}, leaf_index)",
                     f"sk.tree.path(pp, {seed}, leaf_index, &lookup)")
    if version != "22":
        scheme = replace(scheme, "sk.tree.path(pp, &seed, 6)", "sk.tree.path(pp, &seed, 6, &Lookup::Off)")
    anchor = "        let under = crate::tree::subtree_leaves(&sk.tree.leaves, leaf_index);"
    scheme = replace(scheme, anchor, """        // A hit needs only the original Metal trial search. Do not stage
        // a WOTS bundle, which would have no consumer on this path.
        if matches!(&lookup, Lookup::Hit(_)) {
            return sign_one();
        }
""" + anchor)
    return tree, scheme, lib


def main():
    writes = []
    for version in ("22", "23", "25"):
        src = HERE / f"lean{version}" / "crates/lean_xmss/src"
        files = [src / f"{name}.rs" for name in ("tree", "scheme", "lib")]
        if any(not f.resolve().is_relative_to(HERE) or f.stat().st_nlink != 1 for f in files):
            raise ValueError(f"expected isolated, unlinked files in {src}")
        tree, scheme, lib = [f.read_text() for f in files]
        if MARKER in tree:
            if API not in lib or "let lookup = sk.tree.lookup(leaf_index);" not in scheme or PUBLISH not in tree:
                raise ValueError(f"incomplete patch in {src}")
            print(f"0.{version} already patched")
            continue
        output = transform(tree, scheme, lib, version)
        writes.extend(zip(files, output))
    for path, data in writes:
        path.write_text(data)
        print(path.relative_to(HERE))


if __name__ == "__main__":
    main()

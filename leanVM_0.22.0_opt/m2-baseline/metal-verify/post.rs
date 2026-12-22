//! Verification experiment only. The old CPU and GPU paths remain selectable.
use super::*;
use std::{collections::HashMap, time::Instant};
const MSL: &str = include_str!("verify.metal");
const CAP: usize = 2048;
const _: () = assert!(crate::LOG_LIFETIME == 32 && crate::VERIFY_PERMUTATIONS == 100 && keccak256::RATE == 136);
type Path = [Digest; 32];
#[derive(Default)]
pub struct Stats {
    // Disjoint host spans: pre, pack, classify, path pack, encode, wait,
    // read, leaf, path, compare+assemble. Device intervals always separate.
    pub host: [usize; 10],
    pub gpu: u64,
    pub isolated: [u64; 4],
    pub jobs: usize,
}
pub struct Pool {
    pipelines: HashMap<&'static str, Arc<Kernel>>,
    auth: Buffer,
    leaves: Buffer,
    roots: Buffer,
    debug: Buffer,
    layout: Buffer,
    pub init: Vec<String>,
}
pub struct Plan {
    pub v: String,
    pub layout: usize,
    pub t: [usize; 4],
    pub tune: String,
    chain: Arc<Kernel>,
    leaf: Arc<Kernel>,
    path: Arc<Kernel>,
    fused: Option<Arc<Kernel>>,
    debug: Option<Arc<Kernel>>,
}
impl Plan {
    pub fn passes(&self) -> usize {
        match self.v.as_str() {
            "A" => 0,
            "B" => 1,
            "D" => 3,
            _ => 2,
        }
    }
    pub fn label(&self) -> String {
        let [c, l, m, f] = self.t;
        format!("{},{c},{l},{m},{f},{}", self.v, self.tune)
    }
}
fn choice(t: &str) -> (&'static str, &'static str) {
    match t {
        "base" => ("orig", "base"),
        "fixed" => ("base", "base"),
        "part" => ("part", "base"),
        "full" => ("full", "base"),
        "r4" => ("r4", "base"),
        "r24" => ("r24", "base"),
        "p4" => ("orig", "part"),
        "p32" => ("orig", "full"),
        "mask" => ("orig", "mask"),
        "fixedmask" => ("base", "mask"),
        "fullmask" => ("full", "mask"),
        _ => panic!("bad tune {t}"),
    }
}
impl Pool {
    pub fn new() -> Result<Self, String> {
        let rt = MetalRuntime::global()?;
        let mut pipelines = HashMap::new();
        let mut init = vec![];
        for name in std::iter::once("verify_indexed").chain(
            MSL.lines()
                .filter_map(|s| s.strip_prefix("kernel void "))
                .map(|s| s.split('(').next().unwrap()),
        ) {
            let t = Instant::now();
            let p = rt.load_kernel(if name == "verify_indexed" { SOURCE } else { MSL }, name)?;
            init.push(format!(
                "{name},{},{},{}",
                p.thread_execution_width(),
                p.max_threads_per_group(),
                t.elapsed().as_nanos()
            ));
            pipelines.insert(name, p);
        }
        Ok(Self {
            pipelines,
            auth: rt.shared_buffer(CAP * 512)?,
            leaves: rt.shared_buffer(CAP * 16)?,
            roots: rt.shared_buffer(CAP * 16)?,
            debug: rt.shared_buffer(CAP * 33 * 16)?,
            layout: rt.shared_buffer(4)?,
            init,
        })
    }
    pub fn plan(&self, v: &str, t: [usize; 4], tune: &str) -> Plan {
        let (l, m) = choice(tune);
        let layout = match v {
            "F2" => 2,
            "F3" => 3,
            "F4" => 4,
            "A" | "B" | "C" | "D" | "E" => 1,
            _ => panic!("bad implementation"),
        };
        let kernel = |name: &str| self.pipelines[name].clone();
        let chain = kernel(if layout % 2 == 0 {
            "chain_column"
        } else {
            "verify_indexed"
        });
        let leaf = kernel(&format!("leaf_only_{l}"));
        let path = kernel(&format!("path_only_{m}"));
        let fused = (t[3] > 0).then(|| kernel(&format!("fused_{layout}_{l}_{m}")));
        let debug = (t[1] > 0 || t[3] > 0).then(|| kernel(&format!("debug_{l}_{m}")));
        for (width, p) in t
            .into_iter()
            .zip([&chain, &leaf, &path, fused.as_ref().unwrap_or(&leaf)])
        {
            assert!(width <= p.max_threads_per_group());
        }
        Plan {
            v: v.to_string(),
            layout,
            t,
            tune: tune.to_string(),
            chain,
            leaf,
            path,
            fused,
            debug,
        }
    }
}
fn bind<const L: usize>(buffers: [&Buffer; L]) -> [BufferBinding<'_>; L] {
    std::array::from_fn(|index| BufferBinding {
        index,
        buffer: buffers[index],
        offset: 0,
    })
}
fn pass<'a>(k: &'a Kernel, b: &'a [BufferBinding<'a>], n: usize, t: usize) -> Dispatch<'a> {
    Dispatch {
        kernel: k,
        bindings: b,
        grid: extent(n),
        group: extent(t),
        threadgroup_bytes: 0,
    }
}
// SAFETY: callers are the only users of this context, supply validated grids,
// initialize slots before reading, and use one ordered serial Metal encoder.
unsafe fn timed(passes: &[Dispatch<'_>]) -> Result<u64, String> {
    let t = unsafe { metal_runtime::submit(passes) }?;
    if !t.start.is_finite() || !t.end.is_finite() || t.start <= 0.0 || t.end <= t.start {
        return Err(format!("invalid MTL timestamps {t:?}"));
    }
    Ok(((t.end - t.start) * 1e9).round() as u64)
}
type Triple = (Ends, Digest, Path);
pub type Oracle = Vec<Option<Triple>>;
pub fn oracle(v: &[Vote]) -> Oracle {
    v.iter()
        .map(|vote| {
            Input::from_vote(vote).map(|x| {
                let ends = wots::chain_ends_cpu(x.pp, x.leaf, &x.digits, x.values);
                let leaf = wots::wots_leaf_hash(x.pp, x.leaf, &ends);
                let nodes = RefCell::new([[0; 16]; 32]);
                let root = keccak256::path_fold(
                    leaf,
                    x.leaf as usize,
                    &vote.2.path,
                    |_| {},
                    |level, j, children| {
                        let val = crate::tree::node(x.pp, level, j as u32, children);
                        nodes.borrow_mut()[level - 1] = val;
                        val
                    },
                );
                let nodes = nodes.into_inner();
                assert_eq!(root, nodes[31]);
                (ends, leaf, nodes)
            })
        })
        .collect()
}
impl Pool {
    /// No timing samples from this path. Validate actual fast output plus the
    /// complete sequence of every valid codeword through the trace entry point.
    pub fn inspect(&self, p: &Plan, o: &Oracle, votes: &[Vote]) -> Result<(), String> {
        if p.t[0] == 0 || o.iter().all(Option::is_none) {
            return Ok(());
        }
        CONTEXT.with_borrow(|opt| {
            let ctx = opt.as_ref().ok_or("missing GPU context")?;
            let compact = p.v == "B" && parallel::num_threads() == 1;
            let n = o.len();
            let mut rank = 0;
            if let Some(debug) = &p.debug {
                if p.v == "C" {
                    // SAFETY: extra debug-only path data, n rows in bounds and prior queue idle.
                    for r in 0..n {
                        unsafe {
                            self.auth
                                .contents()
                                .cast::<Path>()
                                .as_ptr()
                                .add(r)
                                .write(votes[r].2.path);
                        }
                    }
                }
                // SAFETY: layout is a dedicated shared u32. Only this thread
                // submits; all previous work has been waited on. Each row writes 33 digests.
                unsafe {
                    self.layout.contents().cast::<u32>().as_ptr().write(p.layout as u32);
                }
                let buffers = bind([&ctx.headers, &ctx.values, &self.auth, &self.debug, &self.layout]);
                unsafe {
                    timed(&[pass(debug, &buffers, n, 32)])?;
                }
            }
            for (r, row) in o.iter().enumerate() {
                let Some((ends, leaf, nodes)) = row else { continue };
                let actual = if compact { rank } else { r };
                rank += 1;
                // SAFETY: initialized expected rows only, within allocated ranges.
                unsafe {
                    for i in 0..64 {
                        let pos = if p.layout % 2 == 0 { i * n + r } else { actual * 64 + i };
                        assert_eq!(
                            *ctx.values.contents().cast::<Digest>().as_ptr().add(pos),
                            ends[i],
                            "endpoint {r}/{i}"
                        );
                    }
                    if p.v != "B" {
                        let debug = self.debug.contents().cast::<Digest>().as_ptr().add(r * 33);
                        assert_eq!(*debug, *leaf, "debug leaf {r}");
                        for j in 0..32 {
                            assert_eq!(*debug.add(j + 1), nodes[j], "debug parent {r}/{j}");
                        }
                        if p.t[1] > 0 {
                            assert_eq!(
                                *self.leaves.contents().cast::<Digest>().as_ptr().add(r),
                                *leaf,
                                "actual leaf {r}"
                            );
                        }
                        if p.v != "C" {
                            assert_eq!(
                                *self.roots.contents().cast::<Digest>().as_ptr().add(r),
                                nodes[31],
                                "actual root {r}"
                            );
                        }
                    }
                }
            }
            Ok(())
        })
    }
}
impl Pool {
    pub fn batch<const DETAIL: bool, const ISOLATE: bool>(
        &self,
        p: &Plan,
        votes: &[Vote],
        scratch: &mut Scratch,
        s: &mut Stats,
        start: usize,
    ) -> Result<Vec<bool>, String> {
        let n = votes.len();
        if n == 0 {
            return Ok(vec![]);
        }
        if p.v == "A" {
            return Ok(cpu(votes));
        }
        if p.v == "B" {
            let mut st = Stamps::default();
            let serial = parallel::num_threads() == 1;
            let result = if serial {
                if DETAIL {
                    profile_serial(&mut st, votes)?
                } else {
                    verify_batch(votes)?
                }
            } else {
                parallel_sorted::<DETAIL, false>(votes, scratch, &mut st, &[])?
            };
            let sample = take_sample();
            if let Some(q) = sample {
                s.jobs = q.threads;
                s.gpu = q.gpu_ns;
                s.isolated[0] = s.gpu;
                if DETAIL {
                    let c = metal_runtime::counters::get();
                    let a = obs::ns(c.t3.unwrap());
                    let b = obs::ns(c.t4.unwrap());
                    let t = st.t;
                    let sort = if serial { st.serial_classify } else { t[2] - st.pack_end };
                    let leaf = if serial { st.serial_leaf } else { st.leaf_end - t[5] };
                    s.host = [
                        t[1] - start,
                        t[2] - t[1] - sort,
                        sort,
                        0,
                        a - t[2],
                        b - a,
                        t[5] - b,
                        leaf,
                        t[6] - t[5] - leaf,
                        0,
                    ];
                }
            }
            return Ok(result);
        }
        CONTEXT.with_borrow_mut(|opt| {
            let ctx = opt.as_mut().ok_or("Metal disabled for verification")?;
            if ctx.variant != Variant::Sorted || n > ctx.capacity || n.div_ceil(BLOCK) > scratch.parts.len() {
                return Err("unsupported batch".into());
            }
            let col = p.layout % 2 == 0;
            let path_col = p.layout >= 3;
            let leaf_only = p.v == "C";
            let split = p.v == "D";
            obs::phase(1);
            let inputs = parallel::map_collect(n, |i| Input::from_vote(&votes[i]));
            let a = stamp::<DETAIL>();
            let h = SendPtr(ctx.headers.contents().cast::<Header>().as_ptr());
            let val = SendPtr(ctx.values.contents().cast::<Digest>().as_ptr());
            obs::phase(2);
            parallel::for_each(n, |r| {
                let (pk, _, sig) = &votes[r];
                let head = Header {
                    pp: pk.public_param,
                    leaf: sig.leaf_index,
                    digits: inputs[r].map(|x| x.digits).unwrap_or([3; 64]),
                    reserved: n as u32,
                };
                // SAFETY: the (row,chain) -> slot mapping is injective in
                // either layout. Initialize even zero-step chains and rejected rows.
                unsafe {
                    h.add(r).write(head);
                    if col {
                        for i in 0..64 {
                            val.add(i * n + r).write(sig.chain_values[i]);
                        }
                    } else {
                        val.add(r * 64).copy_from_nonoverlapping(sig.chain_values.as_ptr(), 64);
                    }
                }
            });
            let b = stamp::<DETAIL>();
            let parts = &mut scratch.parts[..n.div_ceil(BLOCK)];
            obs::phase(3);
            parallel::chunks_mut(parts, 1, |block, part| {
                let buckets = &mut part[0];
                buckets.iter_mut().for_each(Vec::clear);
                let a = block * BLOCK;
                for r in a..(a + BLOCK).min(n) {
                    if let Some(x) = &inputs[r] {
                        for (i, &d) in x.digits.iter().enumerate() {
                            if d < 3 {
                                buckets[d as usize].push((r * V + i) as u32);
                            }
                        }
                    }
                }
            });
            let jobs = ctx.jobs.as_ref().unwrap();
            let dst = jobs.contents().cast::<u32>().as_ptr();
            let mut threads = 0;
            for digit in 0..3 {
                for part in parts.iter() {
                    let ids = &part[digit];
                    // SAFETY: each job is unique, at most n*64 across all blocks.
                    unsafe { dst.add(threads).copy_from_nonoverlapping(ids.as_ptr(), ids.len()) };
                    threads += ids.len();
                }
            }
            s.jobs = threads;
            if threads == 0 {
                return Ok(vec![false; n]);
            }
            let c = stamp::<DETAIL>();
            // C needs no GPU authentication input. Only debug inspection copies it later.
            if !leaf_only {
                let path = SendPtr(self.auth.contents().cast::<Digest>().as_ptr());
                obs::phase(6);
                parallel::for_each(n, |r| {
                    // SAFETY: disjoint elements per signature within n * 32.
                    unsafe {
                        if path_col {
                            for j in 0..32 {
                                path.add(j * n + r).write(votes[r].2.path[j]);
                            }
                        } else {
                            path.add(r * 32).copy_from_nonoverlapping(votes[r].2.path.as_ptr(), 32);
                        }
                    }
                });
            }
            let d = stamp::<DETAIL>();
            let cb = bind([&ctx.headers, &ctx.values, jobs]);
            let lb = bind([&ctx.headers, &ctx.values, &self.leaves]);
            let pb = bind([
                &ctx.headers,
                if split { &self.leaves } else { &ctx.values },
                &self.auth,
                &self.roots,
            ]);
            let [tc, tl, tm, tf] = p.t;
            let chain = pass(&p.chain, &cb, threads, tc);
            let leaf = pass(&p.leaf, &lb, n, tl);
            let tail = if let Some(f) = &p.fused {
                pass(f, &pb, n, tf)
            } else {
                pass(&p.path, &pb, n, tm)
            };
            // SAFETY: serial dispatches on the original runtime, exact grids, no partial
            // barriers. Shared results are consumed only after a successful wait.
            unsafe {
                if ISOLATE {
                    s.isolated[0] = timed(&[chain])?;
                    if split || leaf_only {
                        s.isolated[1] = timed(&[leaf])?;
                    }
                    if !leaf_only {
                        s.isolated[if split { 2 } else { 3 }] = timed(&[tail])?;
                    }
                } else {
                    s.gpu = if leaf_only {
                        timed(&[chain, leaf])?
                    } else if split {
                        timed(&[chain, leaf, tail])?
                    } else {
                        timed(&[chain, tail])?
                    };
                }
            }
            let result = if leaf_only { &self.leaves } else { &self.roots };
            // SAFETY: every grid writes exactly n complete 16-byte outputs. Snapshot
            // the final output once. D and E/F never return chain/leaf arrays to CPU.
            let out = unsafe { std::slice::from_raw_parts(result.contents().cast::<Digest>().as_ptr(), n) }.to_vec();
            let e = stamp::<DETAIL>();
            obs::phase(if leaf_only { 5 } else { 7 });
            let verdict = parallel::map_collect(n, |i| {
                let (pk, _, sig) = &votes[i];
                inputs[i].is_some()
                    && if leaf_only {
                        verify_path(pk, sig, out[i])
                    } else {
                        out[i] == pk.merkle_root
                    }
            });
            if DETAIL {
                let g = obs::now();
                let ct = metal_runtime::counters::get();
                let t3 = obs::ns(ct.t3.unwrap());
                let t4 = obs::ns(ct.t4.unwrap());
                s.host = [
                    a - start,
                    b - a,
                    c - b,
                    d - c,
                    t3 - d,
                    t4 - t3,
                    e - t4,
                    0,
                    if leaf_only { g - e } else { 0 },
                    0,
                ];
            }
            Ok(verdict)
        })
    }
}

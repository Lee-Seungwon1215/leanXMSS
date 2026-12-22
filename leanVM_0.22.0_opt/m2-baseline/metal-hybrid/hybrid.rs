//! Parallel host stages for Sorted. Only the pool dispatcher owns Metal objects.
use super::*;
use parallel::{SendPtr, observation as obs};
const BLOCK: usize = 16;
type Bucket = [Vec<u32>; 3];
pub struct Scratch {
    parts: Vec<Bucket>,
}
impl Scratch {
    pub fn new(capacity: usize) -> Self {
        Self {
            parts: (0..capacity.div_ceil(BLOCK))
                .map(|_| std::array::from_fn(|_| Vec::with_capacity(BLOCK * V)))
                .collect(),
        }
    }
}
#[derive(Default)]
pub struct Stamps {
    pub t: [usize; 8],
    pub pack_end: usize,
    pub classify_workers_end: usize,
    pub leaf_end: usize,
    pub serial_classify: usize,
    pub serial_leaf: usize,
}
#[inline]
fn stamp<const DETAIL: bool>() -> usize {
    if DETAIL { obs::now() } else { 0 }
}
pub fn reference(votes: &[Vote]) -> Vec<Option<Ends>> {
    votes
        .iter()
        .map(|v| Input::from_vote(v).map(|x| wots::chain_ends_cpu(x.pp, x.leaf, &x.digits, x.values)))
        .collect()
}
fn check_jobs(ctx: &Context, inputs: &[Option<Input<'_>>], threads: usize) {
    let expected = (0..3).flat_map(|bucket| {
        inputs.iter().enumerate().flat_map(move |(r, v)| {
            v.iter().flat_map(move |x| {
                x.digits
                    .iter()
                    .enumerate()
                    .filter_map(move |(i, &d)| (d == bucket).then_some((r * V + i) as u32))
            })
        })
    });
    // SAFETY: the joined host stages initialized these job indices before the audit.
    let jobs =
        unsafe { std::slice::from_raw_parts(ctx.jobs.as_ref().unwrap().contents().cast::<u32>().as_ptr(), threads) };
    assert!(
        jobs.iter().copied().eq(expected),
        "wrong job order, duplication or loss"
    );
}
pub fn cpu(votes: &[Vote]) -> Vec<bool> {
    obs::phase(0);
    parallel::map_collect(votes.len(), |i| {
        let (pk, m, s) = &votes[i];
        verify(pk, m, s)
    })
}
/// Invalid codewords have initialized but unused output slots. No GPU job
/// touches them and only accepted encodings reach the CPU hash functions.
pub fn parallel_sorted<const DETAIL: bool, const AUDIT: bool>(
    votes: &[Vote],
    scratch: &mut Scratch,
    st: &mut Stamps,
    oracle: &[Option<Ends>],
) -> Result<Vec<bool>, String> {
    let n = votes.len();
    SAMPLE.set(None);
    if n == 0 {
        return Ok(vec![]);
    }
    assert_eq!(obs::index(), 0);
    CONTEXT.with_borrow_mut(|ctx| {
        let ctx = ctx.as_mut().ok_or("Sorted was not prepared on dispatcher")?;
        if ctx.variant != Variant::Sorted || n > ctx.capacity || n.div_ceil(BLOCK) > scratch.parts.len() {
            return Err("invalid context or capacity".into());
        }
        obs::phase(1);
        let inputs = parallel::map_collect(n, |i| Input::from_vote(&votes[i]));
        st.t[1] = stamp::<DETAIL>();
        let headers = SendPtr(ctx.headers.contents().cast::<Header>().as_ptr());
        let values = SendPtr(ctx.values.contents().cast::<Ends>().as_ptr());
        obs::phase(2);
        parallel::for_each(n, |row| {
            // SAFETY: one writer per row, in bounds, previous GPU use complete.
            unsafe {
                if let Some(x) = &inputs[row] {
                    headers.add(row).write(Header {
                        pp: *x.pp,
                        leaf: x.leaf,
                        digits: x.digits,
                        reserved: 0,
                    });
                    values.add(row).write(*x.values);
                } else {
                    values.add(row).write([[0; N]; V]);
                }
            }
        });
        st.pack_end = stamp::<DETAIL>();
        let parts = &mut scratch.parts[..n.div_ceil(BLOCK)];
        obs::phase(3);
        parallel::chunks_mut(parts, 1, |block, part| {
            let buckets = &mut part[0];
            buckets.iter_mut().for_each(Vec::clear);
            let a = block * BLOCK;
            for row in a..(a + BLOCK).min(n) {
                if let Some(x) = &inputs[row] {
                    for (i, &d) in x.digits.iter().enumerate() {
                        if d < 3 {
                            buckets[d as usize].push((row * V + i) as u32);
                        }
                    }
                }
            }
        });
        st.classify_workers_end = stamp::<DETAIL>();
        let jobs = ctx
            .jobs
            .as_ref()
            .ok_or("no job list")?
            .contents()
            .cast::<u32>()
            .as_ptr();
        let mut threads = 0;
        // Same digit-major, row-major, chain-major order as the original Sorted kernel.
        for digit in 0..3 {
            for part in parts.iter() {
                let list = &part[digit];
                // SAFETY: at most one job per chain, <= n * V.
                unsafe { jobs.add(threads).copy_from_nonoverlapping(list.as_ptr(), list.len()) };
                threads += list.len();
            }
        }
        if AUDIT {
            check_jobs(ctx, &inputs, threads);
        }
        st.t[2] = stamp::<DETAIL>();
        ctx.dispatch_batch(threads, n)?;
        let mut ends: Vec<Ends> = Vec::with_capacity(n);
        // SAFETY: each row initialized, also for rejected encodings. Submission
        // already waited. One snapshot, without any CPU chain recomputation.
        unsafe {
            ends.as_mut_ptr().copy_from_nonoverlapping(values.0, n);
            ends.set_len(n);
        }
        st.t[5] = stamp::<DETAIL>();
        if AUDIT {
            assert_eq!(oracle.len(), n);
            for (i, x) in inputs.iter().enumerate() {
                assert_eq!(oracle[i].as_ref(), x.as_ref().map(|_| &ends[i]));
            }
        }
        obs::phase(4);
        let leaves = parallel::map_collect(n, |i| {
            inputs[i].as_ref().map(|x| wots::wots_leaf_hash(x.pp, x.leaf, &ends[i]))
        });
        st.leaf_end = stamp::<DETAIL>();
        obs::phase(5);
        let result = parallel::map_collect(n, |i| {
            leaves[i].is_some_and(|leaf| verify_path(&votes[i].0, &votes[i].2, leaf))
        });
        st.t[6] = stamp::<DETAIL>();
        Ok(result)
    })
}
/// No-hash dispatch/join proxy, not a measurement of scheduler overhead under load.
pub fn scheduling_control(n: usize, gpu: bool) {
    if gpu && parallel::num_threads() == 1 {
        return;
    }
    for count in if gpu {
        [n, n, n.div_ceil(BLOCK), n, n]
    } else {
        [n, 0, 0, 0, 0]
    } {
        if count > 0 {
            parallel::for_each(count, |i| {
                std::hint::black_box(i);
            });
        }
    }
}

/// Benchmark one preallocated context, detaching it on CPU trials so verify
/// cannot select GPU on the calling thread. Other threads never call prepare.
pub struct Switch {
    parked: Option<Context>,
    limit: usize,
}
impl Switch {
    pub fn prepare(limit: usize) -> Result<Self, String> {
        prepare(Variant::Sorted, 64, 2048)?;
        Ok(Self { parked: None, limit })
    }
    pub fn select(&mut self, t: usize) {
        assert!(t <= self.limit && obs::index() == 0);
        CONTEXT.with_borrow_mut(|slot| {
            if (t == 0) == slot.is_some() {
                std::mem::swap(slot, &mut self.parked);
            }
            if let Some(ctx) = slot {
                ctx.group = t;
            }
            assert_eq!(slot.is_some(), t > 0);
        });
        SAMPLE.set(None);
    }
}
/// Per-worker CPU stage spans for the separate profiling run. Different votes'
/// stages overlap. These sums must not be interpreted as batch wall times.
pub fn cpu_detail(votes: &[Vote]) -> Vec<(bool, usize, [usize; 4])> {
    obs::phase(0);
    parallel::map_collect(votes.len(), |i| {
        let (pk, _, sig) = &votes[i];
        let a = obs::now();
        let v = Input::from_vote(&votes[i]).unwrap();
        let b = obs::now();
        let ends = wots::chain_ends_cpu(v.pp, v.leaf, &v.digits, v.values);
        let c = obs::now();
        let leaf = wots::wots_leaf_hash(v.pp, v.leaf, &ends);
        let d = obs::now();
        let ok = verify_path(pk, sig, leaf);
        let e = obs::now();
        (ok, obs::index(), [b - a, c - b, d - c, e - d])
    })
}

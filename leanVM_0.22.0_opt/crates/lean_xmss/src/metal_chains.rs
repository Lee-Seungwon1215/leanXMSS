//! Opt-in WOTS+C chain recovery for direct verification on macOS.
//! Each host thread owns its buffers. Pipelines and the command queue use the shared runtime.
use crate::{
    CHAIN_LEN, Digest, LOG_LIFETIME, LeafIndex, LeanXmssPublicKey, LeanXmssSignature, Message, N, PublicParam,
    TARGET_SUM, V, W, scheme::verify_path, verify, wots,
};
use metal_runtime::{Buffer, BufferBinding, Dispatch, Kernel, MTLBuffer, MTLSize, MetalRuntime};
use std::cell::{Cell, RefCell};
use std::sync::Arc;

mod post;
pub use post::Finish;
use post::Post;

const SOURCE: &str = concat!(
    include_str!("metal_wots/wots.metal"),
    "\n",
    include_str!("metal_chains/chains.metal"),
    "\n",
    include_str!("metal_chains/post.metal")
);
const _: () = assert!(N == 16 && V == 64 && W == 2 && CHAIN_LEN == 4 && TARGET_SUM == 133 && LOG_LIFETIME == 32);

pub type Vote = (LeanXmssPublicKey, Message, LeanXmssSignature);
pub type Ends = [Digest; V];

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Variant {
    Flat,
    Pair,
    Compact,
    Sorted,
}

impl Variant {
    fn kernel(self) -> &'static str {
        match self {
            Self::Flat => "verify_flat",
            Self::Pair => "verify_pair",
            Self::Compact | Self::Sorted => "verify_indexed",
        }
    }
}

pub struct Pipeline {
    pub device: String,
    pub kernel: &'static str,
    pub width: usize,
    pub limit: usize,
}

/// The most recent completed submission on the calling thread.
#[derive(Clone, Copy, Debug)]
pub struct Sample {
    pub rows: usize,
    pub threads: usize,
    pub gpu_ns: u64,
}

#[derive(Clone, Copy)]
pub struct Input<'a> {
    pp: &'a PublicParam,
    leaf: LeafIndex,
    digits: [u8; V],
    values: &'a Ends,
}

impl<'a> Input<'a> {
    /// Checks the message encoding before accepting its chain positions.
    pub fn from_vote((pk, message, sig): &'a Vote) -> Option<Self> {
        let pp = &pk.public_param;
        let leaf = sig.leaf_index;
        let digits = wots::codeword(&wots::message_digest(pp, leaf, &sig.randomizer, message))?;
        Some(Self {
            pp,
            leaf,
            digits,
            values: &sig.chain_values,
        })
    }

    pub fn digits(&self) -> &[u8; V] {
        &self.digits
    }

    /// Uses the same single-input path as verify with the encoding already checked.
    pub fn ends(&self) -> Ends {
        wots::chain_ends(self.pp, self.leaf, &self.digits, self.values)
    }
}

// Same stride and offsets as VerifyInput in chains.metal. Metal allocates aligned buffer bases.
#[repr(C)]
struct Header {
    pp: PublicParam,
    leaf: LeafIndex,
    digits: [u8; V],
    // Zero for vote-major storage. Otherwise this is the stride between chain ends.
    reserved: u32,
}
const _: () = assert!(size_of::<Header>() == 88 && size_of::<Ends>() == 1024);

struct Context {
    variant: Variant,
    kernel: Arc<Kernel>,
    group: usize,
    capacity: usize,
    headers: Buffer,
    values: Buffer,
    jobs: Option<Buffer>,
    buckets: [Vec<u32>; 3],
    post: Option<Post>,
}

thread_local! {
    static CONTEXT: RefCell<Option<Context>> = const { RefCell::new(None) };
    static SAMPLE: Cell<Option<Sample>> = const { Cell::new(None) };
}

/// Selects the original CPU implementation on this thread.
pub fn use_cpu() {
    CONTEXT.set(None);
    SAMPLE.set(None);
}

pub fn take_sample() -> Option<Sample> {
    SAMPLE.take()
}

/// Queries the actual device limits and loads the pipeline into the runtime cache.
///
/// # Errors
/// Returns the runtime or compiler diagnostic.
pub fn pipeline(variant: Variant) -> Result<Pipeline, String> {
    let runtime = MetalRuntime::global()?;
    let kernel = runtime.load_kernel(SOURCE, variant.kernel())?;
    Ok(Pipeline {
        device: runtime.device_name(),
        kernel: variant.kernel(),
        width: kernel.thread_execution_width(),
        limit: kernel.max_threads_per_group(),
    })
}

/// Selects Metal for this thread's verify calls and batches of up to capacity votes.
///
/// # Errors
/// Rejects invalid grids and reports device, pipeline and allocation failures.
pub fn prepare(variant: Variant, group: usize, capacity: usize) -> Result<(), String> {
    select(variant, group, capacity, None)
}

/// Selects the hashes to run on Metal after chain recovery in `verify_batch`.
/// Single verification and `recover` still return chain ends to the CPU.
///
/// # Errors
/// Returns an invalid grid or pipeline error without changing the current configuration.
pub fn prepare_verify(
    variant: Variant,
    group: usize,
    capacity: usize,
    finish: Finish,
    tail_group: usize,
) -> Result<(), String> {
    select(variant, group, capacity, Some((finish, tail_group)))
}

fn select(variant: Variant, group: usize, capacity: usize, tail: Option<(Finish, usize)>) -> Result<(), String> {
    let runtime = MetalRuntime::global()?;
    let kernel = runtime.load_kernel(SOURCE, variant.kernel())?;
    if capacity == 0 || capacity > u32::MAX as usize / V || group == 0 || group > kernel.max_threads_per_group() {
        return Err(format!(
            "invalid chain recovery grid: capacity={capacity}, group={group}"
        ));
    }
    let indexed = matches!(variant, Variant::Compact | Variant::Sorted);
    let ctx = Context {
        variant,
        kernel,
        group,
        capacity,
        headers: runtime.shared_buffer(capacity * size_of::<Header>())?,
        values: runtime.shared_buffer(capacity * size_of::<Ends>())?,
        jobs: indexed
            .then(|| runtime.shared_buffer(capacity * V * size_of::<u32>()))
            .transpose()?,
        post: tail.map(|(finish, t)| Post::new(finish, t, capacity)).transpose()?,
        buckets: std::array::from_fn(|i| {
            if indexed && (variant == Variant::Sorted || i == 0) {
                Vec::with_capacity(capacity * V)
            } else {
                Vec::new()
            }
        }),
    };
    CONTEXT.set(Some(ctx));
    SAMPLE.set(None);
    Ok(())
}

fn extent(width: usize) -> MTLSize {
    MTLSize {
        width,
        height: 1,
        depth: 1,
    }
}

impl Context {
    fn run(&mut self, inputs: &[Input<'_>], out: &mut [Ends]) -> Result<(), String> {
        if inputs.len() != out.len() {
            return Err("chain input and output lengths differ".into());
        }
        self.execute(inputs, Some(out), &[]).map(|_| ())
    }

    fn execute(
        &mut self,
        inputs: &[Input<'_>],
        out: Option<&mut [Ends]>,
        paths: &[&[Digest; LOG_LIFETIME]],
    ) -> Result<Vec<Digest>, String> {
        SAMPLE.set(None);
        if inputs.len() > self.capacity {
            return Err("invalid WOTS chain batch size".into());
        }
        if inputs.is_empty() {
            return Ok(Vec::new());
        }
        let post = if out.is_none() {
            if inputs.len() != paths.len() {
                return Err("invalid path count".into());
            }
            Some(self.post.as_ref().ok_or("missing Metal verification pipeline")?)
        } else {
            None
        };
        let columns = post.is_some_and(Post::column_values);
        let headers = self.headers.contents().cast::<Header>().as_ptr();
        let values = self.values.contents().cast::<Ends>().as_ptr();
        for bucket in &mut self.buckets {
            bucket.clear();
        }
        for (row, input) in inputs.iter().enumerate() {
            let header = Header {
                pp: *input.pp,
                leaf: input.leaf,
                digits: input.digits,
                reserved: if columns { inputs.len() as u32 } else { 0 },
            };
            // SAFETY: the row lies in both allocations. Previous submissions completed before returning.
            unsafe {
                headers.add(row).write(header);
                if columns {
                    let column = values.cast::<Digest>();
                    for (i, value) in input.values.iter().enumerate() {
                        column.add(i * inputs.len() + row).write(*value);
                    }
                } else {
                    values.add(row).write(*input.values);
                }
            }
            if self.jobs.is_some() {
                for (i, &digit) in input.digits.iter().enumerate() {
                    if digit < 3 {
                        let bucket = if self.variant == Variant::Sorted {
                            digit as usize
                        } else {
                            0
                        };
                        self.buckets[bucket].push((row * V + i) as u32);
                    }
                }
            }
        }
        let mut threads = inputs.len() * V;
        if self.variant == Variant::Pair {
            threads /= 2;
        }
        if let Some(buffer) = &self.jobs {
            let jobs = buffer.contents().cast::<u32>().as_ptr();
            threads = 0;
            for list in &self.buckets {
                // SAFETY: the lists partition a subset of the allocated chain indices.
                unsafe { jobs.add(threads).copy_from_nonoverlapping(list.as_ptr(), list.len()) };
                threads += list.len();
            }
        }
        if threads != 0 {
            let buffers = [&self.headers, &self.values, self.jobs.as_ref().unwrap_or(&self.headers)];
            let bindings: [_; 3] = std::array::from_fn(|index| BufferBinding {
                index,
                buffer: buffers[index],
                offset: 0,
            });
            let pass = Dispatch {
                kernel: &self.kernel,
                bindings: &bindings[..if self.jobs.is_some() { 3 } else { 2 }],
                grid: extent(threads),
                group: extent(self.group),
                threadgroup_bytes: 0,
            };
            // SAFETY: dispatchThreads launches the exact grid, each chain has one writer and no barrier.
            // Buffer 1 already contains every input, including the unchanged ends of zero-step chains.
            let gpu = if let Some(tail) = post {
                tail.dispatch(&pass, &self.headers, &self.values, paths)?
            } else {
                // SAFETY: the checked grid and bindings belong to this thread.
                unsafe { metal_runtime::submit(&[pass]) }?
            };
            if !(gpu.start.is_finite() && gpu.end.is_finite() && gpu.start > 0.0 && gpu.end > gpu.start) {
                return Err(format!("invalid GPU time interval {gpu:?}"));
            }
            SAMPLE.set(Some(Sample {
                rows: inputs.len(),
                threads,
                gpu_ns: ((gpu.end - gpu.start) * 1e9).round() as u64,
            }));
        }
        if let Some(out) = out {
            // SAFETY: every row was initialized, and run checked the destination length.
            unsafe { out.as_mut_ptr().copy_from_nonoverlapping(values, out.len()) };
            Ok(Vec::new())
        } else if let Some(tail) = post {
            if threads == 0 {
                return Err("no work for an accepted codeword".into());
            }
            Ok(tail.results(inputs.len()))
        } else {
            Err("missing Metal output buffer".into())
        }
    }
}

pub(crate) fn single(pp: &PublicParam, leaf: LeafIndex, x: &[u8; V], values: &Ends) -> Option<Ends> {
    CONTEXT.with_borrow_mut(|slot| {
        let ctx = slot.as_mut()?;
        let mut result = [[0; N]; V];
        ctx.run(
            &[Input {
                pp,
                leaf,
                digits: *x,
                values,
            }],
            std::slice::from_mut(&mut result),
        )
        .expect("Metal WOTS verification failed");
        Some(result)
    })
}

/// Recovers the ordered ends of the supplied WOTS chains.
///
/// # Errors
/// Reports incompatible batch sizes or an unsuccessful Metal submission.
pub fn recover(inputs: &[Input<'_>], out: &mut [Ends]) -> Result<(), String> {
    if inputs.len() != out.len() {
        return Err("chain input and output lengths differ".into());
    }
    CONTEXT.with_borrow_mut(|slot| {
        if let Some(ctx) = slot {
            return ctx.run(inputs, out);
        }
        for (v, result) in inputs.iter().zip(out) {
            *result = wots::chain_ends_cpu(v.pp, v.leaf, &v.digits, v.values);
        }
        Ok(())
    })
}

/// Verifies each vote, preserving its position even when a message fails the target-sum check.
///
/// # Errors
/// Returns the chain recovery error instead of silently retrying with a different backend.
pub fn verify_batch(votes: &[Vote]) -> Result<Vec<bool>, String> {
    SAMPLE.set(None);
    if CONTEXT.with_borrow(Option::is_none) {
        return Ok(votes.iter().map(|(pk, m, s)| verify(pk, m, s)).collect());
    }
    let mut positions = Vec::with_capacity(votes.len());
    let mut inputs = Vec::with_capacity(votes.len());
    for (i, vote) in votes.iter().enumerate() {
        if let Some(input) = Input::from_vote(vote) {
            positions.push(i);
            inputs.push(input);
        }
    }
    if let Some(finish) = CONTEXT.with_borrow(|c| c.as_ref()?.post.as_ref().map(|tail| tail.finish)) {
        let paths: Vec<_> = positions.iter().map(|&i| &votes[i].2.path).collect();
        let results = CONTEXT.with_borrow_mut(|c| c.as_mut().unwrap().execute(&inputs, None, &paths))?;
        let mut valid = vec![false; votes.len()];
        for (i, d) in positions.into_iter().zip(results) {
            let (pk, _, sig) = &votes[i];
            valid[i] = if finish == Finish::Leaf {
                verify_path(pk, sig, d)
            } else {
                d == pk.merkle_root
            };
        }
        return Ok(valid);
    }
    let mut ends = vec![[[0; N]; V]; inputs.len()];
    recover(&inputs, &mut ends)?;
    let mut valid = vec![false; votes.len()];
    for ((i, v), row) in positions.into_iter().zip(inputs).zip(&ends) {
        let (pk, _, sig) = &votes[i];
        valid[i] = verify_path(pk, sig, wots::wots_leaf_hash(v.pp, v.leaf, row));
    }
    Ok(valid)
}

#[cfg(test)]
mod batch_tests;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    #[ignore = "requires a Metal device"]
    fn recovery_matches_scalar_chains() {
        let pp = std::array::from_fn(|i| (i * 13 + 3) as u8);
        let values = std::array::from_fn(|i| std::array::from_fn(|j| (i * 43 + j * 5) as u8));
        let rows: Vec<_> = (0..7)
            .map(|j| Input {
                pp: &pp,
                leaf: [0, 1, 0xffff, u32::MAX, 7, 9, 777][j],
                values: &values,
                digits: std::array::from_fn(|i| if j < 4 { j as u8 } else { ((i + j) % 4) as u8 }),
            })
            .collect();
        let expect: Vec<Ends> = rows
            .iter()
            .map(|v| {
                std::array::from_fn(|i| {
                    let x = v.digits[i] as usize;
                    wots::chain(v.pp, v.leaf, i, x, 3 - x, v.values[i])
                })
            })
            .collect();
        for variant in [Variant::Flat, Variant::Pair, Variant::Compact, Variant::Sorted] {
            let info = pipeline(variant).unwrap();
            println!(
                "{} {} width={} limit={}",
                info.device, info.kernel, info.width, info.limit
            );
            assert!(prepare(variant, 0, 7).is_err());
            assert!(prepare(variant, info.limit + 1, 7).is_err());
            assert!(prepare(variant, 32, 0).is_err());
            for t in [32, 64, 128, 256].into_iter().filter(|&t| t <= info.limit) {
                prepare(variant, t, 7).unwrap();
                let mut out = vec![[[0; N]; V]; rows.len()];
                recover(&rows, &mut out).unwrap();
                assert_eq!(out, expect);
                let sample = take_sample().unwrap();
                assert_eq!(sample.rows, rows.len());
                assert!(sample.gpu_ns > 0);
                for (v, expected) in rows.iter().zip(&expect) {
                    assert_eq!(single(v.pp, v.leaf, &v.digits, v.values), Some(*expected));
                }
                assert!(recover(&rows, &mut out[..1]).is_err());
                assert!(recover(&[rows[0]; 8], &mut [[[0; N]; V]; 8]).is_err());
                assert!(verify_batch(&[]).unwrap().is_empty());
            }
        }
        use_cpu();
    }
}

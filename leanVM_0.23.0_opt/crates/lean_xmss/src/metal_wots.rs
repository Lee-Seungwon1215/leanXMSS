//! Batched WOTS public leaves for the signing authentication path on Apple GPUs.
#[cfg(feature = "metal-timings")]
use std::cell::Cell;
use std::cell::RefCell;
use std::sync::Arc;
use std::time::{Duration, Instant};

use metal_runtime::{Buffer, BufferBinding, Dispatch, GpuTimes, Kernel, MTLBuffer, MTLSize, MetalRuntime};

use crate::{Digest, LeafIndex, N, PublicParam, SecretKey, V, tree::CACHED_LEVEL};

const SOURCE: &str = concat!(
    include_str!("metal_common.metal"),
    "\n",
    include_str!("metal_wots/wots.metal")
);
const CAPACITY: usize = 1 << CACHED_LEVEL;

/// All variants with a separate final hash use this group size for it.
pub const FINAL_GROUP: usize = 32;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Variant {
    Fused,
    Two,
    Four,
    /// Each thread expands one leaf. The next pass assigns one chain to each thread.
    InterLeaf,
}

impl Variant {
    fn names(self) -> &'static [&'static str] {
        match self {
            Self::Fused => &["wots_fused"],
            Self::Two => &["wots_chains", "wots_finish"],
            Self::Four => &["wots_first", "wots_second", "wots_third", "wots_finish"],
            Self::InterLeaf => &["wots_starts", "wots_endpoints", "wots_finish"],
        }
    }
}

pub struct PipelineInfo {
    pub name: &'static str,
    pub width: usize,
    pub max_threads: usize,
    pub setup: Duration,
}

pub struct Preparation {
    pub device: String,
    pub pipelines: Vec<PipelineInfo>,
    pub buffer_setup: Duration,
}

struct Context {
    variant: Variant,
    group: usize,
    kernels: Vec<Arc<Kernel>>,
    params: Buffer,
    result: Buffer,
    ends: Option<Buffer>,
}

#[cfg(feature = "metal-timings")]
#[derive(Clone, Copy)]
pub struct Sample {
    pub calls: usize,
    pub host: Duration,
    /// When bundled, this interval is already included in the trial sample.
    pub gpu: GpuTimes,
    /// The first trial submission also produced this subtree.
    pub bundled: bool,
    pub first: LeafIndex,
    pub count: usize,
}

thread_local! {
    // Each signing thread owns its writable buffers. The queue and immutable pipelines are process-wide.
    static CONTEXT: RefCell<Option<Context>> = const { RefCell::new(None) };
    #[cfg(feature = "metal-timings")]
    static SAMPLE: Cell<Option<Sample>> = const { Cell::new(None) };
}

#[cfg(feature = "metal-trial")]
thread_local! {
    static CPU_LEAVES: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

/// Select the CPU authentication-path implementation on this signing thread.
#[cfg(feature = "metal-trial")]
pub fn use_cpu(enabled: bool) {
    CPU_LEAVES.set(enabled);
}

fn extent(width: usize) -> MTLSize {
    MTLSize {
        width,
        height: 1,
        depth: 1,
    }
}

impl Context {
    fn new(variant: Variant, group: usize) -> Result<(Self, Preparation), String> {
        if !matches!(group, 32 | 64 | 128) {
            return Err(format!("unsupported WOTS chain group size {group}"));
        }
        let runtime = MetalRuntime::global()?;
        let mut kernels = Vec::new();
        let mut pipelines = Vec::new();
        for &name in variant.names() {
            let start = Instant::now();
            let kernel = runtime.load_kernel(SOURCE, name)?;
            let setup = start.elapsed();
            let width = kernel.thread_execution_width();
            let max_threads = kernel.max_threads_per_group();
            let used = if name == "wots_finish" { FINAL_GROUP } else { group };
            if used > max_threads {
                return Err(format!("{name}: requested {used} threads, limit {max_threads}"));
            }
            pipelines.push(PipelineInfo {
                name,
                width,
                max_threads,
                setup,
            });
            kernels.push(kernel);
        }
        let start = Instant::now();
        let params = runtime.shared_buffer(60)?;
        let result = runtime.shared_buffer(CAPACITY * size_of::<Digest>())?;
        let ends = if variant == Variant::Fused {
            None
        } else {
            Some(runtime.private_buffer(CAPACITY * V * size_of::<Digest>())?)
        };
        let buffer_setup = start.elapsed();
        Ok((
            Self {
                variant,
                group,
                kernels,
                params,
                result,
                ends,
            },
            Preparation {
                device: runtime.device_name(),
                pipelines,
                buffer_setup,
            },
        ))
    }

    fn write_inputs(&self, pp: &PublicParam, seed: &SecretKey, first: LeafIndex, n: usize) -> Result<(), String> {
        if !(1..=CAPACITY).contains(&n) || first.checked_add((n - 1) as u32).is_none() {
            return Err(format!("invalid WOTS subtree first={first} count={n}"));
        }
        // SAFETY: the thread owns this 60-byte buffer and waited for its last submission.
        let params = unsafe { std::slice::from_raw_parts_mut(self.params.contents().cast::<u8>().as_ptr(), 60) };
        params[..N].copy_from_slice(pp);
        params[N..20].fill(0);
        params[20..52].copy_from_slice(seed);
        params[52..56].copy_from_slice(&first.to_le_bytes());
        params[56..].copy_from_slice(&(n as u32).to_le_bytes());
        Ok(())
    }

    fn clear_seed(&self) {
        // SAFETY: the signing thread owns the parameter buffer and the serial submission
        // has either completed or never started. Only the 32 seed bytes are sensitive.
        unsafe {
            let p = self.params.contents().cast::<u8>().as_ptr();
            for i in 20..52 {
                p.add(i).write_volatile(0);
            }
        }
    }

    fn leaves(
        &self,
        pp: &PublicParam,
        seed: &SecretKey,
        first: LeafIndex,
        n: usize,
    ) -> Result<(Vec<Digest>, GpuTimes), String> {
        self.write_inputs(pp, seed, first, n)?;
        // SAFETY: an empty prefix needs no resources.
        unsafe { self.run_prepared(n, Vec::new()) }
    }

    // SAFETY: the caller must meet metal_runtime::submit's requirements for the prefix.
    unsafe fn run_prepared(&self, n: usize, prefix: Vec<Dispatch<'_>>) -> Result<(Vec<Digest>, GpuTimes), String> {
        let buffer = |index, buffer| BufferBinding {
            index,
            buffer,
            offset: 0,
        };
        let intermediate = self.ends.as_ref().unwrap_or(&self.result);
        let chain_args = [buffer(0, &self.params), buffer(1, intermediate)];
        let leaf_args = [
            buffer(0, &self.params),
            buffer(1, intermediate),
            buffer(2, &self.result),
        ];

        let mut passes = prefix;
        passes.extend(self.kernels.iter().enumerate().map(|(i, kernel)| {
            let finish = self.variant != Variant::Fused && i + 1 == self.kernels.len();
            let grouped = i == 0 && self.variant != Variant::InterLeaf;
            let width = if grouped {
                n * self.group
            } else if finish || i == 0 {
                n
            } else {
                n * V
            };
            Dispatch {
                kernel,
                bindings: if finish { &leaf_args } else { &chain_args },
                grid: extent(width),
                group: extent(if finish { FINAL_GROUP } else { self.group }),
                threadgroup_bytes: if grouped { V * N } else { 0 },
            }
        }));
        // SAFETY: each WOTS pass has one writer per chain or leaf. The prefix uses
        // separate buffers, and the serial encoder completes it before WOTS starts.
        let submission = unsafe { metal_runtime::submit(&passes) };
        self.clear_seed();
        let gpu = submission?;
        // SAFETY: the command wrote exactly n initialized digests in leaf order into this CPU-visible buffer.
        let leaves =
            unsafe { std::slice::from_raw_parts(self.result.contents().cast::<Digest>().as_ptr(), n) }.to_vec();
        Ok((leaves, gpu))
    }
}

/// Configures the current signing thread and preallocates its subtree buffers.
///
/// # Errors
/// Returns the original device, shader, pipeline, buffer or group-size error.
pub fn prepare(variant: Variant, group: usize) -> Result<Preparation, String> {
    let (context, info) = Context::new(variant, group)?;
    CONTEXT.set(Some(context));
    Ok(info)
}

// Explicit preparation can select a different configuration for this signing thread.
const DEFAULT: (Variant, usize) = (Variant::InterLeaf, 32);

pub(crate) fn sign_leaves(pp: &PublicParam, seed: &SecretKey, first: LeafIndex, n: usize) -> Vec<Digest> {
    #[cfg(feature = "metal-trial")]
    if CPU_LEAVES.get() {
        return crate::wots::wots_public_leaves(pp, seed, first, n);
    }
    #[cfg(feature = "metal-timings")]
    let entry = Instant::now();
    #[cfg(feature = "metal-trial")]
    let ready = bundled::take(first, n);
    #[cfg(not(feature = "metal-trial"))]
    let ready: Option<(Vec<Digest>, GpuTimes)> = None;
    #[cfg(feature = "metal-timings")]
    let bundled = ready.is_some();
    let (leaves, _gpu) = ready.unwrap_or_else(|| {
        CONTEXT
            .with_borrow_mut(|slot| -> Result<_, String> {
                if slot.is_none() {
                    *slot = Some(Context::new(DEFAULT.0, DEFAULT.1)?.0);
                }
                slot.as_ref().unwrap().leaves(pp, seed, first, n)
            })
            .unwrap_or_else(|error| panic!("Metal signing authentication path: {error}"))
    });
    #[cfg(feature = "metal-timings")]
    {
        let host = entry.elapsed();
        let calls = 1 + SAMPLE.get().map_or(0, |s| s.calls);
        SAMPLE.set(Some(Sample {
            calls,
            host,
            gpu: _gpu,
            bundled,
            first,
            count: n,
        }));
    }
    leaves
}

#[cfg(feature = "metal-timings")]
pub fn take_sample() -> Option<Sample> {
    SAMPLE.take()
}

/// Checks each GPU leaf against the batched CPU implementation.
///
/// # Errors
/// Identifies the first incorrect leaf or a missing Metal configuration.
#[cfg(feature = "metal-timings")]
pub fn check_leaves(pp: &PublicParam, seed: &SecretKey, first: LeafIndex, n: usize) -> Result<(), String> {
    let (got, _) = CONTEXT.with_borrow(|slot| {
        slot.as_ref()
            .ok_or("Metal signing thread is not configured")?
            .leaves(pp, seed, first, n)
    })?;
    let expected = crate::wots::wots_public_leaves(pp, seed, first, n);
    match got.iter().zip(&expected).position(|(a, b)| a != b) {
        Some(i) => Err(format!(
            "Metal WOTS leaf {} differs: GPU {:02x?}, CPU {:02x?}",
            first + i as u32,
            got[i],
            expected[i]
        )),
        None => Ok(()),
    }
}

#[test]
#[ignore = "requires a Metal device"]
fn metal_default_expands_one_leaf_per_thread() {
    let pp = [7; N];
    let seed = [29; 32];
    let leaves = sign_leaves(&pp, &seed, 17, 33);
    CONTEXT.with_borrow(|slot| {
        let active = slot.as_ref().unwrap();
        assert_eq!((active.variant, active.group), (Variant::InterLeaf, 32));
    });
    assert_eq!(leaves, crate::wots::wots_public_leaves(&pp, &seed, 17, 33));
}

#[cfg(feature = "metal-trial")]
mod bundled;
#[cfg(feature = "metal-trial")]
pub(crate) use bundled::{submit_with_trial, with_subtree};

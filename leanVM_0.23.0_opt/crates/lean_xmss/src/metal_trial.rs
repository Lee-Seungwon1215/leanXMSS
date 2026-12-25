//! Least admissible WOTS+C randomizer on Metal. Each signing thread owns its buffers.
use std::cell::{Cell, RefCell};
use std::sync::Arc;
use std::time::Duration;
#[cfg(feature = "metal-timings")]
use std::time::Instant;

use crate::{DIGEST_INPUT_LEN, MAX_RANDOMIZER_TRIALS, RANDOMIZER_LEN, Randomizer, V, wots};
use metal_runtime::{Buffer, BufferBinding, Dispatch, Kernel, MTLBuffer, MTLSize, MetalRuntime};
const SOURCE: &str = concat!(
    include_str!("metal_common.metal"),
    "\n",
    include_str!("metal_trial/trial.metal")
);
const MAX_GROUPS: usize = 128;
mod sliced;
const DEFAULT: Config = Config {
    threads: 64,
    groups: 64,
    budget: Budget::Fixed(32),
};

pub(crate) fn default_search() -> bool {
    CONFIG.get() == Some(DEFAULT)
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Budget {
    Fixed(u32),
    Adaptive { target_ns: u64 },
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Config {
    pub threads: usize,
    pub groups: usize,
    pub budget: Budget,
}

#[derive(Clone, Copy, Default, Debug)]
pub struct Sample {
    pub candidate: Option<u64>,
    pub hashes: u64,
    /// Number of grid rounds in which at least one group did work.
    pub rounds: u64,
    pub group_rounds: u64,
    pub submissions: u64,
    /// Includes the first command's WOTS work when the leaves are bundled.
    pub gpu_ns: u64,
    /// With a shared submission this includes leaf generation.
    pub host: Duration,
    /// Groups with a hit in the final submission.
    pub hit_groups: usize,
}

struct Context {
    kernel: Arc<Kernel>,
    slice_kernel: Arc<Kernel>,
    fixed: Buffer,
    window: Buffer,
    groups: Buffer,
}

thread_local! {
    static CONFIG: Cell<Option<Config>> = const { Cell::new(Some(DEFAULT)) };
    static CONTEXT: RefCell<Option<Context>> = const { RefCell::new(None) };
    #[cfg(feature = "metal-timings")]
    static SAMPLE: Cell<Option<Sample>> = const { Cell::new(None) };
}

impl Context {
    fn new() -> Result<Self, String> {
        let runtime = MetalRuntime::global()?;
        Ok(Self {
            kernel: runtime.load_kernel(SOURCE, "least_trial_search")?,
            slice_kernel: runtime.load_kernel(SOURCE, "least_trial_slice")?,
            fixed: runtime.shared_buffer(28 * 8)?,
            window: runtime.shared_buffer(sliced::RANGE_BYTES)?,
            groups: runtime.shared_buffer(sliced::RESULT_BYTES)?,
        })
    }
}

pub struct PipelineInfo {
    pub device: String,
    pub width: usize,
    pub max_threads: usize,
}

/// Initialize the pipeline and buffers outside signing and return actual device limits.
pub fn pipeline() -> Result<PipelineInfo, String> {
    CONTEXT.with_borrow_mut(|slot| {
        if slot.is_none() {
            *slot = Some(Context::new()?);
        }
        let kernel = &slot.as_ref().unwrap().kernel;
        Ok(PipelineInfo {
            device: MetalRuntime::global()?.device_name(),
            width: kernel.thread_execution_width(),
            max_threads: kernel.max_threads_per_group(),
        })
    })
}

/// Set the signing thread's backend. None runs the original CPU search.
pub fn configure(cfg: Option<Config>) -> Result<(), String> {
    if let Some(config) = cfg {
        let info = pipeline()?;
        if config.threads == 0
            || config.threads > 256
            || config.threads > info.max_threads
            || !(1..=MAX_GROUPS).contains(&config.groups)
            || matches!(config.budget, Budget::Fixed(0) | Budget::Adaptive { target_ns: 0 })
        {
            return Err(format!(
                "unsupported Metal search {config:?}, pipeline limit {}",
                info.max_threads
            ));
        }
    }
    CONFIG.set(cfg);
    Ok(())
}

#[cfg(feature = "metal-timings")]
pub fn take_sample() -> Option<Sample> {
    SAMPLE.take()
}

fn extent(width: usize) -> MTLSize {
    MTLSize {
        width,
        height: 1,
        depth: 1,
    }
}

fn write_words<const N: usize>(buffer: &Buffer, words: &[u64; N]) {
    assert!(buffer.length() >= N * 8);
    // SAFETY: this thread owns the buffers and has waited for the preceding command.
    unsafe { std::ptr::copy_nonoverlapping(words.as_ptr(), buffer.contents().cast().as_ptr(), N) };
}

fn next_budget(previous: u32, gpu_ns: u64, target_ns: u64) -> u32 {
    let scale = (target_ns as f64 / gpu_ns.max(1000) as f64).clamp(0.25, 4.0);
    (f64::from(previous) * scale).clamp(1.0, (1 << 20) as f64) as u32
}

impl Context {
    fn search(
        &self,
        input: &[u8],
        base: &Randomizer,
        range: std::ops::Range<u64>,
        config: Config,
    ) -> Result<Sample, String> {
        if input.len() != DIGEST_INPUT_LEN
            || input[..RANDOMIZER_LEN] != [0; RANDOMIZER_LEN]
            || range.start > range.end
            || range.end > MAX_RANDOMIZER_TRIALS
        {
            return Err("invalid signing template or candidate interval".into());
        }
        let mut fixed = [0u64; 28];
        for (i, b) in keccak256::pad(input).enumerate() {
            fixed[i / 8] |= u64::from(b) << (8 * (i % 8));
        }
        // Three big-endian limbs. The high one is only two or four bytes.
        for (i, &b) in base.iter().rev().enumerate() {
            fixed[27 - i / 8] |= u64::from(b) << (8 * (i % 8));
        }
        write_words(&self.fixed, &fixed);
        if config == DEFAULT {
            return self.search_sliced(range);
        }
        // Custom grids and adaptive budgets retain the group-local search.
        let buffers = [&self.fixed, &self.window, &self.groups];
        let bindings: [_; 3] = std::array::from_fn(|index| BufferBinding {
            index,
            buffer: buffers[index],
            offset: 0,
        });
        let stride = (config.threads * config.groups) as u64;
        let threads = config.threads as u64;
        let pass = Dispatch {
            kernel: &self.kernel,
            bindings: &bindings,
            grid: extent(stride as usize),
            group: extent(config.threads),
            threadgroup_bytes: 0,
        };
        let mut sample = Sample::default();
        let mut start = range.start;
        let mut budget = match config.budget {
            Budget::Fixed(n) => n,
            Budget::Adaptive { .. } => 1,
        };
        while start < range.end {
            let end = (start + stride * u64::from(budget)).min(range.end);
            write_words(&self.window, &[start, end]);
            // SAFETY: all input buffers live until completion. Exactly one lane writes each group's result.
            let gpu = unsafe { metal_runtime::submit(std::slice::from_ref(&pass)) }?;
            if !(gpu.start.is_finite() && gpu.end.is_finite() && gpu.start > 0.0 && gpu.end > gpu.start) {
                return Err(format!("invalid GPU timestamps {}..{}", gpu.start, gpu.end));
            }
            let gpu_ns = ((gpu.end - gpu.start) * 1e9).round() as u64;
            // SAFETY: the completed command initialized all group records, including empty tail groups.
            let results = unsafe {
                std::slice::from_raw_parts(self.groups.contents().cast::<[u32; 2]>().as_ptr(), config.groups)
            };
            let span = end - start;
            sample.submissions += 1;
            sample.gpu_ns += gpu_ns;
            sample.candidate = results.iter().filter(|r| r[0] != 0).map(|r| u64::from(r[1])).min();
            if sample.candidate.is_some() || end == range.end {
                // All earlier windows were full, had no hit, and executed every lane. Account
                // for short or stopped groups only once, after the final command has completed.
                let prefix = start - range.start;
                sample.hashes = prefix;
                sample.rounds = prefix / stride;
                sample.group_rounds = prefix / threads;
                let mut longest = 0;
                for (g, &[found, candidate]) in results.iter().enumerate() {
                    let offset = g as u64 * threads;
                    let assigned = span / stride * threads + (span % stride).saturating_sub(offset).min(threads);
                    let mut tested = assigned;
                    if found != 0 {
                        let c = u64::from(candidate);
                        if found != 1 || !(start..end).contains(&c) || (c - start) % stride / threads != g as u64 {
                            return Err(format!("invalid Metal group result {g} {found} {c} in {start}..{end}"));
                        }
                        tested = assigned.min(((c - start) / stride + 1) * threads);
                        sample.hit_groups += 1;
                    }
                    sample.hashes += tested;
                    let rounds = tested.div_ceil(threads);
                    longest = longest.max(rounds);
                    sample.group_rounds += rounds;
                }
                sample.rounds += longest;
                break;
            }
            start = end;
            if let Budget::Adaptive { target_ns } = config.budget {
                budget = next_budget(budget, gpu_ns, target_ns);
            }
        }
        Ok(sample)
    }
}

/// Execute a bounded search with the configured GPU, for correctness checks on tail windows.
pub fn search_range(input: &[u8], base: &Randomizer, range: std::ops::Range<u64>) -> Result<Sample, String> {
    let config = CONFIG.get().ok_or("Metal trial search is disabled")?;
    CONTEXT.with_borrow_mut(|slot| {
        if slot.is_none() {
            *slot = Some(Context::new()?);
        }
        slot.as_ref().unwrap().search(input, base, range, config)
    })
}

type Outcome = Option<(u64, [u8; V])>;
type CpuSearch = fn(&[u8; DIGEST_INPUT_LEN], &Randomizer) -> Outcome;

pub(crate) fn sign_search(input: &[u8; DIGEST_INPUT_LEN], base: &Randomizer, cpu: CpuSearch) -> Outcome {
    #[cfg(feature = "metal-timings")]
    let timer = Instant::now();
    let (answer, _sample) = if CONFIG.get().is_some() {
        let sample = search_range(input, base, 0..MAX_RANDOMIZER_TRIALS)
            .unwrap_or_else(|err| panic!("Metal least_trial: {err}"));
        let result = sample.candidate.map(|c| {
            let mut block = *input;
            block[..RANDOMIZER_LEN].copy_from_slice(&wots::randomizer_plus(base, c));
            let x = wots::codeword(&keccak256::hash(&block)).expect("Metal returned an inadmissible randomizer");
            (c, x)
        });
        (result, sample)
    } else {
        let result = cpu(input, base);
        let candidate = result.map(|(c, _)| c);
        (
            result,
            Sample {
                candidate,
                hashes: candidate.map_or(MAX_RANDOMIZER_TRIALS, |c| (c + 1).next_multiple_of(64)),
                ..Sample::default()
            },
        )
    };
    #[cfg(feature = "metal-timings")]
    SAMPLE.set(Some(Sample {
        host: timer.elapsed(),
        .._sample
    }));
    answer
}

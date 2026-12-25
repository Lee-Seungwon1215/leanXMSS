//! The default signing grid checks ordered slices in one serial Metal command.
use super::{
    Budget, BufferBinding, Context, DEFAULT, Dispatch, MAX_GROUPS, MAX_RANDOMIZER_TRIALS, MTLBuffer, Sample, extent,
};
use std::ops::Range;

const SLICE: u64 = 16_384;
const SLICE_STRIDE: usize = 256;
const STRIDE: u64 = (DEFAULT.threads * DEFAULT.groups) as u64;
const WINDOW: u64 = match DEFAULT.budget {
    Budget::Fixed(n) => STRIDE * n as u64,
    Budget::Adaptive { .. } => panic!("the default window must be fixed"),
};
const RESULT_WORDS: usize = 1 + 2 * MAX_GROUPS;
// Custom searches reuse these buffers for one range and one pair of words per group.
pub(super) const RANGE_BYTES: usize = WINDOW.div_ceil(SLICE) as usize * SLICE_STRIDE;
pub(super) const RESULT_BYTES: usize = RESULT_WORDS * size_of::<u32>();
const _: () = assert!(MAX_GROUPS == 128 && MAX_RANDOMIZER_TRIALS == 1u64 << 32);
const _: () = assert!(WINDOW > 0 && SLICE.is_multiple_of(STRIDE) && DEFAULT.groups <= MAX_GROUPS);

impl Context {
    pub(super) fn search_sliced(&self, range: Range<u64>) -> Result<Sample, String> {
        let config = DEFAULT;
        let stride = STRIDE;
        let mut sample = Sample::default();
        let mut start = range.start;
        // These thread-local buffers are fully idle on entry and on each
        // subsequent iteration, since submit_with_trial always waits once.
        let ranges = self.window.contents().cast::<u8>().as_ptr();
        let result = self.groups.contents().cast::<u32>().as_ptr();
        while start < range.end {
            let end = (start + WINDOW).min(range.end);
            let count = (end - start).div_ceil(SLICE) as usize;
            // SAFETY: groups covers RESULT_WORDS, and each range record is
            // stored at a separate 256-byte aligned offset. No GPU access yet.
            unsafe {
                result.write_bytes(0, RESULT_WORDS);
                result.write(u32::MAX);
            }
            let mut args = Vec::with_capacity(count);
            for i in 0..count {
                let offset = i * SLICE_STRIDE;
                let begin = start + SLICE * i as u64;
                let limit = (begin + SLICE).min(end);
                // SAFETY: see above. TrialSlice is (ulong, ulong, uint, pad).
                unsafe {
                    let ptr = ranges.add(offset).cast::<u64>();
                    ptr.write(begin);
                    ptr.add(1).write(limit);
                    ptr.add(2).cast::<u32>().write(i as u32 + 1);
                }
                args.push([
                    BufferBinding {
                        index: 0,
                        buffer: &self.fixed,
                        offset: 0,
                    },
                    BufferBinding {
                        index: 1,
                        buffer: &self.window,
                        offset,
                    },
                    BufferBinding {
                        index: 2,
                        buffer: &self.groups,
                        offset: 0,
                    },
                ]);
            }
            let passes: Vec<_> = args
                .iter()
                .map(|bindings| Dispatch {
                    kernel: &self.slice_kernel,
                    bindings,
                    grid: extent(stride as usize),
                    group: extent(config.threads),
                    threadgroup_bytes: 0,
                })
                .collect();
            // SAFETY: count is at most WINDOW / SLICE. Each binding uses the matching
            // template, aligned range or shared output. The encoder executes passes in order.
            let gpu = unsafe { crate::metal_wots::submit_with_trial(passes) }?;
            if !(gpu.start.is_finite() && gpu.end.is_finite() && gpu.start > 0.0 && gpu.end > gpu.start) {
                return Err(format!("invalid slice GPU timestamps {gpu:?}"));
            }
            let gpu_ns = ((gpu.end - gpu.start) * 1e9).round() as u64;
            sample.submissions += 1;
            sample.gpu_ns += gpu_ns;
            // SAFETY: submission is complete. CPU writes resume in a later
            // iteration only after the last use of this bounded shared slice.
            let out = unsafe { std::slice::from_raw_parts(result, RESULT_WORDS) };
            let hits = &out[1..1 + config.groups];
            let visited = &out[1 + MAX_GROUPS..1 + MAX_GROUPS + config.groups];
            let used = u64::from(visited[0]);
            if used == 0
                || used > count as u64
                || !visited.iter().all(|&n| u64::from(n) == used)
                || hits.iter().any(|&n| n > 1)
            {
                return Err(format!("inconsistent slice workgroup records in {start}..{end}"));
            }
            let tested = (used * SLICE).min(end - start);
            sample.hashes += tested;
            sample.rounds += tested.div_ceil(stride);
            sample.group_rounds += tested.div_ceil(config.threads as u64);
            sample.hit_groups = hits.iter().filter(|&&n| n != 0).count();
            if sample.hit_groups > 0 {
                let c = u64::from(out[0]);
                if !(start + (used - 1) * SLICE..start + tested).contains(&c)
                    || hits[((c - start) % stride) as usize / config.threads] == 0
                {
                    return Err(format!("invalid slice candidate {c} in {start}..{end} slice {used}"));
                }
                sample.candidate = Some(c);
                break;
            }
            if tested != end - start || out[0] != u32::MAX {
                return Err(format!("incomplete slice search without a hit in {start}..{end}"));
            }
            start = end;
        }
        Ok(sample)
    }
}

#[cfg(feature = "metal-timings")]
#[test]
#[ignore = "requires a Metal device"]
fn metal_default_slices_and_bundles_on_retry() {
    use crate::{LeanXmssExpandedSecretKey, Message, SIG_SIZE, metal_wots, sign, verify};

    let mut seed = [0x35; 32];
    seed[..8].fill(0);
    seed[8..12].copy_from_slice(&(SIG_SIZE as u32).to_le_bytes());
    let key = LeanXmssExpandedSecretKey::pruned(&seed, 0..=1023).unwrap();
    // This test input needs more than one search submission in each parameter set.
    let i = 100_032usize;
    let mut message: Message = std::array::from_fn(|j| (j * 17 + 37 * i + 23) as u8);
    message[..8].copy_from_slice(&(i as u64).to_le_bytes());
    let gpu = sign(&key, &message, 381);
    let trial = super::take_sample().unwrap();
    let leaves = metal_wots::take_sample().unwrap();
    let c = trial.candidate.unwrap();
    assert!(c >= WINDOW);
    assert_eq!(trial.submissions, c / WINDOW + 1);
    assert_eq!(trial.hashes, (c + 1).next_multiple_of(SLICE));
    assert!(leaves.bundled);
    assert_eq!((leaves.first, leaves.count, leaves.calls), (0, 1024, 1));
    assert!(verify(&key.public_key(), &message, &gpu));

    super::configure(None).unwrap();
    metal_wots::use_cpu(true);
    let cpu = sign(&key, &message, 381);
    assert_eq!(cpu.to_bytes(), gpu.to_bytes());
    assert_eq!(super::take_sample().unwrap().candidate, Some(c));
    assert!(metal_wots::take_sample().is_none());
}

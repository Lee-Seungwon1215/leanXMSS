//! One signing call owns the staged subtree, including across search retries.
use super::{
    CAPACITY, CONTEXT, CPU_LEAVES, Context, DEFAULT, Digest, Dispatch, GpuTimes, LeafIndex, PublicParam, SchemeSeed,
};
use std::cell::RefCell;
use std::ops::RangeInclusive;

enum Pending {
    Idle,
    Ready(LeafIndex),
    Complete(LeafIndex, Vec<Digest>, GpuTimes),
}

thread_local! {
    static PENDING: RefCell<Pending> = const { RefCell::new(Pending::Idle) };
}

struct Scope;

impl Drop for Scope {
    fn drop(&mut self) {
        // A failure before submission must not leave a staged seed or stale leaves
        // for the next signing operation on this thread.
        if let Pending::Ready(_) = PENDING.replace(Pending::Idle) {
            CONTEXT.with_borrow(|slot| {
                if let Some(ctx) = slot {
                    ctx.clear_seed();
                }
            });
        }
    }
}

pub(crate) fn with_subtree<R>(
    pp: &PublicParam,
    seed: &SchemeSeed,
    under: RangeInclusive<LeafIndex>,
    sign: impl FnOnce() -> R,
) -> R {
    if CPU_LEAVES.get() || !crate::metal_trial::default_search() || under.clone().count() != CAPACITY {
        return sign();
    }
    let first = *under.start();
    assert!(
        PENDING.with_borrow(|p| matches!(p, Pending::Idle)),
        "nested Metal signing"
    );
    let _scope = Scope;
    PENDING.set(Pending::Ready(first));
    CONTEXT
        .with_borrow_mut(|slot| -> Result<(), String> {
            if slot.is_none() {
                *slot = Some(Context::new(DEFAULT.0, DEFAULT.1)?.0);
            }
            slot.as_ref().unwrap().write_inputs(pp, seed, first, CAPACITY)
        })
        .expect("Metal WOTS inputs");
    let result = sign();
    assert!(
        PENDING.with_borrow(|p| matches!(p, Pending::Idle)),
        "unused Metal subtree"
    );
    result
}

/// # Safety
/// The trial passes must meet the buffer and synchronization requirements of
/// `metal_runtime::submit` and use buffers disjoint from the WOTS buffers.
pub(crate) unsafe fn submit_with_trial(passes: Vec<Dispatch<'_>>) -> Result<GpuTimes, String> {
    PENDING.with_borrow_mut(|slot| {
        if let Pending::Ready(first) = *slot {
            // SAFETY: the caller supplies the trial prefix. The active scope initialized the full subtree.
            let (leaves, gpu) =
                CONTEXT.with_borrow(|ctx| unsafe { ctx.as_ref().unwrap().run_prepared(CAPACITY, passes) })?;
            *slot = Pending::Complete(first, leaves, gpu);
            Ok(gpu)
        } else {
            // SAFETY: the same contract applies to retries and standalone searches.
            unsafe { metal_runtime::submit(&passes) }
        }
    })
}

pub(super) fn take(first: LeafIndex, n: usize) -> Option<(Vec<Digest>, GpuTimes)> {
    PENDING.with_borrow_mut(|slot| match slot {
        Pending::Idle => None,
        Pending::Ready(_) => panic!("Metal trial did not submit the subtree"),
        Pending::Complete(row, leaves, gpu) => {
            assert_eq!((*row, leaves.len()), (first, n));
            let result = (std::mem::take(leaves), *gpu);
            *slot = Pending::Idle;
            Some(result)
        }
    })
}

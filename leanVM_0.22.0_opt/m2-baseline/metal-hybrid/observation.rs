//! Probe at the guided range boundary. Each slot has exactly one worker writer.
//! Read/reset from the driver only between joined dispatches. Audit is preflight only.
use std::{
    sync::{
        OnceLock,
        atomic::{AtomicUsize as A, Ordering::Relaxed},
    },
    time::Instant,
};
static CLOCK: OnceLock<Instant> = OnceLock::new();
pub fn origin() -> Instant {
    *CLOCK.get_or_init(Instant::now)
}
pub fn ns(i: Instant) -> usize {
    i.duration_since(origin()).as_nanos() as usize
}
pub fn now() -> usize {
    ns(Instant::now())
}
static MODE: A = A::new(0);
static PHASE: A = A::new(0);
pub const STAGES: usize = 6;
pub const LABELS: [&str; STAGES] = ["cpu_verify", "pre", "pack", "classify", "leaf", "path"];
#[repr(align(128))]
struct Slot {
    count: A,
    first: A,
    last: A,
    busy: A,
    claims: A,
}
impl Slot {
    const fn new() -> Self {
        Self {
            count: A::new(0),
            first: A::new(0),
            last: A::new(0),
            busy: A::new(0),
            claims: A::new(0),
        }
    }
}
static SLOTS: [[Slot; 8]; STAGES] = [const { [const { Slot::new() }; 8] }; STAGES];
static VISITS: [[A; 2048]; STAGES] = [const { [const { A::new(0) }; 2048] }; STAGES];
pub fn index() -> usize {
    super::WORKER_ID.get()
}
pub fn workers() -> usize {
    super::pool().workers.len()
}
pub fn reset(detail: bool, audit: bool) {
    origin();
    MODE.store(if audit { 2 } else { detail as usize }, Relaxed);
    phase(0);
    for i in 0..STAGES {
        for slot in &SLOTS[i] {
            for a in [&slot.count, &slot.first, &slot.last, &slot.busy, &slot.claims] {
                a.store(0, Relaxed);
            }
        }
        if audit {
            for a in &VISITS[i] {
                a.store(0, Relaxed);
            }
        }
    }
}
pub fn phase(s: usize) {
    PHASE.store(s, Relaxed)
}
pub fn check(s: usize, count: usize) {
    for (j, x) in VISITS[s].iter().enumerate() {
        assert_eq!(x.load(Relaxed), usize::from(j < count), "stage {s} slot {j}");
    }
}
pub fn get(s: usize, id: usize) -> [usize; 5] {
    let x = &SLOTS[s][id];
    [&x.count, &x.first, &x.last, &x.busy, &x.claims].map(|v| v.load(Relaxed))
}
pub(crate) fn claim(a: usize, b: usize, f: &impl Fn(usize, usize)) {
    let phase = PHASE.load(Relaxed);
    let mode = MODE.load(Relaxed);
    let slot = &SLOTS[phase][index()];
    slot.count.store(slot.count.load(Relaxed) + (b - a), Relaxed);
    if mode == 0 {
        f(a, b);
        return;
    }
    if mode == 2 {
        for i in a..b {
            assert_eq!(VISITS[phase][i].fetch_add(1, Relaxed), 0);
        }
    }
    let start = now();
    f(a, b);
    let stop = now();
    if slot.first.load(Relaxed) == 0 {
        slot.first.store(start, Relaxed)
    }
    slot.last.store(stop, Relaxed);
    slot.busy.store(slot.busy.load(Relaxed) + stop - start, Relaxed);
    slot.claims.store(slot.claims.load(Relaxed) + 1, Relaxed);
}

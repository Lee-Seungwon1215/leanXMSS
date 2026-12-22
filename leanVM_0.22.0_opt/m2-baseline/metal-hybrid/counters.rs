//! Read on the one submitting thread. No internal wall clocks in latency mode.
use std::{cell::Cell, time::Instant};
#[derive(Default, Clone, Copy, Debug)]
pub struct Record {
    pub dispatch: usize,
    pub submit: usize,
    pub wait: usize,
    pub t3: Option<Instant>,
    pub t4: Option<Instant>,
    pub detail: bool,
}
thread_local! {static LOG:Cell<Record>=Cell::new(Record::default());}
pub fn reset(detail: bool) {
    LOG.set(Record {
        detail,
        ..Record::default()
    })
}
pub fn get() -> Record {
    LOG.get()
}
pub(crate) fn dispatch() {
    let mut r = get();
    r.dispatch += 1;
    LOG.set(r);
}
pub(crate) fn commit() {
    let mut r = get();
    if r.detail {
        r.t3 = Some(Instant::now())
    }
    r.submit += 1;
    LOG.set(r);
}
pub(crate) fn wait() {
    let mut r = get();
    if r.detail {
        r.t4 = Some(Instant::now())
    }
    r.wait += 1;
    LOG.set(r);
}

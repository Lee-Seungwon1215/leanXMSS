//! Optional stage timings for the native verifier benchmark.

use std::{sync::OnceLock, time::Instant};

type Sink = fn(&'static [&'static str], Instant, Instant);
static SINK: OnceLock<Sink> = OnceLock::new();

/// Sends completed intervals to the calling benchmark.
pub fn set_sink(sink: Sink) {
    SINK.set(sink).expect("install the stage clock once");
}

pub(crate) struct Interval(&'static [&'static str], Instant);

pub(crate) fn enter(path: &'static [&'static str]) -> Option<Interval> {
    SINK.get().map(|_| Interval(path, Instant::now()))
}

impl Drop for Interval {
    fn drop(&mut self) {
        (SINK.get().unwrap())(self.0, self.1, Instant::now());
    }
}

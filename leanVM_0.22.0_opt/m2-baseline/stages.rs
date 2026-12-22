//! Wall-clock intervals of tracing spans inside one measured operation.

use std::{collections::BTreeMap, sync::{Mutex, OnceLock, atomic::{AtomicBool, Ordering}}, thread::{self, ThreadId}, time::Instant};
use tracing::{Id, Subscriber, span::Attributes};
use tracing_subscriber::{Layer, layer::{Context, SubscriberExt}, registry::LookupSpan};

struct Clock;
struct Stamp { start: Instant, path: Vec<&'static str>, thread: ThreadId }
struct Event { stamp: Stamp, end: Instant }
static ACTIVE: AtomicBool = AtomicBool::new(false);
static EVENTS: Mutex<Vec<Event>> = Mutex::new(Vec::new());
static DRIVER: OnceLock<ThreadId> = OnceLock::new();
static DIRECT: OnceLock<bool> = OnceLock::new();

impl<S: Subscriber + for<'a> LookupSpan<'a>> Layer<S> for Clock {
    fn on_new_span(&self, _: &Attributes<'_>, id: &Id, ctx: Context<'_, S>) {
        if !ACTIVE.load(Ordering::Relaxed) { return; }
        let span = ctx.span(id).unwrap();
        let mut path: Vec<_> = span.scope().from_root().map(|s| s.name()).collect();
        if DIRECT.get() == Some(&true) && path.first() != Some(&"Dispatch and join direct verification") {
            path.insert(0, "Dispatch and join direct verification");
        }
        span.extensions_mut().insert(Stamp {start: Instant::now(), path, thread: thread::current().id()});
    }
    fn on_close(&self, id: Id, ctx: Context<'_, S>) {
        let end = Instant::now();
        if let Some(stamp) = ctx.span(&id).unwrap().extensions_mut().remove::<Stamp>() {
            EVENTS.lock().unwrap().push(Event {stamp, end});
        }
    }
}
pub fn init(op: super::Op) {
    DRIVER.set(thread::current().id()).unwrap();
    DIRECT.set(op == super::Op::Direct).unwrap();
    if op == super::Op::ProofVerify {
        verifier::stage_clock::set_sink(|suffix, start, end| {
            if ACTIVE.load(Ordering::Relaxed) {
                let mut path = vec!["Verify VM proof"];
                path.extend_from_slice(suffix);
                let stamp = Stamp { start, path, thread: thread::current().id() };
                EVENTS.lock().unwrap().push(Event { stamp, end });
            }
        });
    }
    tracing::subscriber::set_global_default(tracing_subscriber::registry().with(Clock)).unwrap();
}
pub fn begin() { ACTIVE.store(true, Ordering::Release); }

pub fn finish(trial: usize, start: Instant, end: Instant) {
    ACTIVE.store(false, Ordering::Release);
    let mut groups: BTreeMap<_, Vec<_>> = BTreeMap::new();
    for event in EVENTS.lock().unwrap().drain(..) {
        groups.entry(event.stamp.path).or_default().push((event.stamp.start.max(start),event.end.min(end),event.stamp.thread));
    }
    for (path, mut intervals) in groups {
        intervals.sort_unstable_by_key(|i| i.0);
        let workers = intervals.iter().any(|i| Some(&i.2) != DRIVER.get());
        let mut used = 0;
        let mut last = start;
        for &(a,b,_) in &intervals {
            used += b.saturating_duration_since(last.max(a)).as_nanos();
            last = last.max(b);
        }
        let (elapsed,kind) = if workers {
            (last.saturating_duration_since(intervals[0].0).as_nanos(), "parallel envelope")
        } else {(used, "union")};
        println!("STAGE\t{trial}\t{}\t{}\t{}\t{kind}\t{}",path.join(" / "), elapsed,(end-start).as_nanos(),intervals.len());
    }
}

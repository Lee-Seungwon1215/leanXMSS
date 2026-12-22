//! Single release executable for all six direct verification paths.
use lean_xmss::{
    LeanXmssPublicKey as Public, LeanXmssSignature as Sig, PUB_KEY_SIZE, SIG_SIZE,
    metal_chains::{
        self as m, Ends, Input, Variant, Vote,
        hybrid::{self as h, Scratch, Stamps, Switch},
    },
    verify,
};
use metal_runtime::counters;
use parallel::observation as obs;
use std::{
    collections::HashSet,
    fs,
    hint::black_box,
    io::{self, BufRead, BufWriter, Write},
    path::Path,
    time::Instant,
};
#[global_allocator]
static ALLOCATOR: allocator::Jemalloc = allocator::Jemalloc;
const NS: [usize; 5] = [128, 256, 512, 1024, 2048];
const TS: [usize; 6] = [0, 64, 32, 128, 256, 512];
// FIXTURE_HELPERS
fn jobs(votes: &[Vote]) -> usize {
    votes
        .iter()
        .filter_map(Input::from_vote)
        .map(|v| {
            assert_eq!(v.digits().iter().map(|&d| 3usize - d as usize).sum::<usize>(), 59);
            v.digits().iter().filter(|&&d| d < 3).count()
        })
        .sum()
}
fn check_counts(gpu: bool, threads: usize) -> u64 {
    let r = counters::get();
    let count = usize::from(gpu && threads != 0);
    assert_eq!([r.dispatch, r.submit, r.wait], [count; 3]);
    match (m::take_sample(), count) {
        (None, 0) => 0,
        (Some(s), 1) if s.threads == threads && s.gpu_ns > 0 => s.gpu_ns,
        (s, _) => panic!("unexpected path {s:?}"),
    }
}
fn audit_case(v: &[Vote], expected: &[bool], ends: &[Option<Ends>], w: usize, t: usize, scratch: &mut Scratch) {
    let n = v.len();
    let threads = jobs(v);
    obs::reset(false, true);
    counters::reset(false);
    let mut st = Stamps::default();
    let actual = if t == 0 {
        let a = h::cpu(v);
        obs::check(0, n);
        a
    } else if w == 1 {
        m::verify_batch(v).unwrap()
    } else {
        let a = h::parallel_sorted::<false, true>(v, scratch, &mut st, ends).unwrap();
        for p in 1..=5 {
            obs::check(p, if p == 3 { n.div_ceil(16) } else { n });
        }
        a
    };
    assert_eq!(expected, actual);
    check_counts(t > 0, threads);
    if w == 1 && t > 0 {
        // Independently observe the original compact recovery output before leaf hashing.
        let inputs: Vec<_> = v.iter().filter_map(Input::from_vote).collect();
        let mut got = vec![[[0; 16]; 64]; inputs.len()];
        counters::reset(false);
        m::recover(&inputs, &mut got).unwrap();
        assert!(ends.iter().flatten().eq(got.iter()));
        check_counts(true, threads);
    }
    // Also exercise the actual latency path and instrumented path on the same inputs.
    if t > 0 && threads > 0 {
        for detail in [false, true] {
            counters::reset(detail);
            obs::reset(detail, false);
            let mut s = Stamps::default();
            let b = match (w, detail) {
                (1, false) => m::verify_batch(v),
                (1, true) => h::profile_serial(&mut s, v),
                (_, false) => h::parallel_sorted::<false, false>(v, scratch, &mut s, &[]),
                (_, true) => h::parallel_sorted::<true, false>(v, scratch, &mut s, &[]),
            }
            .unwrap();
            assert_eq!(b, expected);
            check_counts(true, threads);
        }
    }
}
fn audit(out: &Path, all: &[Vote], w: usize, limit: usize, switch: &mut Switch, scratch: &mut Scratch) {
    switch.select(0);
    let kat = known();
    let expect: Vec<_> = (0..12).map(|i| i == 0).collect();
    assert_eq!(kat.iter().map(valid).collect::<Vec<_>>(), expect);
    assert!(kat[10..].iter().all(|x| Input::from_vote(x).is_none()));
    assert!(all.iter().all(valid));
    let ends = h::reference(all);
    assert!(ends.iter().all(Option::is_some));
    let mut f = fs::File::create(out.join(format!("audit-{w}.csv"))).unwrap();
    writeln!(f,"n,w,t,good,ends_compared,chains,hashes,active_jobs,kat_rejects,mixed_rejects,empty,all_invalid,tail,job_order,coverage,accepted,ok").unwrap();
    for t in TS.into_iter().filter(|&t| t <= limit) {
        switch.select(t);
        audit_case(&[], &[], &[], w, t, scratch);
        audit_case(&kat[10..], &[false, false], &h::reference(&kat[10..]), w, t, scratch);
        audit_case(&kat, &expect, &h::reference(&kat), w, t, scratch);
        for n in [1, 3, 7, 17, 129, 513] {
            audit_case(&all[..n], &vec![true; n], &ends[..n], w, t, scratch);
        }
        if t > 0 {
            assert_ne!(jobs(&all[..1]) % t, 0);
        }
        for n in NS {
            let v = &all[..n];
            audit_case(v, &vec![true; n], &ends[..n], w, t, scratch);
            let mut mixed = v.to_vec();
            let mut e = vec![true; n];
            for j in 1..12 {
                let k = (j * 37) % n;
                mixed[k] = kat[j].clone();
                e[k] = false;
            }
            mixed[0].1[4] ^= 1;
            e[0] = false;
            let oracle = h::reference(&mixed);
            audit_case(&mixed, &e, &oracle, w, t, scratch);
            let j = jobs(v);
            writeln!(
                f,
                "{n},{w},{t},{n},{},{},{},{j},11,12,true,true,true,{},{},{n},true",
                if t == 0 { 0 } else { n * 64 },
                n * 64,
                n * 59,
                if t > 0 && w > 1 { "checked" } else { "original" },
                if t == 0 || w > 1 { "once" } else { "serial" }
            )
            .unwrap();
        }
    }
    println!(
        "PASS W={w} CPU and Sorted. 2048 different keys. Mixed, KAT, invalid, empty, tails and ordered ends checked"
    );
}
fn output(path: &Path, name: &str, w: usize, header: &str) -> BufWriter<fs::File> {
    let mut f = BufWriter::new(fs::File::create(path.join(format!("{name}-{w}.csv"))).unwrap());
    writeln!(f, "{header}").unwrap();
    f
}
fn measure(out: &Path, votes: &[Vote], w: usize, limit: usize, switch: &mut Switch, scratch: &mut Scratch) {
    let expected = NS.map(|n| jobs(&votes[..n]));
    let mut raw = output(
        out,
        "trials",
        w,
        "phase,n,w,t,trial,created,spawned,active,mask,control_worker,nested,dispatch,submit,wait,failure,fallback,accepted,chains,hashes,active_jobs,gpu_ns,t0_ns,t7_ns,verify_ns",
    );
    let mut stages = output(
        out,
        "spans",
        w,
        "phase,n,w,t,trial,t0_ns,t1_ns,t2_ns,t3_ns,t4_ns,t5_ns,t6_ns,t7_ns,pre,pack,classify,submit,wait,read,leaf,path,assemble,gpu,verify,sort_merge,pack_end_ns,classify_workers_end_ns,leaf_end_ns",
    );
    let mut workers = output(
        out,
        "workers",
        w,
        "phase,n,w,t,trial,stage,worker,tasks,first_ns,last_ns,busy_ns,claims,cpu_pre,cpu_chain,cpu_leaf,cpu_path",
    );
    let mut control = output(out, "control", w, "n,w,gpu,trial,dispatches,no_hash_ns");
    println!("READY {w} {limit}");
    for line in io::stdin().lock().lines() {
        let line = line.unwrap();
        if line == "stop" {
            break;
        }
        let pieces: Vec<_> = line.split_whitespace().collect();
        let phase = pieces[0];
        let [n, t, id] = [1, 2, 3].map(|i| pieces[i].parse::<usize>().unwrap());
        let detail = phase == "detail";
        let gpu = t > 0;
        assert!(TS.contains(&t) && t <= limit);
        let idx = NS.iter().position(|&k| k == n).unwrap();
        let v = black_box(&votes[..n]);
        switch.select(t);
        counters::reset(detail);
        obs::reset(detail, false);
        if phase == "control" {
            let a = obs::now();
            h::scheduling_control(n, gpu);
            let dt = obs::now() - a;
            writeln!(
                control,
                "{n},{w},{},{id},{},{dt}",
                usize::from(gpu),
                if !gpu {
                    1
                } else if w == 1 {
                    0
                } else {
                    5
                }
            )
            .unwrap();
            println!("OK {dt}");
            continue;
        }
        let mut st = Stamps::default();
        let mut cpu_events = vec![];
        st.t[0] = obs::now();
        let result = match (gpu, w, detail) {
            (false, _, false) => h::cpu(v),
            (false, _, true) => {
                cpu_events = h::cpu_detail(v);
                cpu_events.iter().map(|e| e.0).collect()
            }
            (true, 1, false) => m::verify_batch(v).unwrap(),
            (true, 1, true) => h::profile_serial(&mut st, v).unwrap(),
            (true, _, false) => h::parallel_sorted::<false, false>(v, scratch, &mut st, &[]).unwrap(),
            (true, _, true) => h::parallel_sorted::<true, false>(v, scratch, &mut st, &[]).unwrap(),
        };
        if detail && !gpu {
            st.t[6] = obs::now();
        }
        let ok = black_box(result.iter().all(|x| *x));
        st.t[7] = obs::now();
        let dt = st.t[7] - st.t[0];
        assert!(ok && result.len() == n && dt > 0);
        let gpu_ns = check_counts(gpu, expected[idx]);
        let c = counters::get();
        let mut mask = 0u32;
        let mut per_cpu = [[0usize; 4]; 8];
        for (_, id, times) in &cpu_events {
            for j in 0..4 {
                per_cpu[*id][j] += times[j];
            }
        }
        let key = format!("{phase},{n},{w},{t},{id}");
        if gpu && w == 1 {
            mask = 1;
        } else {
            let range = if gpu { 1..6 } else { 0..1 };
            for s in range {
                let mut assignments = 0;
                for k in 0..w {
                    let [count, first, last, busy, claims] = obs::get(s, k);
                    assignments += count;
                    if count > 0 {
                        mask |= 1 << k;
                    }
                    if detail {
                        let [a, b, d, e] = per_cpu[k];
                        writeln!(
                            workers,
                            "{key},{},{k},{count},{first},{last},{busy},{claims},{a},{b},{d},{e}",
                            obs::LABELS[s]
                        )
                        .unwrap();
                    }
                }
                assert_eq!(assignments, if s == 3 { n.div_ceil(16) } else { n });
            }
        }
        assert!(mask > 0);
        writeln!(
            raw,
            "{key},{},{},{},{mask},0,false,{},{},{},false,false,{n},{},{},{},{gpu_ns},{},{},{dt}",
            obs::workers(),
            w - 1,
            mask.count_ones(),
            c.dispatch,
            c.submit,
            c.wait,
            n * 64,
            n * 59,
            if gpu { expected[idx] } else { 0 },
            st.t[0],
            st.t[7]
        )
        .unwrap();
        if gpu && detail {
            st.t[3] = obs::ns(c.t3.unwrap());
            st.t[4] = obs::ns(c.t4.unwrap());
            assert!(st.t.windows(2).all(|p| p[1] >= p[0]));
            let [a, b, d, e, f, g, k, z] = st.t;
            let (sort, leaf) = if w == 1 {
                (st.serial_classify, st.serial_leaf)
            } else {
                (d - st.pack_end, st.leaf_end - g)
            };
            let spans = [
                b - a,
                d - b - sort,
                sort,
                e - d,
                f - e,
                g - f,
                leaf,
                k - g - leaf,
                z - k,
            ];
            assert_eq!(spans.iter().sum::<usize>(), dt);
            if w == 1 {
                for (label, u, r) in [("pre", a, b), ("pack_sort", b, d), ("leaf_path", g, k)] {
                    writeln!(workers, "{key},{label},0,{n},{u},{r},{},1,0,0,0,0", r - u).unwrap();
                }
            }
            let csv = |x: &[usize]| x.iter().map(|v| v.to_string()).collect::<Vec<_>>().join(",");
            let extra = if w > 1 {
                csv(&[
                    d - st.classify_workers_end,
                    st.pack_end,
                    st.classify_workers_end,
                    st.leaf_end,
                ])
            } else {
                ",,,".into()
            };
            writeln!(stages, "{key},{},{},{gpu_ns},{dt},{extra}", csv(&st.t), csv(&spans)).unwrap();
        }
        raw.flush().unwrap();
        println!("OK {dt}");
    }
}
fn main() {
    let args: Vec<String> = std::env::args().collect();
    let out = Path::new(&args[1]);
    let w = args[2].parse::<usize>().unwrap();
    assert!([1, 4, 8].contains(&w));
    let init = Instant::now();
    parallel::set_num_threads(w);
    parallel::init();
    assert_eq!(w, parallel::num_threads());
    assert_eq!(w, obs::workers());
    let pool_ns = init.elapsed().as_nanos();
    let buf = fs::read(out.join("inputs.bin")).unwrap();
    let all = votes(&buf);
    let v = &all[11..];
    assert_eq!(v.len(), 2048);
    assert_eq!(v.iter().map(|r| r.0).collect::<HashSet<_>>().len(), 2048);
    assert!(v.iter().all(|r| r.1 == v[0].1 && r.2.leaf_index() == 0));
    let lines = fs::read_to_string(out.join("expected.txt")).unwrap();
    for (n, k) in NS.into_iter().zip(lines.lines().skip(11)) {
        assert_eq!(hex(&keccak256::hash(&buf[11 * 1620..(11 + n) * 1620])), k);
    }
    let a = Instant::now();
    let info = m::pipeline(Variant::Sorted).unwrap();
    assert_eq!(info.device, "Apple M2");
    assert_eq!(info.kernel, "verify_indexed");
    let mut switch = Switch::prepare(info.limit).unwrap();
    let mut scratch = Scratch::new(2048);
    let gpu_ns = a.elapsed().as_nanos();
    fs::write(out.join(format!("device-{}-{w}.csv",args[3])),format!("device,kernel,width,limit,pool_init_ns,pipeline_buffers_ns,workers,created_background,control_worker,nested\n{},{},{},{},{pool_ns},{gpu_ns},{w},{},0,false\n",info.device,info.kernel,info.width,info.limit,w-1)).unwrap();
    match args[3].as_str() {
        "audit" => audit(out, v, w, info.limit, &mut switch, &mut scratch),
        "measure" => measure(out, v, w, info.limit, &mut switch, &mut scratch),
        _ => panic!("bad mode"),
    }
}

use h::post::{self, Plan, Pool, Stats};
fn decode(line: &str, p: &Pool) -> (usize, Plan) {
    let l: Vec<_> = line.split_whitespace().collect();
    (
        l[0].parse().unwrap(),
        p.plan(l[1], [2, 3, 4, 5].map(|i| l[i].parse().unwrap()), l[6]),
    )
}
fn new_cases(out: &Path, batch: &[Vote]) -> Vec<(String, Vec<Vote>)> {
    use lean_xmss::{LeanXmssExpandedSecretKey as Key, sign};
    let kat = known();
    assert_eq!(
        kat.iter().map(valid).collect::<Vec<_>>(),
        (0..12).map(|i| i == 0).collect::<Vec<_>>()
    );
    assert!(kat[10..].iter().all(|x| Input::from_vote(x).is_none()));
    let mut indices = vec![0, 1, 2, 3, 1023, 1024, 0x7fffffff, 0x80000000, 0x80000001, u32::MAX];
    let mut next = 0x6a09e667u32;
    for _ in 0..8 {
        next ^= next << 13;
        next ^= next >> 17;
        next ^= next << 5;
        indices.push(next);
    }
    let mut edge = vec![];
    let mut bytes = vec![];
    for (i, &idx) in indices.iter().enumerate() {
        let seed = std::array::from_fn(|j| (17 * i + 23 * j + 7) as u8);
        let msg = std::array::from_fn(|j| (13 * i + 37 * j + 9) as u8);
        let sk = Key::pruned(&seed, idx..=idx).unwrap();
        let x = (sk.public_key(), msg, sign(&sk, &msg, idx));
        assert!(valid(&x));
        bytes.extend(x.0.to_bytes());
        bytes.extend(x.1);
        bytes.extend(x.2.to_bytes());
        edge.push(x);
    }
    let fixture = out.join("edge-votes.bin");
    if fixture.exists() {
        assert_eq!(fs::read(fixture).unwrap(), bytes);
    } else {
        fs::write(fixture, &bytes).unwrap();
        fs::write(out.join("edge-indices.txt"), format!("{indices:?}\n")).unwrap();
    }
    let mut bad = kat[1..].to_vec();
    let mut mid = batch[1].clone();
    let mut sig = mid.2.to_bytes();
    sig[4 + 16 + 1024 + 16 * 16 + 7] ^= 128;
    mid.2 = Sig::from_bytes(&sig);
    bad.push(mid);
    let mut wrong = batch[7].clone();
    wrong.0 = batch[11].0;
    bad.push(wrong);
    assert!(bad.iter().all(|x| !valid(x)));
    let mut mixed = vec![];
    for i in 0..bad.len() {
        mixed.push(edge[i].clone());
        mixed.push(bad[i].clone());
    }
    mixed.push(batch[5].clone());
    let mut cases = vec![
        ("official".into(), kat),
        ("indices".into(), edge),
        ("invalid".into(), bad.clone()),
        ("bad_sum".into(), bad[9..11].to_vec()),
        ("mixed".into(), mixed),
        ("empty".into(), vec![]),
    ];
    for n in [1, 3, 7, 17, 129, 513] {
        let mut v = batch[..n].to_vec();
        if n > 1 {
            v[n - 1] = bad[11].clone();
        }
        cases.push((format!("tail{n}"), v));
    }
    cases
}
struct Case {
    name: String,
    v: Vec<Vote>,
    answers: Vec<bool>,
    oracle: post::Oracle,
    threads: usize,
}
impl Case {
    fn new(name: String, v: Vec<Vote>) -> Self {
        let answers: Vec<_> = v.iter().map(valid).collect();
        let oracle = post::oracle(&v);
        for (i, x) in oracle.iter().enumerate() {
            assert_eq!(
                answers[i],
                x.as_ref()
                    .is_some_and(|q| q.2[31].as_slice() == &v[i].0.to_bytes()[..16])
            );
        }
        let threads = jobs(&v);
        Self {
            name,
            v,
            answers,
            oracle,
            threads,
        }
    }
}
fn audit(out: &Path, pool: &Pool, sw: &mut Switch, scratch: &mut Scratch, batch: &[Vote], w: usize) {
    sw.select(0);
    let mut tests: Vec<_> = new_cases(out, batch)
        .into_iter()
        .map(|(name, v)| Case::new(name, v))
        .collect();
    let offset = tests.len();
    tests.extend(NS.map(|n| Case::new(format!("batch{n}"), batch[..n].to_vec())));
    let mut f = BufWriter::new(fs::File::create(out.join(format!("audit-{w}.csv"))).unwrap());
    writeln!(f,"w,variant,tc,tl,tm,tf,tuning,case,n,valid,invalid,chains_checked,gpu_leaves_checked,gpu_levels_checked,roots_checked,dispatch,submits,waits,intermediate_errors,verdict_errors,gpu_errors,fallback").unwrap();
    let mut count = 0;
    for line in fs::read_to_string(out.join(format!("check-{w}.txt"))).unwrap().lines() {
        let (n, p) = decode(line, pool);
        sw.select(p.t[0]);
        let range = if n == 0 {
            0..offset
        } else {
            let i = offset + NS.iter().position(|&x| x == n).unwrap();
            i..i + 1
        };
        for test in &tests[range] {
            let mut st = Stats::default();
            obs::reset(false, true);
            counters::reset(false);
            let answer = pool
                .batch::<false, false>(&p, &test.v, scratch, &mut st, 0)
                .expect("GPU audit error, no fallback");
            assert_eq!(answer, test.answers, "{} {}", test.name, p.label());
            assert_eq!(answer.iter().all(|x| *x), test.answers.iter().all(|x| *x));
            let ct = counters::get();
            let gpu = p.v != "A" && test.threads > 0;
            let submits = usize::from(gpu);
            assert_eq!(
                (ct.dispatch, ct.submit, ct.wait),
                (p.passes() * submits, submits, submits)
            );
            assert_eq!(st.jobs, if gpu { test.threads } else { 0 });
            if !test.v.is_empty() {
                if p.v == "A" {
                    obs::check(0, test.v.len());
                } else if p.v != "B" || w > 1 {
                    for j in [1, 2, 3] {
                        obs::check(
                            j,
                            if j == 3 {
                                test.v.len().div_ceil(16)
                            } else {
                                test.v.len()
                            },
                        );
                    }
                    if gpu {
                        match p.v.as_str() {
                            "B" => {
                                obs::check(4, test.v.len());
                                obs::check(5, test.v.len());
                            }
                            "C" => obs::check(5, test.v.len()),
                            _ => {
                                obs::check(6, test.v.len());
                                obs::check(7, test.v.len());
                            }
                        }
                    }
                }
            }
            let rows = test.oracle.iter().flatten().count();
            pool.inspect(&p, &test.oracle, &test.v).unwrap();
            let valid = answer.iter().filter(|x| **x).count();
            let ne = if gpu { rows * 64 } else { 0 };
            let nl = if gpu && p.v != "B" { rows } else { 0 };
            // C's diagnostic path also computes the root, while its release verifier uses CPU path_fold.
            let nr = if gpu && !matches!(p.v.as_str(), "B" | "C") {
                rows
            } else {
                0
            };
            writeln!(
                f,
                "{w},{},{},{},{valid},{},{ne},{nl},{},{nr},{},{},{},0,0,0,0",
                p.label(),
                test.name,
                answer.len(),
                answer.len() - valid,
                nl * 32,
                ct.dispatch,
                ct.submit,
                ct.wait
            )
            .unwrap();
            count += 1;
        }
    }
    f.flush().unwrap();
    println!("AUDIT_OK {w} {count}");
}
fn pipeline(out: &Path, w: usize, mode: &str) -> (Pool, Switch, Scratch) {
    let t = Instant::now();
    parallel::set_num_threads(w);
    parallel::init();
    assert_eq!(parallel::num_threads(), w);
    assert_eq!(obs::workers(), w);
    let thread = t.elapsed().as_nanos();
    let t = Instant::now();
    let info = m::pipeline(Variant::Sorted).unwrap();
    assert_eq!(info.device, "Apple M2");
    let init = t.elapsed().as_nanos();
    let pool = Pool::new().unwrap();
    let t = Instant::now();
    let switch = Switch::prepare(info.limit).unwrap();
    let scratch = Scratch::new(2048);
    let buffers = t.elapsed().as_nanos();
    let name = format!("{mode}-{w}");
    fs::write(
        out.join(format!("setup-{name}.csv")),
        format!(
            "device,w,pool_ns,first_pipeline_ns,chain_buffers_scratch_ns\n{},{w},{thread},{init},{buffers}\n",
            info.device
        ),
    )
    .unwrap();
    fs::write(
        out.join(format!("pipelines-{name}.csv")),
        format!("name,width,limit,lookup_pipeline_ns\n{}\n", pool.init.join("\n")),
    )
    .unwrap();
    (pool, switch, scratch)
}
fn csv(nums: &[usize]) -> String {
    nums.iter().map(usize::to_string).collect::<Vec<_>>().join(",")
}
fn serve(out: &Path, w: usize, pool: &Pool, sw: &mut Switch, scratch: &mut Scratch, batch: &[Vote]) {
    let jobs = NS.map(|n| jobs(&batch[..n]));
    let mut workers = BufWriter::new(fs::File::create(out.join(format!("worker-{w}.csv"))).unwrap());
    writeln!(
        workers,
        "id,w,stage,worker,tasks,first_ns,last_ns,busy_ns,claims,pre_sum_ns,chain_sum_ns,leaf_sum_ns,path_sum_ns"
    )
    .unwrap();
    println!("READY {w}");
    for request in io::stdin().lock().lines() {
        let line = request.unwrap();
        if line == "exit" {
            break;
        }
        let mut iter = line.splitn(3, ' ');
        let id = iter.next().unwrap();
        let mode = iter.next().unwrap();
        let (n, p) = decode(iter.next().unwrap(), pool);
        let detail = mode == "profile";
        let isolate = mode == "isolate";
        sw.select(p.t[0]);
        let v = black_box(&batch[..n]);
        let mut st = Stats::default();
        let mut cpu_events = vec![];
        counters::reset(detail);
        obs::reset(detail, false);
        let a = obs::now();
        let answer = if detail && p.v == "A" {
            cpu_events = h::cpu_detail(v);
            cpu_events.iter().map(|x| x.0).collect()
        } else if detail {
            pool.batch::<true, false>(&p, v, scratch, &mut st, a).unwrap()
        } else if isolate {
            pool.batch::<false, true>(&p, v, scratch, &mut st, a).unwrap()
        } else {
            pool.batch::<false, false>(&p, v, scratch, &mut st, a).unwrap()
        };
        let ok = black_box(answer.iter().all(|x| *x));
        let z = obs::now();
        let total = z - a;
        assert!(ok && answer.len() == n && total > 0);
        let ct = counters::get();
        let expected = if isolate { p.passes() } else { usize::from(p.v != "A") };
        assert_eq!((ct.dispatch, ct.submit, ct.wait), (p.passes(), expected, expected));
        if p.v != "A" {
            assert_eq!(st.jobs, jobs[NS.iter().position(|&x| x == n).unwrap()]);
            assert!(if isolate { st.isolated[0] > 0 } else { st.gpu > 0 });
        }
        let mut work = [[0usize; 4]; 8];
        for (_, k, times) in cpu_events {
            for j in 0..4 {
                work[k][j] += times[j];
            }
        }
        let mut mask = 0usize;
        if p.v == "B" && w == 1 {
            mask = 1;
        }
        let mut busy = [0usize; obs::STAGES];
        let mut active = [0usize; obs::STAGES];
        for s in 0..obs::STAGES {
            for k in 0..w {
                let fields = obs::get(s, k);
                if fields[0] > 0 {
                    mask |= 1 << k;
                    active[s] += 1;
                    busy[s] += fields[3];
                    if detail {
                        writeln!(
                            workers,
                            "{id},{w},{},{k},{},{}",
                            obs::LABELS[s],
                            csv(&fields),
                            csv(&work[k])
                        )
                        .unwrap();
                    }
                }
            }
        }
        assert!(mask > 0);
        if detail {
            if p.v == "A" {
                st.host[9] = 0;
            } else {
                st.host[9] = total.checked_sub(st.host.iter().sum()).expect("overlapping wall times");
            }
            if p.v == "B" && w == 1 {
                for (stage, ns) in [
                    ("pre", st.host[0]),
                    ("pack_sort", st.host[1] + st.host[2]),
                    ("leaf_path", st.host[7] + st.host[8]),
                ] {
                    writeln!(workers, "{id},1,{stage},0,{n},,,{ns},1,0,0,0,0").unwrap();
                }
            }
        }
        let t3 = ct.t3.map(obs::ns).unwrap_or(0);
        let t4 = ct.t4.map(obs::ns).unwrap_or(0);
        let iso = st.isolated.map(|v| v as usize);
        println!(
            "{id},{a},{z},{total},{},{mask},{},{},{},{},{},{},{n},0,0,{t3},{t4},{},{},{},{},{}",
            mask.count_ones(),
            obs::workers(),
            ct.dispatch,
            ct.submit,
            ct.wait,
            st.jobs,
            st.gpu,
            csv(&st.host),
            csv(&iso),
            csv(&busy),
            csv(&active),
            if detail && p.v == "A" { total } else { 0 }
        );
    }
    workers.flush().unwrap()
}
fn main() {
    let args: Vec<String> = std::env::args().collect();
    let out = Path::new(&args[1]);
    let w = args[2].parse::<usize>().unwrap();
    let mode = &args[3];
    let bytes = fs::read(out.join("inputs.bin")).unwrap();
    let all = votes(&bytes);
    let batch = &all[11..];
    assert_eq!(batch.len(), 2048);
    assert!(batch.iter().all(|v| v.2.leaf_index() == 0 && v.1 == batch[0].1));
    assert_eq!(batch.iter().map(|v| v.0).collect::<HashSet<_>>().len(), 2048);
    let hashes = fs::read_to_string(out.join("expected.txt")).unwrap();
    assert_eq!(hashes.lines().count(), 16);
    for (n, expected) in NS.into_iter().zip(hashes.lines().skip(11)) {
        assert_eq!(hex(&keccak256::hash(&bytes[11 * 1620..(11 + n) * 1620])), expected);
    }
    let (pool, mut sw, mut scratch) = pipeline(out, w, mode);
    match mode.as_str() {
        "list" => println!("loaded {} kernels", pool.init.len()),
        "audit" => audit(out, &pool, &mut sw, &mut scratch, batch, w),
        "measure" => serve(out, w, &pool, &mut sw, &mut scratch, batch),
        _ => panic!("bad mode"),
    }
}

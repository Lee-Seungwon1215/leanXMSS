// ORB_WIRE_BN
// Keep the validator store in a dedicated process with its own SQLite file.
struct OrbVc {
    child: std::process::Child,
    reader: std::io::BufReader<std::process::ChildStdout>,
}
impl OrbVc {
    fn line(&mut self, prefix: &str) -> String {
        use std::io::BufRead;
        let mut line = String::new();
        loop {
            line.clear();
            assert!(self.reader.read_line(&mut line).unwrap() > 0, "VC terminated before {prefix}");
            if line.starts_with(prefix) { return line; }
        }
    }
    fn new(genesis: Hash256, root: Hash256, duties: &[(u64,usize)]) -> Self {
        let index_list = duties.iter().map(|(c,i)|format!("{c}/{i}")).collect::<Vec<_>>().join(",");
        let mut child=std::process::Command::new(std::env::var_os("ORB_VC_BIN").unwrap())
            .args(["izar_tests::orb_live_vc", "--exact", "--ignored", "--nocapture","--test-threads=1"])
            .env("ORB_GENESIS_ROOT", format!("{genesis:#x}"))
            .env("ORB_BLOCK_ROOT",format!("{root:#x}"))
            .env("ORB_DUTIES",index_list)
            .env("ORB_BENCH_CSV","wire-audit-only")
            .env("ORB_BACKEND",std::env::var("ORB_VC_BACKEND").unwrap())
            .stdin(std::process::Stdio::piped())
            .stdout(std::process::Stdio::piped())
            .spawn().unwrap();
        let reader=std::io::BufReader::new(child.stdout.take().unwrap());
        let mut vc=Self{child,reader};
        assert_eq!(vc.line("ORB_READY ").trim(),format!("ORB_READY {}",duties.len()));
        vc
    }
    fn sign(&mut self, index:usize)->XmssSignature {
        use std::io::Write as _;
        writeln!(self.child.stdin.as_mut().unwrap(),"VOTE {index}").unwrap();
        let line=self.line("ORB_RESPONSE ");
        let fields: Vec<_>=line.split_whitespace().collect();
        assert_eq!(fields[1],index.to_string());
        let raw=fields[2].as_bytes().chunks_exact(2).map(|s| u8::from_str_radix(std::str::from_utf8(s).unwrap(),16).unwrap()).collect::<Vec<_>>();
        println!("ORB_VC index={index} vc_ns={} sign_ns={} db_ns={} gpu_ns={} submits={} bundled={}",fields[3],fields[4],fields[5],fields[6],fields[7],fields[8]);
        XmssSignature::from_bytes(&raw).unwrap()
    }
}
impl Drop for OrbVc {
    fn drop(&mut self) {
        drop(self.child.stdin.take());
        let status=self.child.wait().unwrap();
        if !std::thread::panicking() { assert!(status.success(),"validator subprocess error"); }
    }
}

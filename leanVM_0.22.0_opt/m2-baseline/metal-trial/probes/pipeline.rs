use metal_runtime::MetalRuntime;
use std::time::Instant;

const WOTS: &str = include_str!("../../../crates/lean_xmss/src/metal_wots/wots.metal");
const TRIAL: &str = concat!(include_str!("../../../crates/lean_xmss/src/metal_wots/wots.metal"),
    "\n", include_str!("../../../crates/lean_xmss/src/metal_trial/trial.metal"));

fn main() -> Result<(), String> {
    let start = Instant::now();
    let runtime = MetalRuntime::global()?;
    let setup_ns = start.elapsed().as_nanos();
    println!("device_queue\t{}\t{setup_ns}", runtime.device_name());
    for (source,name) in [(TRIAL,"least_trial_search"),(WOTS,"wots_fused"),(WOTS,"wots_chains"),
        (WOTS,"wots_finish"),(WOTS,"wots_first"),(WOTS,"wots_second"),(WOTS,"wots_third")] {
        let start=Instant::now();
        let kernel=runtime.load_kernel(source,name)?;
        let elapsed=start.elapsed().as_nanos();
        println!("first_pipeline\t{name}\t{elapsed}\t{}\t{}", kernel.thread_execution_width(), kernel.max_threads_per_group());
    }
    Ok(())
}

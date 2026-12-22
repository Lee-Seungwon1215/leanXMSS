#[cfg(target_os = "macos")]
#[test]
fn add_one_on_gpu() -> Result<(), String> {
    use std::sync::Arc;

    use metal_runtime::{BufferBinding, MTLBuffer, MTLSize, MetalRuntime};

    const SOURCE: &str = include_str!("kernels/add_one.metal");
    let runtime = MetalRuntime::global()?;
    let kernel = runtime.load_kernel(SOURCE, "add_one")?;
    assert!(Arc::ptr_eq(&kernel, &runtime.load_kernel(SOURCE, "add_one")?));

    let input = [1u32, 2, 3];
    let source = runtime.shared_buffer(size_of_val(&input))?;
    let destination = runtime.shared_buffer(size_of_val(&input))?;
    // SAFETY: each fresh shared buffer holds three u32s and has no other users.
    unsafe {
        source.contents().cast::<[u32; 3]>().write_unaligned(input);
        destination.contents().cast::<[u32; 3]>().write_unaligned([0; 3]);
    }
    let bindings = [
        BufferBinding {
            index: 0,
            buffer: &source,
            offset: 0,
        },
        BufferBinding {
            index: 1,
            buffer: &destination,
            offset: 0,
        },
    ];
    let size = MTLSize {
        width: input.len(),
        height: 1,
        depth: 1,
    };
    // SAFETY: add_one reads buffer 0 and writes buffer 1 at its thread index. There is one thread per element and the CPU waits before reading.
    unsafe { kernel.dispatch(&bindings, size, size)? };
    // SAFETY: the GPU command completed and no other command accesses the initialized output.
    let output = unsafe { destination.contents().cast::<[u32; 3]>().read_unaligned() };
    assert_eq!(output, [2, 3, 4], "GPU readback on {}", runtime.device_name());
    println!(
        "device={} status=Completed input={input:?} output={output:?}",
        runtime.device_name()
    );
    Ok(())
}

#[cfg(not(target_os = "macos"))]
#[test]
fn add_one_on_gpu() -> Result<(), &'static str> {
    Err("Metal device discovery: this GPU test requires macOS")
}

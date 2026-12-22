//! Shared compute dispatch for embedded Metal kernels on macOS.
#![cfg(all(target_os = "macos", feature = "metal"))]

use std::collections::HashMap;
use std::sync::{Arc, Mutex, OnceLock};

use objc2::rc::{Retained, autoreleasepool};
use objc2::runtime::ProtocolObject;
use objc2_foundation::{NSError, NSString};
pub use objc2_metal::{MTLBuffer, MTLSize};
use objc2_metal::{
    MTLCommandBuffer, MTLCommandBufferStatus, MTLCommandEncoder, MTLCommandQueue, MTLComputeCommandEncoder,
    MTLComputePipelineState, MTLCreateSystemDefaultDevice, MTLDevice, MTLLibrary, MTLResourceOptions,
};

pub type Buffer = Retained<ProtocolObject<dyn MTLBuffer>>;
type Queue = Retained<ProtocolObject<dyn MTLCommandQueue>>;

/// The process's Metal device, command queue and compiled kernels.
pub struct MetalRuntime {
    device: Retained<ProtocolObject<dyn MTLDevice>>,
    queue: Queue,
    kernels: Mutex<HashMap<(&'static str, &'static str), Arc<Kernel>>>,
}

/// A compute pipeline ready to dispatch on the shared queue.
pub struct Kernel {
    name: &'static str,
    pipeline: Retained<ProtocolObject<dyn MTLComputePipelineState>>,
    queue: Queue,
}

/// Binds a buffer at a kernel's argument index and byte offset.
pub struct BufferBinding<'a> {
    pub index: usize,
    pub buffer: &'a Buffer,
    pub offset: usize,
}

fn diagnostic(error: &NSError) -> String {
    format!("{} ({} {})", error.localizedDescription(), error.domain(), error.code())
}

impl MetalRuntime {
    /// Initializes the shared device and command queue on first use.
    ///
    /// # Errors
    /// Returns the setup stage that failed if Metal supplies no device or queue.
    pub fn global() -> Result<&'static Self, String> {
        static RUNTIME: OnceLock<Result<MetalRuntime, String>> = OnceLock::new();
        RUNTIME
            .get_or_init(|| {
                autoreleasepool(|_| {
                    let device = MTLCreateSystemDefaultDevice().ok_or("Metal device discovery: no default device")?;
                    let queue = device
                        .newCommandQueue()
                        .ok_or("Metal command queue creation: returned nil")?;
                    Ok(Self {
                        device,
                        queue,
                        kernels: Mutex::new(HashMap::new()),
                    })
                })
            })
            .as_ref()
            .map_err(Clone::clone)
    }

    /// Returns the name reported by the Metal device.
    pub fn device_name(&self) -> String {
        self.device.name().to_string()
    }

    /// Allocates a CPU-accessible buffer on the shared device.
    ///
    /// # Errors
    /// Returns an error if the requested length is outside the device limits or allocation fails.
    pub fn shared_buffer(&self, bytes: usize) -> Result<Buffer, String> {
        self.allocate(bytes, MTLResourceOptions::StorageModeShared)
    }

    /// Allocates a GPU-only intermediate buffer.
    ///
    /// # Errors
    /// Reports unsupported sizes and allocation failures.
    pub fn private_buffer(&self, bytes: usize) -> Result<Buffer, String> {
        self.allocate(bytes, MTLResourceOptions::StorageModePrivate)
    }

    fn allocate(&self, bytes: usize, options: MTLResourceOptions) -> Result<Buffer, String> {
        let limit = self.device.maxBufferLength();
        if bytes == 0 || bytes > limit {
            return Err(format!(
                "Metal buffer allocation: requested {bytes} bytes, supported range 1..={limit}"
            ));
        }
        self.device
            .newBufferWithLength_options(bytes, options)
            .ok_or_else(|| format!("Metal buffer allocation: returned nil for {bytes} bytes"))
    }

    /// Loads a compute entry point from embedded MSL and reuses its pipeline on subsequent calls.
    ///
    /// # Errors
    /// Reports the failing stage and Metal's diagnostic when compilation or pipeline creation fails.
    pub fn load_kernel(&self, source: &'static str, name: &'static str) -> Result<Arc<Kernel>, String> {
        let mut kernels = self.kernels.lock().map_err(|_| "Metal pipeline cache: lock poisoned")?;
        if let Some(kernel) = kernels.get(&(source, name)) {
            return Ok(Arc::clone(kernel));
        }
        let kernel = autoreleasepool(|_| -> Result<_, String> {
            let library = self
                .device
                .newLibraryWithSource_options_error(&NSString::from_str(source), None)
                .map_err(|e| format!("Metal library compilation for {name}: {}", diagnostic(&e)))?;
            let function = library
                .newFunctionWithName(&NSString::from_str(name))
                .ok_or_else(|| format!("Metal function lookup: {name} is absent from the library"))?;
            let pipeline = self
                .device
                .newComputePipelineStateWithFunction_error(&function)
                .map_err(|e| format!("Metal pipeline creation for {name}: {}", diagnostic(&e)))?;
            Ok(Arc::new(Kernel {
                name,
                pipeline,
                queue: self.queue.clone(),
            }))
        })?;
        kernels.insert((source, name), Arc::clone(&kernel));
        Ok(kernel)
    }
}

/// A compute dispatch in a serial command encoder. Dynamic threadgroup memory, when present, is argument 0.
pub struct Dispatch<'a> {
    pub kernel: &'a Kernel,
    pub bindings: &'a [BufferBinding<'a>],
    pub grid: MTLSize,
    pub group: MTLSize,
    pub threadgroup_bytes: usize,
}

/// GPU timestamps in seconds, read from the completed command buffer.
#[derive(Clone, Copy, Debug)]
pub struct GpuTimes {
    pub start: f64,
    pub end: f64,
}

impl Kernel {
    pub fn thread_execution_width(&self) -> usize {
        self.pipeline.threadExecutionWidth()
    }

    pub fn max_threads_per_group(&self) -> usize {
        self.pipeline.maxTotalThreadsPerThreadgroup()
    }

    /// Submits the kernel and waits for its completion.
    ///
    /// # Errors
    /// Returns the dispatch or Metal execution error.
    ///
    /// # Safety
    /// The buffer bindings, grid and concurrent accesses must satisfy the kernel's contract.
    pub unsafe fn dispatch(&self, bindings: &[BufferBinding<'_>], grid: MTLSize, group: MTLSize) -> Result<(), String> {
        let pass = Dispatch {
            kernel: self,
            bindings,
            grid,
            group,
            threadgroup_bytes: 0,
        };
        // SAFETY: the caller supplies the binding and synchronization guarantees for this dispatch.
        unsafe { submit(&[pass]) }.map(|_| ())
    }
}

impl Dispatch<'_> {
    fn validate(&self) -> Result<(), String> {
        let kernel = self.kernel;
        let name = kernel.name;
        let (grid, group) = (self.grid, self.group);
        if [grid.width, grid.height, grid.depth].contains(&0) {
            return Err(format!("Metal dispatch for {name}: empty grid {grid:?}"));
        }
        let axes = kernel.pipeline.device().maxThreadsPerThreadgroup();
        let total = kernel.pipeline.maxTotalThreadsPerThreadgroup();
        let group_threads = group
            .width
            .checked_mul(group.height)
            .and_then(|n| n.checked_mul(group.depth));
        if group.width > axes.width
            || group.height > axes.height
            || group.depth > axes.depth
            || !matches!(group_threads, Some(n) if n > 0 && n <= total)
        {
            return Err(format!(
                "Metal dispatch for {name}: threadgroup {group:?} exceeds bounds {axes:?} or has a thread count outside 1..={total}"
            ));
        }
        for binding in self.bindings {
            if binding.offset >= binding.buffer.length() {
                return Err(format!(
                    "Metal buffer binding for {name}: offset {} outside buffer at index {}",
                    binding.offset, binding.index
                ));
            }
        }
        if self.threadgroup_bytes
            > kernel
                .pipeline
                .device()
                .maxThreadgroupMemoryLength()
                .saturating_sub(kernel.pipeline.staticThreadgroupMemoryLength())
        {
            return Err(format!("Metal dispatch for {name}: excessive threadgroup memory"));
        }
        Ok(())
    }
}

/// Submits the dispatches in order on the process queue and waits once for the last result.
///
/// # Errors
/// Reports invalid dispatches, encoding failures or the completed command buffer's Metal error.
///
/// # Safety
/// The caller must bind every pipeline's buffers and threadgroup memory at the correct indices with adequate
/// alignment and extent. CPU accesses and accesses from other command buffers must be synchronized.
pub unsafe fn submit(passes: &[Dispatch<'_>]) -> Result<GpuTimes, String> {
    let first = passes.first().ok_or("Metal submission: empty dispatch list")?;
    for pass in passes {
        pass.validate()?;
    }
    autoreleasepool(|_| {
        let name = first.kernel.name;
        let command = first
            .kernel
            .queue
            .commandBuffer()
            .ok_or_else(|| format!("Metal command buffer creation for {name}: returned nil"))?;
        // A serial encoder completes the preceding dispatch and makes its writes visible to the next one.
        let encoder = command
            .computeCommandEncoderWithDispatchType(objc2_metal::MTLDispatchType::Serial)
            .ok_or_else(|| format!("Metal serial encoder creation for {name}: returned nil"))?;
        for pass in passes {
            encoder.setComputePipelineState(&pass.kernel.pipeline);
            for binding in pass.bindings {
                // SAFETY: the caller specifies the buffer arguments required by this pipeline.
                unsafe { encoder.setBuffer_offset_atIndex(Some(binding.buffer), binding.offset, binding.index) };
            }
            if pass.threadgroup_bytes != 0 {
                // SAFETY: the dynamic argument index and the size are part of the dispatch's contract.
                unsafe { encoder.setThreadgroupMemoryLength_atIndex(pass.threadgroup_bytes, 0) };
            }
            encoder.dispatchThreads_threadsPerThreadgroup(pass.grid, pass.group);
        }
        encoder.endEncoding();
        command.commit();
        command.waitUntilCompleted();
        let status = command.status();
        if let Some(error) = command.error() {
            return Err(format!(
                "Metal execution starting with {name} ({status:?}): {}",
                diagnostic(&error)
            ));
        }
        if status != MTLCommandBufferStatus::Completed {
            return Err(format!(
                "Metal execution starting with {name}: status {status:?} after waiting"
            ));
        }
        Ok(GpuTimes {
            start: command.GPUStartTime(),
            end: command.GPUEndTime(),
        })
    })
}

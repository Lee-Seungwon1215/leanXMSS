//! Extra batch verification routes from the 0.22 Metal verification experiments.
use super::*;

/// GPU work after chain recovery. Each variant returns one verdict per input vote, in order.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Finish {
    /// Recover the WOTS public key on Metal, fold the authentication path on the CPU.
    Leaf,
    /// Use separate Metal passes for WOTS public keys and authentication paths.
    Split,
    /// Fuse the two passes using the vote-major layout.
    Fused,
    /// Fuse with chain-major values.
    FusedValues,
    /// Fuse with level-major paths.
    FusedPaths,
    /// Fuse with both transpositions.
    FusedBoth,
}

pub(super) struct Post {
    pub(super) finish: Finish,
    group: usize,
    kernel: Arc<Kernel>,
    path_kernel: Option<Arc<Kernel>>,
    auth: Option<Buffer>,
    leaves: Option<Buffer>,
    result: Buffer,
}

impl Post {
    pub(super) fn new(finish: Finish, group: usize, capacity: usize) -> Result<Self, String> {
        let rt = MetalRuntime::global()?;
        let pipeline = |name| -> Result<Arc<Kernel>, String> {
            let k = rt.load_kernel(SOURCE, name)?;
            if group == 0 || group > k.max_threads_per_group() {
                return Err(format!("invalid group size {group} for {name}"));
            }
            Ok(k)
        };
        let kernel = pipeline(match finish {
            Finish::Leaf | Finish::Split => "leaf_only",
            Finish::Fused => "fused_1",
            Finish::FusedValues => "fused_2",
            Finish::FusedPaths => "fused_3",
            Finish::FusedBoth => "fused_4",
        })?;
        let bytes = capacity * size_of::<Digest>();
        let split = finish == Finish::Split;
        Ok(Self {
            finish,
            group,
            kernel,
            path_kernel: split.then(|| pipeline("path_only")).transpose()?,
            auth: (finish != Finish::Leaf)
                .then(|| rt.shared_buffer(bytes * crate::LOG_LIFETIME))
                .transpose()?,
            leaves: split.then(|| rt.private_buffer(bytes)).transpose()?,
            result: rt.shared_buffer(bytes)?,
        })
    }

    pub(super) fn column_values(&self) -> bool {
        matches!(self.finish, Finish::FusedValues | Finish::FusedBoth)
    }

    pub(super) fn dispatch(
        &self,
        chain: &Dispatch<'_>,
        headers: &Buffer,
        values: &Buffer,
        paths: &[&[Digest; crate::LOG_LIFETIME]],
    ) -> Result<metal_runtime::GpuTimes, String> {
        let n = paths.len();
        if let Some(auth) = &self.auth {
            let base = auth.contents().cast::<Digest>().as_ptr();
            let column = matches!(self.finish, Finish::FusedPaths | Finish::FusedBoth);
            for (r, path) in paths.iter().enumerate() {
                // SAFETY: each (row,level) has a unique offset inside capacity*LOG_LIFETIME.
                unsafe {
                    if column {
                        for (i, d) in path.iter().enumerate() {
                            base.add(i * n + r).write(*d);
                        }
                    } else {
                        base.add(r * crate::LOG_LIFETIME)
                            .copy_from_nonoverlapping(path.as_ptr(), crate::LOG_LIFETIME);
                    }
                }
            }
        }
        let leaf_out = self.leaves.as_ref().unwrap_or(&self.result);
        let bind = |index, buffer| BufferBinding {
            index,
            buffer,
            offset: 0,
        };
        let leaf_args = [bind(0, headers), bind(1, values), bind(2, leaf_out)];
        let args = [
            bind(0, headers),
            bind(1, self.leaves.as_ref().unwrap_or(values)),
            bind(2, self.auth.as_ref().unwrap_or(headers)),
            bind(3, &self.result),
        ];
        // All bindings remain alive through the single synchronous submission.
        let first = Dispatch {
            kernel: chain.kernel,
            bindings: chain.bindings,
            grid: chain.grid,
            group: chain.group,
            threadgroup_bytes: 0,
        };
        let next = Dispatch {
            kernel: &self.kernel,
            bindings: if self.finish == Finish::Leaf || self.path_kernel.is_some() {
                &leaf_args
            } else {
                &args
            },
            grid: extent(n),
            group: extent(self.group),
            threadgroup_bytes: 0,
        };
        // SAFETY: exactly n rows, each with V chain ends and LOG_LIFETIME siblings.
        // Metal's serial command encoder makes the outputs visible to successive passes.
        unsafe {
            if let Some(k) = &self.path_kernel {
                let last = Dispatch {
                    kernel: k,
                    bindings: &args,
                    grid: extent(n),
                    group: extent(self.group),
                    threadgroup_bytes: 0,
                };
                metal_runtime::submit(&[first, next, last])
            } else {
                metal_runtime::submit(&[first, next])
            }
        }
    }

    pub(super) fn results(&self, n: usize) -> Vec<Digest> {
        // SAFETY: the final dispatch has completed and wrote exactly n digests in input order.
        unsafe { std::slice::from_raw_parts(self.result.contents().cast::<Digest>().as_ptr(), n) }.to_vec()
    }
}

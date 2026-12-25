// The Rust caller appends this file to the existing WOTS Keccak implementation.
struct TrialTemplate {
    ulong state[25];
    ulong base_lo;
    ulong base_hi;
};
struct TrialWindow { ulong begin; ulong end; };
struct GroupMinimum { uint found; uint candidate; };

inline bool trial_accepted(constant TrialTemplate &fixed, ulong c) {
    STATE_DECL
    LOAD25(fixed.state)
    ulong lo = fixed.base_lo + c;
    ulong hi = fixed.base_hi + ulong(lo < fixed.base_lo);
    a8 ^= lo;
    a9 ^= hi;
    KECCAK_F()
    uint4 words = uint4(uint(a0), uint(a0 >> 32), uint(a1), uint(a1 >> 32));
    uint4 digits = popcount(words & 0x55555555u) + 2u * popcount(words & 0xaaaaaaaau);
    return digits.x + digits.y + digits.z + digits.w == 133;
}

kernel void least_trial_search(constant TrialTemplate &fixed [[buffer(0)]],
                               constant TrialWindow &window [[buffer(1)]],
                               device GroupMinimum *out [[buffer(2)]],
                               uint tid [[thread_index_in_threadgroup]],
                               uint3 group [[threadgroup_position_in_grid]],
                               uint3 size [[threads_per_threadgroup]],
                               uint3 groups [[threadgroups_per_grid]],
                               uint lane [[thread_index_in_simdgroup]],
                               uint simd [[simdgroup_index_in_threadgroup]],
                               uint simds [[simdgroups_per_threadgroup]]) {
    // A maximum of 256 threads is admitted by the host.
    threadgroup GroupMinimum partial[256];
    threadgroup GroupMinimum merged;
    GroupMinimum result = {0, 0xffffffffu};
    ulong stride = ulong(size.x) * groups.x;
    for (ulong first = window.begin + ulong(group.x) * size.x; first < window.end; first += stride) {
        ulong c = first + tid;
        bool hit = false;
        if (c < window.end) hit = trial_accepted(fixed, c);
        uint best = simd_min(hit ? uint(c) : 0xffffffffu);
        bool any_hit = simd_any(hit);
        if (simds == 1) {
            if (any_hit) { result = {1, best}; break; }
        } else {
            if (lane == 0) partial[simd] = {uint(any_hit), best};
            threadgroup_barrier(mem_flags::mem_threadgroup);
            if (tid == 0) {
                GroupMinimum r = partial[0];
                for (uint j = 1; j < simds; ++j) {
                    r.found |= partial[j].found;
                    r.candidate = min(r.candidate, partial[j].candidate);
                }
                merged = r;
            }
            threadgroup_barrier(mem_flags::mem_threadgroup);
            result = merged;
            // All lanes finish reading merged before lane zero overwrites it in a later round.
            if (result.found) break;
        }
    }
    if (tid == 0) out[group.x] = result;
}

// Each pass checks one immutable half-open subrange. The encoder serializes
// these passes, so all prior minima and visited counters are visible here.
struct TrialSlice {
    ulong begin;
    ulong end;
    uint ordinal;
};
struct TrialOutcome {
    atomic_uint least;
    atomic_uint found[128];
    uint visited[128];
};

kernel void least_trial_slice(constant TrialTemplate &fixed [[buffer(0)]],
                              constant TrialSlice &part [[buffer(1)]],
                              device TrialOutcome &out [[buffer(2)]],
                              uint3 tid [[thread_position_in_grid]],
                              uint local_id [[thread_index_in_threadgroup]],
                              uint3 group [[threadgroup_position_in_grid]],
                              uint3 grid [[threads_per_grid]]) {
    // A hit *inside* this pass is >= begin. It cannot suppress any lane
    // here, even if that lane starts late. Only an earlier pass can stop us.
    if (ulong(atomic_load_explicit(&out.least, memory_order_relaxed)) < part.begin) return;
    for (ulong c = part.begin + ulong(tid.x); c < part.end; c += ulong(grid.x)) {
        if (trial_accepted(fixed, c)) {
            atomic_fetch_min_explicit(&out.least, uint(c), memory_order_relaxed);
            // Distinguish a real final hit at UINT_MAX from the initial sentinel.
            atomic_store_explicit(&out.found[group.x], 1u, memory_order_relaxed);
        }
    }
    if (local_id == 0u) out.visited[group.x] = part.ordinal;
}

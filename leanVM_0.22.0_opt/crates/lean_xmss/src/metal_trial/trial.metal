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

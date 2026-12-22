
// R occupies the first XMSS_N bytes. The rest of the block is supplied by digest_input.
struct TrialTemplate { ulong state[25]; ulong high; ulong mid; ulong low; };
struct TrialWindow { ulong begin; ulong end; };
struct GroupMinimum { uint found; uint candidate; };

inline ulong flip64(ulong v) {
    v=((v & 0x00ff00ff00ff00fful)<<8) | ((v>>8) & 0x00ff00ff00ff00fful);
    v=((v & 0x0000ffff0000fffful)<<16) | ((v>>16) & 0x0000ffff0000fffful);
    return (v>>32) | (v<<32);
}
inline uint digit_sum(uint x) {
    return popcount(x & 0x55555555u)+2u*popcount(x & 0xaaaaaaaau);
}
inline bool trial_accepted(constant TrialTemplate &fixed, ulong c) {
    STATE_DECL
    LOAD25(fixed.state)
    ulong lo=fixed.low+c;
    ulong mid=fixed.mid+ulong(lo<fixed.low);
    ulong hi=fixed.high+ulong(mid<fixed.mid);
    constexpr uint bits=8u*(XMSS_N-16u);
    // Discard carry past 8*N bits. Keccak absorbs little-endian lanes.
    a0 ^= (flip64(hi)>>(64u-bits)) | (flip64(mid)<<bits);
    a1 ^= (flip64(mid)>>(64u-bits)) | (flip64(lo)<<bits);
    a2 ^= flip64(lo)>>(64u-bits);
    KECCAK_F()
    uint last=uint(a2) & (0xffffffffu>>(32u-bits));
    return digit_sum(uint(a0))+digit_sum(uint(a0>>32))+digit_sum(uint(a1))+
        digit_sum(uint(a1>>32))+digit_sum(last)==XMSS_TARGET;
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

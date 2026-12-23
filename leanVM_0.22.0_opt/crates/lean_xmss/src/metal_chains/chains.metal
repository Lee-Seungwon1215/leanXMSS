// Compiled after metal_wots/wots.metal. The Rust side provides a dense grid without padding.
struct VerifyInput {
    ulong pp[2];
    uint leaf;
    uchar digits[64];
    uint reserved;
};

// A job owns the original chain slot, including after a permutation of the job indices.
inline void complete_chain(device const VerifyInput* inputs, device ulong2* values, uint job) {
    const uint i = job % 64u;
    device const VerifyInput& row = inputs[job / 64u];
    uint from = row.digits[i];
    if (from == 3u) return;
    const uint slot = row.reserved == 0 ? job : i * row.reserved + job / 64u;
    ulong2 v = values[slot];
    // As in wots::chain_input, the chain index is a little-endian u128 after the digest.
    for (; from < 3u; ++from) {
        STATE_DECL
        a0 = row.pp[0]; a1 = row.pp[1];
        a2 = ulong(row.leaf) | (ulong(1u + 32u * from) << 56); a3 = 0;
        a4 = v.x; a5 = v.y; a6 = ulong(i); a7 = 0;
        a8 = 1; a9 = 0; a10 = 0; a11 = 0; a12 = 0; a13 = 0; a14 = 0; a15 = 0;
        a16 = END_BIT; a17 = 0; a18 = 0; a19 = 0; a20 = 0; a21 = 0; a22 = 0; a23 = 0; a24 = 0;
        KECCAK_F()
        v = ulong2(a0, a1);
    }
    values[slot] = v;
}

kernel void verify_flat(device const VerifyInput* inputs [[buffer(0)]], device ulong2* values [[buffer(1)]],
                        uint tid [[thread_position_in_grid]]) {
    complete_chain(inputs, values, tid);
}

kernel void verify_pair(device const VerifyInput* inputs [[buffer(0)]], device ulong2* values [[buffer(1)]],
                        uint tid [[thread_position_in_grid]]) {
    // Adjacent threads access adjacent chain slots in both halves.
    const uint first = 64u * (tid / 32u) + tid % 32u;
    complete_chain(inputs, values, first);
    complete_chain(inputs, values, first + 32u);
}

kernel void verify_indexed(device const VerifyInput* inputs [[buffer(0)]], device ulong2* values [[buffer(1)]],
                           device const uint* jobs [[buffer(2)]], uint tid [[thread_position_in_grid]]) {
    complete_chain(inputs, values, jobs[tid]);
}

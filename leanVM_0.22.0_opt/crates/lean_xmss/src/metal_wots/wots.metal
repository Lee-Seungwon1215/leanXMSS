// WOTS+C public leaves over Ethereum Keccak-256. The scalar Keccak round is adapted from
// leanMultisig's gpu_merkle/keccak.metal at 0b01a5015340b565b870885db53774a8e681fa2d.
#include <metal_stdlib>
using namespace metal;

// `keccak256::RC`.
constant ulong KRC[24] = {
  0x0000000000000001ul, 0x0000000000008082ul, 0x800000000000808Aul, 0x8000000080008000ul,
  0x000000000000808Bul, 0x0000000080000001ul, 0x8000000080008081ul, 0x8000000000008009ul,
  0x000000000000008Aul, 0x0000000000000088ul, 0x0000000080008009ul, 0x000000008000000Aul,
  0x000000008000808Bul, 0x800000000000008Bul, 0x8000000000008089ul, 0x8000000000008003ul,
  0x8000000000008002ul, 0x8000000000000080ul, 0x000000000000800Aul, 0x800000008000000Aul,
  0x8000000080008081ul, 0x8000000000008080ul, 0x0000000080000001ul, 0x8000000080008008ul,
};

// One round, unrolled: theta, then rho and pi into `b` (lane `i` rotated by `keccak256::RHO[i]` to `keccak256::PI[i]`),
// then chi and iota.
#define KECCAK_ROUND(rc) { \
  ulong c0 = a0 ^ a5 ^ a10 ^ a15 ^ a20; \
  ulong c1 = a1 ^ a6 ^ a11 ^ a16 ^ a21; \
  ulong c2 = a2 ^ a7 ^ a12 ^ a17 ^ a22; \
  ulong c3 = a3 ^ a8 ^ a13 ^ a18 ^ a23; \
  ulong c4 = a4 ^ a9 ^ a14 ^ a19 ^ a24; \
  ulong d0 = c4 ^ rotate(c1, (ulong)1); \
  ulong d1 = c0 ^ rotate(c2, (ulong)1); \
  ulong d2 = c1 ^ rotate(c3, (ulong)1); \
  ulong d3 = c2 ^ rotate(c4, (ulong)1); \
  ulong d4 = c3 ^ rotate(c0, (ulong)1); \
  ulong b0 = (a0 ^ d0); \
  ulong b10 = rotate((a1 ^ d1), (ulong)1); \
  ulong b20 = rotate((a2 ^ d2), (ulong)62); \
  ulong b5 = rotate((a3 ^ d3), (ulong)28); \
  ulong b15 = rotate((a4 ^ d4), (ulong)27); \
  ulong b16 = rotate((a5 ^ d0), (ulong)36); \
  ulong b1 = rotate((a6 ^ d1), (ulong)44); \
  ulong b11 = rotate((a7 ^ d2), (ulong)6); \
  ulong b21 = rotate((a8 ^ d3), (ulong)55); \
  ulong b6 = rotate((a9 ^ d4), (ulong)20); \
  ulong b7 = rotate((a10 ^ d0), (ulong)3); \
  ulong b17 = rotate((a11 ^ d1), (ulong)10); \
  ulong b2 = rotate((a12 ^ d2), (ulong)43); \
  ulong b12 = rotate((a13 ^ d3), (ulong)25); \
  ulong b22 = rotate((a14 ^ d4), (ulong)39); \
  ulong b23 = rotate((a15 ^ d0), (ulong)41); \
  ulong b8 = rotate((a16 ^ d1), (ulong)45); \
  ulong b18 = rotate((a17 ^ d2), (ulong)15); \
  ulong b3 = rotate((a18 ^ d3), (ulong)21); \
  ulong b13 = rotate((a19 ^ d4), (ulong)8); \
  ulong b14 = rotate((a20 ^ d0), (ulong)18); \
  ulong b24 = rotate((a21 ^ d1), (ulong)2); \
  ulong b9 = rotate((a22 ^ d2), (ulong)61); \
  ulong b19 = rotate((a23 ^ d3), (ulong)56); \
  ulong b4 = rotate((a24 ^ d4), (ulong)14); \
  a0 = b0 ^ (~b1 & b2); \
  a1 = b1 ^ (~b2 & b3); \
  a2 = b2 ^ (~b3 & b4); \
  a3 = b3 ^ (~b4 & b0); \
  a4 = b4 ^ (~b0 & b1); \
  a5 = b5 ^ (~b6 & b7); \
  a6 = b6 ^ (~b7 & b8); \
  a7 = b7 ^ (~b8 & b9); \
  a8 = b8 ^ (~b9 & b5); \
  a9 = b9 ^ (~b5 & b6); \
  a10 = b10 ^ (~b11 & b12); \
  a11 = b11 ^ (~b12 & b13); \
  a12 = b12 ^ (~b13 & b14); \
  a13 = b13 ^ (~b14 & b10); \
  a14 = b14 ^ (~b10 & b11); \
  a15 = b15 ^ (~b16 & b17); \
  a16 = b16 ^ (~b17 & b18); \
  a17 = b17 ^ (~b18 & b19); \
  a18 = b18 ^ (~b19 & b15); \
  a19 = b19 ^ (~b15 & b16); \
  a20 = b20 ^ (~b21 & b22); \
  a21 = b21 ^ (~b22 & b23); \
  a22 = b22 ^ (~b23 & b24); \
  a23 = b23 ^ (~b24 & b20); \
  a24 = b24 ^ (~b20 & b21); \
  a0 ^= (rc); }

// Keccak-f[1600].
#define KECCAK_F() { for (uint r_ = 0; r_ < 24; ++r_) KECCAK_ROUND(KRC[r_]) }
#define STATE_DECL ulong a0; ulong a1; ulong a2; ulong a3; ulong a4; ulong a5; ulong a6; ulong a7; ulong a8; ulong a9; ulong a10; ulong a11; ulong a12; ulong a13; ulong a14; ulong a15; ulong a16; ulong a17; ulong a18; ulong a19; ulong a20; ulong a21; ulong a22; ulong a23; ulong a24;
#define LOAD25(s) a0=s[0];a1=s[1];a2=s[2];a3=s[3];a4=s[4];a5=s[5];a6=s[6];a7=s[7];a8=s[8];a9=s[9];a10=s[10];a11=s[11];a12=s[12];a13=s[13];a14=s[14];a15=s[15];a16=s[16];a17=s[17];a18=s[18];a19=s[19];a20=s[20];a21=s[21];a22=s[22];a23=s[23];a24=s[24];
// `keccak256::END_BIT`: the padding's last bit, in the rate's last lane.
#define END_BIT 0x8000000000000000ul


struct Params {
    ulong pp[2];
    ulong seed[4];
    uint first;
    uint count;
};

struct Pair {
    ulong2 even;
    ulong2 odd;
};

// Keccak of P | address | 32-byte payload. The high eight address bytes are zero.
inline ulong4 short_hash(constant Params& p, ulong address, ulong4 payload) {
    STATE_DECL
    a0 = p.pp[0]; a1 = p.pp[1]; a2 = address; a3 = 0;
    a4 = payload.x; a5 = payload.y; a6 = payload.z; a7 = payload.w;
    a8 = 1; a9 = 0; a10 = 0; a11 = 0; a12 = 0; a13 = 0; a14 = 0; a15 = 0;
    a16 = END_BIT; a17 = 0; a18 = 0; a19 = 0; a20 = 0; a21 = 0; a22 = 0; a23 = 0; a24 = 0;
    KECCAK_F()
    return ulong4(a0, a1, a2, a3);
}

inline Pair starts(constant Params& p, uint leaf, uint pair) {
    ulong4 hash = short_hash(p, ulong(leaf) | (ulong(pair) << 32),
                             ulong4(p.seed[0], p.seed[1], p.seed[2], p.seed[3]));
    return {hash.xy, hash.zw};
}

inline Pair step_pair(constant Params& p, uint leaf, uint pair, uint step, Pair value) {
    ulong address = ulong(leaf) | (ulong(1u + 32u * step) << 56);
    uint even = 2u * pair;
    return {short_hash(p, address, ulong4(value.even, ulong(even), 0ul)).xy,
            short_hash(p, address, ulong4(value.odd, ulong(even + 1u), 0ul)).xy};
}

inline Pair full_pair(constant Params& p, uint leaf, uint pair) {
    Pair value = starts(p, leaf, pair);
    for (uint step = 0; step < 3; ++step) {
        value = step_pair(p, leaf, pair, step, value);
    }
    return value;
}

inline void permute(thread ulong* state) {
    STATE_DECL
    LOAD25(state)
    KECCAK_F()
    state[0]=a0; state[1]=a1; state[2]=a2; state[3]=a3; state[4]=a4;
    state[5]=a5; state[6]=a6; state[7]=a7; state[8]=a8; state[9]=a9;
    state[10]=a10; state[11]=a11; state[12]=a12; state[13]=a13; state[14]=a14;
    state[15]=a15; state[16]=a16; state[17]=a17; state[18]=a18; state[19]=a19;
    state[20]=a20; state[21]=a21; state[22]=a22; state[23]=a23; state[24]=a24;
}

// 4 prefix words and 128 endpoint words. Specialize the same sponge for device and threadgroup pointers.
template<typename Ends>
inline ulong2 finish_leaf(constant Params& p, uint leaf, Ends ends) {
    ulong state[25] = {};
    state[0] = p.pp[0];
    state[1] = p.pp[1];
    state[2] = ulong(leaf) | (2ul << 56);
    uint lane = 4;
    for (uint chain = 0; chain < 64; ++chain) {
        ulong2 value = ends[chain];
        for (uint half_index = 0; half_index < 2; ++half_index) {
            state[lane++] ^= value[half_index];
            if (lane == 17) {
                permute(state);
                lane = 0;
            }
        }
    }
    state[lane] ^= 1ul;
    state[16] ^= END_BIT;
    permute(state);
    return ulong2(state[0], state[1]);
}

kernel void wots_fused(constant Params& p [[buffer(0)]], device ulong2* result [[buffer(1)]],
                       threadgroup ulong2* ends [[threadgroup(0)]],
                       uint gid [[thread_position_in_grid]], uint local [[thread_index_in_threadgroup]]) {
    uint row = gid / 32;
    uint pair = gid % 32;
    if (row < p.count) {
        Pair value = full_pair(p, p.first + row, pair);
        ends[2 * local] = value.even;
        ends[2 * local + 1] = value.odd;
    }
    // Padded threads take the barrier too. Each valid row always has all 32 pairs.
    threadgroup_barrier(mem_flags::mem_threadgroup);
    if (row < p.count && pair == 0) {
        result[row] = finish_leaf(p, p.first + row, ends + 2 * local);
    }
}

kernel void wots_chains(constant Params& p [[buffer(0)]], device ulong2* ends [[buffer(1)]],
                        uint gid [[thread_position_in_grid]]) {
    uint row = gid / 32;
    if (row >= p.count) return;
    Pair value = full_pair(p, p.first + row, gid % 32);
    ends[2 * gid] = value.even;
    ends[2 * gid + 1] = value.odd;
}

kernel void wots_finish(constant Params& p [[buffer(0)]], device const ulong2* ends [[buffer(1)]],
                        device ulong2* result [[buffer(2)]], uint row [[thread_position_in_grid]]) {
    if (row < p.count) {
        result[row] = finish_leaf(p, p.first + row, ends + row * 64);
    }
}

kernel void wots_first(constant Params& p [[buffer(0)]], device ulong2* values [[buffer(1)]],
                       uint gid [[thread_position_in_grid]]) {
    uint row = gid / 32;
    if (row >= p.count) return;
    uint leaf = p.first + row;
    uint pair = gid % 32;
    Pair value = step_pair(p, leaf, pair, 0, starts(p, leaf, pair));
    values[2 * gid] = value.even;
    values[2 * gid + 1] = value.odd;
}

// Each thread owns its two values across serial dispatches, so the buffer can be updated in place.
inline void advance_pair(constant Params& p, device ulong2* values, uint gid, uint step) {
    uint row = gid / 32;
    if (row >= p.count) return;
    Pair previous = {values[2 * gid], values[2 * gid + 1]};
    Pair next = step_pair(p, p.first + row, gid % 32, step, previous);
    values[2 * gid] = next.even;
    values[2 * gid + 1] = next.odd;
}

kernel void wots_second(constant Params& p [[buffer(0)]], device ulong2* values [[buffer(1)]],
                        uint gid [[thread_position_in_grid]]) {
    advance_pair(p, values, gid, 1);
}

kernel void wots_third(constant Params& p [[buffer(0)]], device ulong2* values [[buffer(1)]],
                       uint gid [[thread_position_in_grid]]) {
    advance_pair(p, values, gid, 2);
}

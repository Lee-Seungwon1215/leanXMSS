// Each input has its own public parameter and leaf index. A digest has two little-endian words.
inline ulong end_word(device const ulong2 *ends, uint stride, uint i) {
    return ends[(i >> 1) * stride][i & 1u];
}

// Hash the 32-byte prefix and 64 chain ends. One Keccak rate block holds 17 words.
inline ulong2 verify_leaf(device const VerifyInput &row, device const ulong2 *ends, uint stride) {
    ulong s[25] = {};
    s[0] = row.pp[0];
    s[1] = row.pp[1];
    s[2] = ulong(row.leaf) | (2ul << 56);
    #pragma unroll
    for (uint j = 0; j < 13; ++j) s[4 + j] = end_word(ends, stride, j);
    permute(s);
    #pragma unroll 1
    for (uint k = 0; k < 6; ++k) {
        #pragma unroll
        for (uint j = 0; j < 17; ++j) s[j] ^= end_word(ends, stride, 13 + 17 * k + j);
        permute(s);
    }
    #pragma unroll
    for (uint j = 0; j < 13; ++j) s[j] ^= end_word(ends, stride, 115 + j);
    s[13] ^= 1ul;
    s[16] ^= END_BIT;
    permute(s);
    return ulong2(s[0], s[1]);
}

// tree::node uses a fresh Keccak state for every parent.
inline ulong2 verify_parent(device const VerifyInput &row, uint index, uint level, ulong2 left, ulong2 right) {
    STATE_DECL
    a0 = row.pp[0]; a1 = row.pp[1];
    a2 = ulong(index) | (ulong(level) << 32) | (3ul << 56); a3 = 0;
    a4 = left.x; a5 = left.y; a6 = right.x; a7 = right.y;
    a8 = 1; a9 = 0; a10 = 0; a11 = 0; a12 = 0; a13 = 0; a14 = 0; a15 = 0;
    a16 = END_BIT; a17 = 0; a18 = 0; a19 = 0; a20 = 0; a21 = 0; a22 = 0; a23 = 0; a24 = 0;
    KECCAK_F()
    return ulong2(a0, a1);
}

inline ulong2 fold_path(device const VerifyInput &row, ulong2 node, device const ulong2 *auth, uint stride) {
    uint index = row.leaf;
    #pragma unroll 1
    for (uint level = 0; level < 32; ++level) {
        ulong2 sibling = auth[level * stride];
        bool right = (index & 1u) != 0;
        index >>= 1;
        node = verify_parent(row, index, level + 1, right ? sibling : node, right ? node : sibling);
    }
    return node;
}

kernel void leaf_only(device const VerifyInput *rows [[buffer(0)]], device const ulong2 *ends [[buffer(1)]],
                      device ulong2 *leaves [[buffer(2)]], uint row [[thread_position_in_grid]]) {
    leaves[row] = verify_leaf(rows[row], ends + row * 64u, 1);
}

kernel void path_only(device const VerifyInput *rows [[buffer(0)]], device const ulong2 *leaves [[buffer(1)]],
                      device const ulong2 *auth [[buffer(2)]], device ulong2 *roots [[buffer(3)]],
                      uint row [[thread_position_in_grid]]) {
    roots[row] = fold_path(rows[row], leaves[row], auth + row * 32u, 1);
}

template<bool column_ends, bool column_auth>
inline void verify_fused(device const VerifyInput *rows, device const ulong2 *ends, device const ulong2 *auth,
                         device ulong2 *roots, uint row, uint n) {
    ulong2 leaf = verify_leaf(rows[row], ends + (column_ends ? row : row * 64u), column_ends ? n : 1u);
    roots[row] = fold_path(rows[row], leaf, auth + (column_auth ? row : row * 32u), column_auth ? n : 1u);
}

#define FUSED_ARGS device const VerifyInput *rows [[buffer(0)]], device const ulong2 *ends [[buffer(1)]], \
    device const ulong2 *auth [[buffer(2)]], device ulong2 *roots [[buffer(3)]], \
    uint row [[thread_position_in_grid]], uint grid [[threads_per_grid]]
kernel void fused_1(FUSED_ARGS) { verify_fused<false, false>(rows, ends, auth, roots, row, grid); }
kernel void fused_2(FUSED_ARGS) { verify_fused<true,  false>(rows, ends, auth, roots, row, grid); }
kernel void fused_3(FUSED_ARGS) { verify_fused<false, true >(rows, ends, auth, roots, row, grid); }
kernel void fused_4(FUSED_ARGS) { verify_fused<true,  true >(rows, ends, auth, roots, row, grid); }
#undef FUSED_ARGS

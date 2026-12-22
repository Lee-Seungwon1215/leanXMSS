#define XMSS_N 20
#define XMSS_V 80u
#define XMSS_TARGET 160u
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


// XMSS_N, XMSS_V and XMSS_TARGET are fixed by this release.
// Keep public data packed even for 18-byte values. The last lane has only 16 or 32 bits.
#define HW (XMSS_N/2u)
#define PREFIX (XMSS_N + 22u)
#define LEAF_WORDS (HW * XMSS_V)
struct Digest { ulong x; ulong y; ulong z; };

template<class P>
inline ulong load64(P p) {
    return ulong(p[0]) | ulong(p[1])<<16 | ulong(p[2])<<32 | ulong(p[3])<<48;
}
template<class P>
inline void store64(P p, ulong word) {
    #pragma unroll
    for (uint i=0;i<4;++i) p[i]=ushort(word>>(16u*i));
}
template<class P>
inline Digest read_digest(P p) {
    ulong top = ulong(p[8]);
#if XMSS_N == 20
    top |= ulong(p[9])<<16;
#endif
    return {load64(p),load64(p+4),top};
}
template<class P>
inline void write_digest(P p, Digest value) {
    store64(p,value.x); store64(p+4,value.y);
    p[8]=ushort(value.z);
#if XMSS_N == 20
    p[9]=ushort(value.z>>16);
#endif
}

inline Digest truncate_state(thread const ulong *s) {
#if XMSS_N == 18
    return {s[0],s[1],s[2] & 0xfffful};
#else
    return {s[0],s[1],s[2] & 0xfffffffful};
#endif
}

// The word offsets below are compile-time constants after inlining.
inline void xor_byte(thread ulong *s, uint pos, uint b) {
    s[pos/8u] ^= ulong(b & 255u)<<((pos%8u)*8u);
}
inline void put_be32(thread ulong *s, uint pos, uint x) {
    #pragma unroll
    for (uint j=0;j<4;++j) xor_byte(s,pos+j,x>>(24u-8u*j));
}

// Layer and tree are both zero. ADRSc uses one type byte followed by three BE32 words.
inline void start_hash(thread ulong *s, Digest pp, uint type, uint key, uint w2, uint w3) {
    s[0]=pp.x; s[1]=pp.y; s[2]=pp.z;
    xor_byte(s,XMSS_N+9u,type);
    put_be32(s,XMSS_N+10u,key);
    put_be32(s,XMSS_N+14u,w2);
    put_be32(s,XMSS_N+18u,w3);
}
template<uint POS>
inline void put64(thread ulong *s, ulong v) {
    constexpr uint shift = POS%8u*8u;
    s[POS/8u] ^= v<<shift;
    if (shift!=0) s[POS/8u+1] ^= v>>((64u-shift)&63u);
}
template<uint POS>
inline void put_digest(thread ulong *s, Digest v) {
    put64<POS>(s,v.x); put64<POS+8u>(s,v.y); put64<POS+16u>(s,v.z);
}
inline void pad_one(thread ulong *s, uint len, uint suffix) {
    xor_byte(s,len,suffix); s[16]^=END_BIT;
}
inline Digest chain_step(Digest pp, uint leaf, uint i, uint step, Digest d) {
    ulong s[25]={};
    start_hash(s,pp,0,leaf,i,step);
    put_digest<PREFIX>(s,d);
    pad_one(s,PREFIX+XMSS_N,1);
    permute(s);
    return truncate_state(s);
}

// Absorb exactly P | ADRSc(WOTS_PK, e) | V packed endpoints, including split values at rate boundaries.
template<class P>
inline Digest finish_leaf(Digest pp, uint leaf, P ends) {
    ulong s[25]={};
    start_hash(s,pp,1,leaf,0,0);
    constexpr uint first = (136u-PREFIX)/2u;
    #pragma unroll
    for (uint i=0;i<first;++i) {
        uint h=PREFIX/2u+i;
        s[h/4u] ^= ulong(ends[i]) << (16u*(h%4u));
    }
    permute(s);
    constexpr uint full=(LEAF_WORDS-first)/68u;
    for (uint b=0;b<full;++b) {
        #pragma unroll
        for (uint k=0;k<17;++k) s[k]^=load64(ends+first+68u*b+4u*k);
        permute(s);
    }
    constexpr uint last=first+68u*full;
    #pragma unroll
    for (uint i=0;i<LEAF_WORDS-last;++i)
        s[i/4u]^=ulong(ends[last+i])<<(16u*(i%4u));
    pad_one(s,2u*(LEAF_WORDS-last),1);
    permute(s);
    return truncate_state(s);
}

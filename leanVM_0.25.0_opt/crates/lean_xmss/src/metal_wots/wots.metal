
// The host pads the public parameter to 20 bytes. Only XMSS_N bytes enter the hash.
struct Params { ushort pp[10]; ushort seed[16]; uint first; uint count; };

// One continuous SHAKE256 stream per WOTS key, across all V chains.
template<class Output>
inline void starts(constant Params &p, uint leaf, Output out) {
    ulong s[25]={};
    start_hash(s,read_digest(p.pp),5,leaf,0,0);
    put64<PREFIX>(s,load64(p.seed));
    put64<PREFIX+8u>(s,load64(p.seed+4));
    put64<PREFIX+16u>(s,load64(p.seed+8));
    put64<PREFIX+24u>(s,load64(p.seed+12));
    pad_one(s,PREFIX+32u,0x1fu);
    for (uint b=0;b<LEAF_WORDS/68u;++b) {
        permute(s);
        #pragma unroll
        for (uint k=0;k<17u;++k) store64(out+68u*b+k*4u,s[k]);
    }
    constexpr uint rem=LEAF_WORDS%68u;
    if (rem>0) {
        permute(s);
        #pragma unroll
        for (uint i=0;i<rem/4u;++i) store64(out+LEAF_WORDS-rem+4u*i,s[i]);
    }
}

// InterLeaf uses one SHAKE256 stream per thread. The next pass replaces every start
// in the private buffer with its endpoint before wots_finish reads the row.
kernel void wots_starts(constant Params &p [[buffer(0)]], device ushort *values [[buffer(1)]],
                        uint row [[thread_position_in_grid]]) {
    starts(p,p.first+row,values+row*LEAF_WORDS);
}
kernel void wots_endpoints(constant Params &p [[buffer(0)]], device ushort *values [[buffer(1)]],
                           uint job [[thread_position_in_grid]]) {
    uint leaf=p.first+job/XMSS_V, i=job%XMSS_V;
    device ushort *value=values+job*HW;
    Digest d=read_digest(value), pp=read_digest(p.pp);
    for (uint j=0;j<3u;++j) d=chain_step(pp,leaf,i,j,d);
    write_digest(value,d);
}

// Each group owns one whole leaf. A group can be narrower or wider than the number of chains.
template<uint STEPS, bool FUSED>
inline void begin_leaf(constant Params &p, device ushort *out, threadgroup ushort *local,
                       uint row, uint lane, uint width) {
    uint e=p.first+row;
    Digest pp=read_digest(p.pp);
    if (lane==0) starts(p,e,local);
    threadgroup_barrier(mem_flags::mem_threadgroup);
    for (uint i=lane;i<XMSS_V;i+=width) {
        Digest d=read_digest(local+i*HW);
        for (uint j=0;j<STEPS;++j) d=chain_step(pp,e,i,j,d);
        if (FUSED) write_digest(local+i*HW,d);
        else write_digest(out+row*LEAF_WORDS+i*HW,d);
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    if (FUSED && lane==0) write_digest(out+row*HW,finish_leaf(pp,e,local));
}

#define START_ARGS constant Params &p [[buffer(0)]], device ushort *out [[buffer(1)]], \
    threadgroup ushort *scratch [[threadgroup(0)]], uint3 row [[threadgroup_position_in_grid]], \
    uint tid [[thread_index_in_threadgroup]], uint3 size [[threads_per_threadgroup]]
kernel void wots_fused(START_ARGS)  { begin_leaf<3,true>(p,out,scratch,row.x,tid,size.x); }
kernel void wots_chains(START_ARGS) { begin_leaf<3,false>(p,out,scratch,row.x,tid,size.x); }
kernel void wots_first(START_ARGS)  { begin_leaf<1,false>(p,out,scratch,row.x,tid,size.x); }
#undef START_ARGS

inline void advance(constant Params &p, device ushort *values, uint job, uint step) {
    uint row=job/XMSS_V, i=job%XMSS_V;
    device ushort *d=values+job*HW;
    write_digest(d,chain_step(read_digest(p.pp),p.first+row,i,step,read_digest(d)));
}
kernel void wots_second(constant Params &p [[buffer(0)]], device ushort *data [[buffer(1)]],
                        uint job [[thread_position_in_grid]]) { advance(p,data,job,1); }
kernel void wots_third(constant Params &p [[buffer(0)]], device ushort *data [[buffer(1)]],
                       uint job [[thread_position_in_grid]]) { advance(p,data,job,2); }
kernel void wots_finish(constant Params &p [[buffer(0)]], device const ushort *ends [[buffer(1)]],
                        device ushort *out [[buffer(2)]], uint row [[thread_position_in_grid]]) {
    write_digest(out+row*HW,finish_leaf(read_digest(p.pp),p.first+row,ends+row*LEAF_WORDS));
}

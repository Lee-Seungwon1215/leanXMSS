
// Keep the original jobs in vote-major order for all schedules.
struct VerifyInput { ushort pp[10]; uint leaf; uchar digits[XMSS_V]; uint stride; };
inline void complete_chain(device const VerifyInput *rows, device ushort *values, uint job) {
    uint i=job%XMSS_V, row=job/XMSS_V;
    device const VerifyInput &r=rows[row];
    uint j=r.digits[i];
    if (j==3u) return;
    uint pos=(r.stride!=0) ? i*r.stride+row : job;
    device ushort *dst=values+pos*HW;
    Digest v=read_digest(dst), pp=read_digest(r.pp);
    for (;j<3u;++j) v=chain_step(pp,r.leaf,i,j,v);
    write_digest(dst,v);
}
kernel void verify_flat(device const VerifyInput *rows [[buffer(0)]], device ushort *values [[buffer(1)]],
                        uint tid [[thread_position_in_grid]]) {
    complete_chain(rows,values,tid);
}
kernel void verify_pair(device const VerifyInput *rows [[buffer(0)]], device ushort *values [[buffer(1)]],
                        uint tid [[thread_position_in_grid]]) {
    constexpr uint half_v=XMSS_V/2u;
    uint first=XMSS_V*(tid/half_v)+tid%half_v;
    complete_chain(rows,values,first);
    complete_chain(rows,values,first+half_v);
}
kernel void verify_indexed(device const VerifyInput *rows [[buffer(0)]], device ushort *values [[buffer(1)]],
                           device const uint *jobs [[buffer(2)]], uint tid [[thread_position_in_grid]]) {
    complete_chain(rows,values,jobs[tid]);
}

// The postprocessing routes mirror m2-baseline/metal-verify. Each row has a separate public key.
inline Digest parent_hash(Digest pp,uint level,uint index,Digest left,Digest right) {
#if XMSS_N == 20
    // The 42-byte prefix puts the children at byte offsets 42 and 62.
    ulong ix=ulong((index>>24)|((index>>8)&0xff00u)|((index<<8)&0xff0000u)|(index<<24));
    STATE_DECL
    a0=pp.x; a1=pp.y; a2=pp.z; a3=2ul<<40;
    a4=(ulong(level)<<40)|(ix<<48);
    a5=(ix>>16)|(left.x<<16);
    a6=(left.x>>48)|(left.y<<16);
    a7=(left.y>>48)|(left.z<<16)|(right.x<<48);
    a8=(right.x>>16)|(right.y<<48);
    a9=(right.y>>16)|(right.z<<48);
    a10=(right.z>>16)|(1ul<<16);
    a11=0; a12=0; a13=0; a14=0; a15=0; a16=END_BIT; a17=0;
    a18=0; a19=0; a20=0; a21=0; a22=0; a23=0; a24=0;
    KECCAK_F()
    return {a0,a1,a2&0xfffffffful};
#else
    ulong s[25]={};
    start_hash(s,pp,2,0,level,index);
    put_digest<PREFIX>(s,left);
    put_digest<PREFIX+XMSS_N>(s,right);
    pad_one(s,PREFIX+2u*XMSS_N,1);
    permute(s);
    return truncate_state(s);
#endif
}
inline Digest fold_path(Digest pp,uint e,Digest cur,device const ushort *auth,uint stride) {
    for (uint z=0;z<32u;++z) {
        Digest sib=read_digest(auth+z*HW*stride);
        bool right=(e&1u)!=0;
        e>>=1;
        cur=parent_hash(pp,z+1u,e,right?sib:cur,right?cur:sib);
    }
    return cur;
}
kernel void leaf_only(device const VerifyInput *rows [[buffer(0)]],device const ushort *ends [[buffer(1)]],
                      device ushort *leaves [[buffer(2)]],uint row [[thread_position_in_grid]]) {
    write_digest(leaves+row*HW,finish_leaf(read_digest(rows[row].pp),rows[row].leaf,ends+row*LEAF_WORDS));
}
kernel void path_only(device const VerifyInput *rows [[buffer(0)]],device const ushort *leaves [[buffer(1)]],
                      device const ushort *auth [[buffer(2)]],device ushort *roots [[buffer(3)]],
                      uint row [[thread_position_in_grid]]) {
    write_digest(roots+row*HW,fold_path(read_digest(rows[row].pp),rows[row].leaf,
        read_digest(leaves+row*HW),auth+row*32u*HW,1));
}
struct Column {
    device const ushort *p;
    uint stride;
    uint offset;
    Column operator+(uint n) const thread { return {p,stride,offset+n}; }
    ushort operator[](uint i) const thread {
        i+=offset;
        return p[(i/HW)*stride*HW+i%HW];
    }
};
#define FUSED_ARGS device const VerifyInput *rows [[buffer(0)]], device const ushort *ends [[buffer(1)]], \
    device const ushort *auth [[buffer(2)]], device ushort *roots [[buffer(3)]], \
    uint row [[thread_position_in_grid]], uint grid [[threads_per_grid]]
template<bool END_COL, bool AUTH_COL>
inline void verify_fused(device const VerifyInput *rows,device const ushort *ends,device const ushort *auth,
                         device ushort *roots,uint row,uint n) {
    Digest pp=read_digest(rows[row].pp);
    uint e=rows[row].leaf;
    Digest d;
    if (END_COL) {
        Column col={ends+row*HW,n,0};
        d=finish_leaf(pp,e,col);
    } else d=finish_leaf(pp,e,ends+row*LEAF_WORDS);
    device const ushort *path=auth+row*(AUTH_COL?1u:32u)*HW;
    write_digest(roots+row*HW,fold_path(pp,e,d,path,AUTH_COL?n:1u));
}
kernel void fused_1(FUSED_ARGS) { verify_fused<false,false>(rows,ends,auth,roots,row,grid); }
kernel void fused_2(FUSED_ARGS) { verify_fused<true,false>(rows,ends,auth,roots,row,grid); }
kernel void fused_3(FUSED_ARGS) { verify_fused<false,true>(rows,ends,auth,roots,row,grid); }
kernel void fused_4(FUSED_ARGS) { verify_fused<true,true>(rows,ends,auth,roots,row,grid); }
#undef FUSED_ARGS

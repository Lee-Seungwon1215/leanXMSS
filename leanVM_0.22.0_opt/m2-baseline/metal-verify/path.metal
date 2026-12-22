// A new 64-byte node input at each height. No inherited sponge state.
inline ulong2 parent_keccak(device const VerifyInput& p,uint index,uint level,ulong2 left,ulong2 right){
    STATE_DECL
    a0=p.pp[0]; a1=p.pp[1];
    a2=ulong(index) | (ulong(level)<<32) | (3ul<<56); a3=0;
    a4=left.x; a5=left.y; a6=right.x; a7=right.y;
    a8=1; a9=0; a10=0; a11=0; a12=0; a13=0; a14=0; a15=0;
    a16=END_BIT; a17=0; a18=0; a19=0; a20=0; a21=0; a22=0; a23=0; a24=0;
    KECCAK_F()
    return ulong2(a0,a1);
}
#define ROWS device const VerifyInput* rows [[buffer(0)]]
#define ROW uint r [[thread_position_in_grid]]

"""Generate specialized MSL from the checked-in WOTS Keccak implementation.
The original source stays byte-identical. No CUDA hash or address is reused.
"""
from pathlib import Path
def segment(s,a,b):
    i=s.index(a);return s[i:s.index(b,i)]
def generate(lib):
    w=(lib/'metal_wots/wots.metal').read_text()
    chains=(lib/'metal_chains/chains.metal').read_text()
    out=[w[:w.index('struct Params')],segment(w,'inline void permute','// 4 prefix words'),chains[:chains.index('// A job')]]
    c=segment(chains,'inline void complete_chain','kernel void verify_flat')
    c=c.replace('complete_chain','complete_column').replace('    ulong2 v = values[job];','    const uint pos=i*row.reserved + job/64u;\n    ulong2 v=values[pos];').replace('values[job] = v','values[pos] = v')
    assert 'values[job]' not in c
    out.extend([c,chains[chains.index('kernel void verify_indexed'):].replace('verify_indexed','chain_column').replace('complete_chain','complete_column')])
    # Adapt the existing finish_leaf loop to individual pp and leaf fields.
    original=segment(w,'inline ulong2 finish_leaf','kernel void wots_fused')
    original=original.replace('finish_leaf(constant Params& p, uint leaf, Ends ends)','leaf_orig(device const VerifyInput& p, uint leaf, device const ulong2* ends, uint stride)').replace('ends[chain]','ends[chain*stride]')
    out.append(original)
    for name,rounds in [('r4',4),('r24',24)]:
        out.append(segment(w,'inline void permute','// 4 prefix words').replace('void permute(',f'void permute_{name}(').replace('    KECCAK_F()',
            f'    #pragma unroll {rounds}\n    for(uint r_=0;r_<24;++r_) KECCAK_ROUND(KRC[r_])'))
    # The 17th word can split a 16-byte digest. Logical ordering never depends on Sorted job order.
    out.append('''inline ulong word_at(device const ulong2* ends,uint stride,uint word) {
        return ends[(word >> 1)*stride][word & 1u];
    }''')
    for name,unroll in [('base','1'),('part','2'),('full','6'),('r4','1'),('r24','1')]:
        perm='permute' if name not in ('r4','r24') else 'permute_'+name
        out.append(f'''inline ulong2 leaf_{name}(device const VerifyInput& p, uint leaf, device const ulong2* ends, uint stride) {{
    ulong s[25]={{}};
    s[0]=p.pp[0]; s[1]=p.pp[1]; s[2]=ulong(leaf) | (2ul<<56);
    // P and address precede the first 13 words of chain values.
    #pragma unroll
    for (uint j=0;j<13;j++) s[4+j]=word_at(ends,stride,j);
    {perm}(s);
    #pragma unroll {unroll}
    for (uint k=0;k<6;k++){{
        #pragma unroll
        for (uint j=0;j<17;j++) s[j]^=word_at(ends,stride,13+17*k+j);
        {perm}(s);
    }}
    #pragma unroll
    for (uint j=0;j<13;j++) s[j]^=word_at(ends,stride,115+j);
    s[13]^=1ul; s[16]^=END_BIT;
    {perm}(s);
    return ulong2(s[0],s[1]);
}}''')
    out.append((Path(__file__).parent/'path.metal').read_text())
    for name,unroll,mask in [('base',1,False),('part',4,False),('full',32,False),('mask',1,True)]:
        order='''ulong2 flip = (cur ^ sib) & ulong2(0ul - ulong(idx & 1u));
        left=cur ^ flip; right=sib ^ flip;''' if mask else '''if ((idx & 1u)==0u){ left=cur; right=sib; }
        else { left=sib; right=cur; }'''
        out.append(f'''template<bool trace>
inline ulong2 fold_{name}(device const VerifyInput& p, ulong2 cur, device const ulong2* auth, uint stride, device ulong2* nodes){{
    uint idx=p.leaf;
    #pragma unroll {unroll}
    for(uint z=0;z<32;++z){{
        ulong2 sib=auth[z*stride],left,right;
        {order}
        idx >>= 1;
        cur=parent_keccak(p,idx,z+1,left,right);
        if(trace) nodes[z]=cur;
    }}
    return cur;
}}''')
    for leaf in ('orig','base','part','full','r4','r24'):
        out.append(f'''kernel void leaf_only_{leaf}(ROWS, device const ulong2* ends [[buffer(1)]],
        device ulong2* leaves [[buffer(2)]], ROW){{
    leaves[r]=leaf_{leaf}(rows[r],rows[r].leaf,ends+r*64,1);
}}''')
    for path in ('base','part','full','mask'):
        out.append(f'''kernel void path_only_{path}(ROWS, device const ulong2* leaves [[buffer(1)]],
        device const ulong2* auth [[buffer(2)]], device ulong2* roots [[buffer(3)]], ROW){{
    roots[r]=fold_{path}<false>(rows[r],leaves[r],auth+r*32,1,roots);
}}''')
    for lname,pname in [('orig','base'),('base','base'),('full','base'),('part','base'),('r4','base'),('r24','base'),('orig','part'),('orig','full'),('orig','mask'),('base','mask'),('full','mask')]:
      for layout in range(1,5) if pname=='base' and lname in ('base','full','orig') else [1]:
        ends='ends+r,n' if layout in (2,4) else 'ends+r*64,1'
        auth='auth+r,n' if layout in (3,4) else 'auth+r*32,1'
        out.append(f'''kernel void fused_{layout}_{lname}_{pname}(ROWS, device const ulong2* ends [[buffer(1)]],
        device const ulong2* auth [[buffer(2)]], device ulong2* roots [[buffer(3)]], ROW){{
    const uint n=rows[r].reserved;
    ulong2 leaf=leaf_{lname}(rows[r],rows[r].leaf,{ends});
    roots[r]=fold_{pname}<false>(rows[r],leaf,{auth},roots);
}}''')
    # This extra entry is never part of latency or timing profiles. Compare each specialization's
    # true intermediate states before measurement, as well as its release kernel output.
    for leaf,path in [('base','base'),('orig','base'),('part','base'),('full','base'),('r4','base'),('r24','base'),('base','part'),('base','full'),('base','mask'),('orig','mask'),('orig','part'),('orig','full'),('full','mask')]:
        out.append(f'''kernel void debug_{leaf}_{path}(ROWS, device const ulong2* ends [[buffer(1)]],
        device const ulong2* auth [[buffer(2)]], device ulong2* nodes [[buffer(3)]],
        device const uint* layout [[buffer(4)]], ROW){{
    const uint n=rows[r].reserved;
    const bool ec=(*layout==2 || *layout==4), pc=(*layout>=3);
    ulong2 x=leaf_{leaf}(rows[r],rows[r].leaf,ends+(ec?r:r*64),ec?n:1);
    nodes[r*33]=x;
    fold_{path}<true>(rows[r],x,auth+(pc?r:r*32),pc?n:1,nodes+r*33+1);
}}''')
    return '\n'.join(out)

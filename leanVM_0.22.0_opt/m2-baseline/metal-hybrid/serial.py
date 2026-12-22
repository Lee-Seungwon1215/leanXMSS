def instrument(original):
    # Create a second copy only for the profiler. Latency uses the original serial loops.
    run=original[original.index('    fn run('):original.index('\n}\n\npub(crate) fn single')]
    run=run.replace('fn run(&mut self,','fn profiled(&mut self, st:&mut Stamps,')
    run=run.replace('            if self.jobs.is_some() {','            let start=obs::now();\n            if self.jobs.is_some() {')
    run=run.replace('        }\n        let mut threads = inputs.len()', '''            st.serial_classify+=obs::now()-start;
        }
        let start=obs::now();
        let mut threads = inputs.len()''')
    run=run.replace('        self.dispatch_batch(','''        st.t[2]=obs::now();
        st.serial_classify+=st.t[2]-start;
        self.dispatch_batch(''')
    assert run.count('serial_classify')==2
    verify=original[original.index('pub fn verify_batch('):original.index('\n#[cfg(test)]')]
    verify=verify.replace('verify_batch(votes:', 'profile_serial(st:&mut Stamps,votes:')
    verify=verify.replace('    let mut ends = vec!', '    st.t[1]=obs::now();\n    let mut ends = vec!')
    verify=verify.replace('    recover(&inputs, &mut ends)?;', '''    CONTEXT.with_borrow_mut(|slot|slot.as_mut().unwrap().profiled(st,&inputs,&mut ends))?;
    st.t[5]=obs::now();''')
    verify=verify.replace('        valid[i] = verify_path(pk, sig, wots::wots_leaf_hash(v.pp, v.leaf, row));','''        let start=obs::now();
        let leaf=wots::wots_leaf_hash(v.pp,v.leaf,row);
        st.serial_leaf+=obs::now()-start;
        valid[i]=verify_path(pk,sig,leaf);''')
    verify=verify.replace('    Ok(valid)','    st.t[6]=obs::now();\n    Ok(valid)')
    assert 'st.serial_leaf' in verify and 'profiled(st,' in verify
    return '\n// Generated from the previous serial implementation for profiling only.\nimpl Context {\n'+run+'\n}\n'+verify

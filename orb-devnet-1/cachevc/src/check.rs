// Read a sequence of test signatures verified against the separate stock Rust library.
use lean_xmss::{LeanXmssPublicKey,LeanXmssSignature,MESSAGE_LEN,PUB_KEY_SIZE,SIG_SIZE};
use std::io::{stdin,Read};
fn get<const N:usize>(input:&mut impl Read)->[u8;N]{
    let mut a=[0;N];input.read_exact(&mut a).unwrap();a
}
fn main(){
    let mut input=stdin().lock();
    let count=u32::from_le_bytes(get(&mut input));
    for _ in 0..count{
        let leaf=u32::from_le_bytes(get(&mut input));
        let mut msg=[0;MESSAGE_LEN];msg[..32].copy_from_slice(&get::<32>(&mut input));
        let pk=LeanXmssPublicKey::from_bytes(&get::<PUB_KEY_SIZE>(&mut input));
        let sig=LeanXmssSignature::from_bytes(&get::<SIG_SIZE>(&mut input));
        assert_eq!(leaf,sig.leaf_index());
        assert!(lean_xmss::verify(&pk,&msg,&sig));
        msg[0]^=1;
        assert!(!lean_xmss::verify(&pk,&msg,&sig));
    }
    assert_eq!(input.read(&mut[0u8]).unwrap(),0);
    println!("{}",count);
}

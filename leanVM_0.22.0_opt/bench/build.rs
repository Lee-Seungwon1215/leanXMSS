fn main() {
    #[cfg(feature = "m2-signposts")]
    {
        println!("cargo:rerun-if-changed=../m2-baseline/markers.c");
        cc::Build::new().file("../m2-baseline/markers.c").compile("m2_signposts");
    }
}

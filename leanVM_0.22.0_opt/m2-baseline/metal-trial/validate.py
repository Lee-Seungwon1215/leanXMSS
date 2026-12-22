"""Run setup-only and CPU/Metal regression checks after timing has finished."""
import json
import os
from pathlib import Path
import subprocess
import sys
from run import HERE,REPO,atomic,capture,read_json,write_json

out=Path(sys.argv[1]).resolve()
settings=read_json(out/"build-settings.json")["env"]
env=dict(os.environ,**settings)
env["PATH"]=str(Path(env["CARGO_HOME"])/"bin")+":"+env["PATH"]
release=out/"build/release"
rlib=next(release.rglob("libmetal_runtime-*.rlib"))
deps=sorted({p.parent for p in release.rglob("*.rlib")})
cmd=["rustc","--edition=2024","-C","target-cpu=native","-C","opt-level=3","-C","embed-bitcode=yes","-C","lto=thin",str(HERE/"probes/pipeline.rs"),
     "--extern",f"metal_runtime={rlib}","-o",str(out/"pipeline-probe")]
for path in deps: cmd.extend(["-L",f"dependency={path}"])
subprocess.run(cmd,cwd=REPO,env=env,check=True)
atomic(out/"pipeline-setup.tsv",capture([out/"pipeline-probe"]))
env["CARGO_TARGET_DIR"]=str(out/"regression-build")
tests=[]
for path,flags in [("cpu",[]),("metal",["--features","metal-trial"])]:
    cmd=["cargo","test","--locked","--offline","--release","-j","4","-p","lean_xmss",*flags,"--","--test-threads=1"]
    with (out/f"regression-{path}.log").open("w") as log:
        subprocess.run(cmd,env=env,cwd=REPO,stdout=log,stderr=subprocess.STDOUT,check=True)
    tests.append(cmd)
sysinfo=capture(["/usr/sbin/sysctl","machdep.cpu.brand_string","hw.physicalcpu","hw.memsize","hw.optional.arm.FEAT_SHA3"])
write_json(out/"environment.json",dict(platform=capture(["sw_vers"]).splitlines(),cpu=sysinfo.splitlines(),
           architecture=capture(["uname","-m"]).strip(),native_binary=capture(["file",out/"build/release/m2-trial-measure"]).strip(),
           metal_setup="separate fresh process, first request per entry; includes runtime shader compilation and pipeline creation; OS caches may be warm",
           commands=tests))

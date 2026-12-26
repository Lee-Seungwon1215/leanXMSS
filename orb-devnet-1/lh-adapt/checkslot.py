import sys, csv, json, struct, tempfile, subprocess
from pathlib import Path
from reference import build, HERE, WIDTHS
v=sys.argv[1]
root=HERE.parents[1]/f'leanVM_0.{v}.0/crates'
d=HERE.parent/f'data/slot{v}'
kat=(root/'lean_xmss/tests/lean_xmss/known_answer.hex').read_text().splitlines()
data=bytearray(bytes.fromhex(kat[0]+kat[1])+struct.pack('<I',256))
with (d/'00-cpu.csv').open() as f:
    rows=list(csv.DictReader(f))
assert len(rows)==256
for i,r in enumerate(rows):
    data.extend(struct.pack('<BBI',i,2,17)+bytes.fromhex(r['root']+r['pk']+r['signature'])+struct.pack('<Q',int(r['index'])))
with tempfile.TemporaryDirectory(dir=HERE) as tmp:
    b=build(root,'rustc',Path(tmp))
    result=subprocess.check_output([b],input=data).decode().strip()
    assert result=='256 256 256'
print(json.dumps(dict(version=v,official_cpu_byte_exact=256,wrong_message_rejected=256)))

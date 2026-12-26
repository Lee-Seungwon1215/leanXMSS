import csv,sys,math,zipfile
from pathlib import Path
base=Path(__file__).resolve().parent
sys.path.insert(0,str(base/'tools'))
import openpyxl
folder=Path(sys.argv[1]) if len(sys.argv)>1 else base/'tables'
file=folder/'Lighthouse-B3-cache.xlsx'
with zipfile.ZipFile(file) as z:assert z.testzip() is None
book=openpyxl.load_workbook(file,read_only=True,data_only=True)
rows=list(csv.DictReader((folder/'summary.csv').open()))
refill=list(csv.DictReader((folder/'refill.csv').open()))
stages=list(csv.DictReader((folder/'stages.csv').open()))
def check(name,values):
    for expected,act in zip(values,book[name].iter_rows(min_row=6,values_only=True)):
        version,n,k,c,a,s1,r1,g,b,s2,r2,x,y=act
        assert version==expected['version'] and n==int(expected['n']) and k==int(expected['sets'])
        for column,number in zip(('cpu_ms','cpu_cache_ms','gpu_ms','gpu_cache_ms'),(c,a,g,b)):
            assert math.isclose(number,float(expected[column]),rel_tol=1e-9)
        for v,target in zip([s1,r1,s2,r2,x,y],[1-a/c,c/a,1-b/g,g/b,c/g,a/b]):
            assert math.isclose(v,target,abs_tol=1e-7,rel_tol=1e-7),(name,n,v,target)
    if name!='핵심 결과':assert book[name].max_row==5+len(values)
for v in sorted(set(r['version'] for r in rows)):check('v'+v,[r for r in rows if r['version']==v])
check('주요 18개',[r for r in rows if r['sets']=='20'])
check('캐시 재생성',refill)
check('핵심 결과',[r for n in [1,8,64,256] for r in rows if int(r['n'])==n])
assert book['단계별 평균'].max_row==4+sum(r['condition']=='hit' for r in stages)
print('Excel tables, formulas and ZIP integrity OK',len(rows),len(refill))

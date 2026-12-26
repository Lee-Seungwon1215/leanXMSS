"""Korean summary tables and a compact, printable report. Standard library only."""
from pathlib import Path
from run import SIZES
import csv,json,sys
from statistics import median
base=Path(__file__).resolve().parent
V=['0.22','0.23','0.25']
keys=['cpu_ms','cpu_cache_ms','cpu_saved_pct','cpu_cache_x','gpu_ms','gpu_cache_ms','gpu_saved_pct','gpu_cache_x','speedup_off','speedup_on']
labels=['CPU 기존(ms)','CPU 적용(ms)','CPU 단축률(%)','CPU 자체 가속비','GPU 기존(ms)','GPU 적용(ms)','GPU 단축률(%)','GPU 자체 가속비','CPU/GPU 기존','CPU/GPU 적용']
def read(folder,filename):
    def parse(k,x):
        if k in ['version','condition','arm','series','order']:return x
        if not x:return None
        try:return int(x)
        except ValueError:return float(x)
    return [{k:parse(k,v) for k,v in r.items()} for r in csv.DictReader((folder/filename).open())]
def tbl(head,rows):
    return '\n'.join(['| '+' | '.join(head)+' |','|'+'---:|'*len(head)]+['| '+' | '.join(map(str,r))+' |' for r in rows])
def ms(x):return f'{x:,.2f}'
def pct(x):return f'{x:.2f}%'.replace('-','−')
def ratio(x):return f'{x:.2f}×'
def row(r):
    return [r['n'],r['sets'],ms(r['cpu_ms']),ms(r['cpu_cache_ms']),pct(r['cpu_saved_pct']),ms(r['gpu_ms']),ms(r['gpu_cache_ms']),pct(r['gpu_saved_pct']),ratio(r['speedup_off']),ratio(r['speedup_on'])]
head=['건수','세트','CPU 전','CPU 후','CPU 단축','GPU 전','GPU 후','GPU 단축','적용 전 CPU/GPU','적용 후 CPU/GPU']
def export(folder,filename,db):
    with (folder/filename).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow(['버전','서명 건수','반복 세트']+labels)
        for (v,n),r in db.items():w.writerow([v,n,r['sets']]+[round(r[k],6) for k in keys])
def main(folder):
    hits={(r['version'],r['n']):r for r in read(folder,'summary.csv')}
    cold={(r['version'],r['n']):r for r in read(folder,'refill.csv')}
    stages={(r['version'],r['n'],r['condition'],r['arm']):r for r in read(folder,'stages.csv')}
    versions=[v for v in V if (v,1) in hits]
    count=sorted(k[1] for k in hits if k[0]==versions[0])
    full=len(count)==256
    sets=sum(r['sets'] for r in hits.values())
    csets=sum(r['sets'] for r in cold.values())
    num=sum(r['sets']*r['n'] for r in hits.values())+sum(r['sets']*r['n'] for r in cold.values())
    win=sum(r['speedup_on_wins'] for r in hits.values())
    export(folder,'by-count.csv',hits)
    export(folder,'main-18.csv',{k:r for k,r in hits.items() if r['sets']==20})
    export(folder,'cache-rebuild.csv',cold)
    def service(v,k):
        s=stages[v,256,'hit',k]
        name={'cpu':'CPU 기존','cpu_cache':'CPU 적용','gpu':'GPU 기존','gpu_cache':'GPU 적용'}[k]
        return [v,name]+[f"{s[a]:.3f}" for a in ('enter_ms','db_ms','sign_ms','verify_ms','job_ms')]+[f"{s['db_pct']:.1f}%",f"{s['sign_pct']:.1f}%"]
    def p95(v,n):
        s=hits[v,n]
        return [v,n]+[ms(s[k+'_p95_ms']) for k in ('cpu','cpu_cache','gpu','gpu_cache')]
    def reference(v,n):
        s=hits[v,n]
        return [v,n,ratio(s['cpu_cache_x']),ratio(s['gpu_cache_x']),ratio(s['speedup_off']),ratio(s['speedup_on']),s['speedup_on_wins']]
    def counts(v):
        subset=[s for (t,n),s in hits.items() if t==v]
        return [v,sum(r['sets'] for r in subset),sum(r['cpu_cache_wins'] for r in subset),sum(r['gpu_cache_wins'] for r in subset),sum(r['speedup_on_wins'] for r in subset),sum(r['speedup_on']>1 for r in subset)]
    scope='1~256건 전수 측정' if full else '주요 18개 건수 중간 집계'
    note=''
    if full:
        g=hits['0.25',256]
        misses=cold['0.25',256]
        one=hits['0.25',1]
        note=f"""
0.25의 256건에서 GPU는 캐시를 재사용할 때 {ms(g['gpu_ms'])}ms에서 {ms(g['gpu_cache_ms'])}ms로 줄었다. GPU 내부의 전후 가속비는 {ratio(g['gpu_cache_x'])}였다. CPU도 {ratio(g['cpu_cache_x'])}로 비슷하게 개선돼 두 장치 사이의 가속비는 소수점 두 자리에서 {ratio(g['speedup_off'])}에서 {ratio(g['speedup_on'])}로 나타났다. 매번 다시 채운 4세트에서는 GPU 시간 단축률이 {pct(misses['gpu_saved_pct'])}였다.

같은 버전의 단건에서는 CPU가 {pct(one['cpu_saved_pct'])}, GPU가 {pct(one['gpu_saved_pct'])} 단축됐다. 두 장치의 단축률이 달라 CPU 대비 GPU 가속비는 {ratio(one['speedup_off'])}에서 {ratio(one['speedup_on'])}로 변했다. 시간과 배수는 반올림 전 수치로 계산했다.
"""
    s=f"""# Apple M2 · Lighthouse 하위 트리 캐시 전후 비교

{scope} · 2026년 12월 26일 · leanXMSS 서명 · 추가 리프 캐시 적용 전후의 동일 입력 교차 측정

## 캐시 적중 시 256건 전체 완료 시간

{tbl(['버전']+head[2:],[[v]+row(hits[v,256])[2:] for v in versions])}

{note}
시간 단위는 ms다. Lighthouse 검증자 저장소가 요청 묶음을 받은 시점부터 마지막 서명이 돌아오고 스트림이 종료될 때까지의 중앙값이다. DB에 리프 사용 이력을 기록하고 결과를 자체 검증하는 시간도 포함한다.

- 각 세트의 네 조건은 같은 버전과 같은 키, 투표, 리프 번호를 사용했다. 각 조건을 별도 DB에서 실행했고 캐시도 장치별로 독립적으로 채웠다. 같은 세트의 모든 서명 바이트와 후보 번호를 비교했다.
- 캐시 단축률은 같은 장치에서 100 × (1 − 적용 후 중앙값 ÷ 적용 전 중앙값)이다. 음수는 지연시간 증가다. 자체 가속비는 같은 장치에서 적용 전 시간 ÷ 적용 후 시간이다. CPU/GPU 가속비는 같은 캐시 조건에서 CPU 시간 ÷ GPU 시간이다. 1보다 크면 GPU가 더 빨랐다.
- 각 버전에서 1~10, 12, 14, 16, 24, 32, 64, 128, 256건은 적중 상태로 20세트씩 측정했다. {'나머지 238개 건수는 두 순서를 서로 뒤집어 2세트씩 측정했다. 이 구간은 탐색용이다.' if full else '나머지 건수는 중간 집계에서 제외했다.'} 4가지 실행 순서를 순환해 어느 두 조건을 잡아도 먼저 실행한 횟수가 같다.
- 아래 적중 결과는 256개 검증자 키 각각의 하위 트리를 준비한 뒤 계속 재사용한 조건이다. 처음 캐시를 채우거나 다시 만드는 비용은 별도로 제시한다.

## 장치별 가속비와 CPU 대비 GPU 가속비

{tbl(['버전','건수','CPU 자체','GPU 자체','적용 전 CPU/GPU','적용 후 CPU/GPU','적용 후 GPU 우세 / 20'],[reference(v,n) for v in versions for n in (1,8,64,256)])}

## 측정값 요약

{tbl(['버전','적중 세트','CPU 캐시 우세','GPU 캐시 우세','적용 후 GPU 우세','적용 후 GPU 중앙값 우세 건수 종류'],[counts(v) for v in versions])}

적중 {sets:,}세트 중 {win:,}세트에서 GPU의 전체 시간이 캐시를 적용한 CPU보다 짧았다. 재생성 {csets:,}세트를 더해 준비 실행을 제외한 서명 수는 조건당 {num:,}건이다.

## 캐시 적중 시 주요 건수별 측정값
"""
    for v in versions:s+=f'\n### {v}\n\n'+tbl(head,[row(hits[v,n]) for n in SIZES])+'\n'
    s+=f"""
## 캐시가 비어 있을 때의 비용

이 조건은 Metal과 Lighthouse가 준비된 상태에서 서명마다 해당 키의 캐시를 비우고 하위 트리를 다시 만들어 넣도록 했다. 각 건수마다 4세트를 실행했다. 비교 기준은 같은 재생성 세트에서 캐시를 끄고 측정한 값이다. 처음 프로세스를 시작하는 시간이나 실제 운영 중 자연스러운 미스율을 측정하지 않았다. 4세트의 작은 차이에는 실행 변동이 포함될 수 있다.

{tbl(['버전']+head,[[v]+row(cold[v,n]) for v in versions for n in (1,8,64,256)])}

## 적중 상태의 전체 완료 시간 p95

{tbl(['버전','건수','CPU 전','CPU 후','GPU 전','GPU 후'],[p95(v,n) for v in versions for n in (1,8,64,256)])}

20개를 정렬한 19번째 값이다. 표본 수가 작아 정밀한 지연 분포를 확정하기 어렵다. 2세트와 4세트 조건에는 p95를 계산하지 않았다.

## 256건 중 개별 작업의 단계별 평균 시간

{tbl(['버전','조건','진입 전','DB','서명','자체 검증','작업 전체','DB 비중','서명 비중'],[service(v,k) for v in versions for k in ('cpu','cpu_cache','gpu','gpu_cache')])}

요청 한 건당 평균 시간이다. 진입 전 시간은 요청 묶음 호출부터 개별 서명 함수 진입까지다. DB는 연결 대기와 트랜잭션 및 리프 사용 기록을 포함한다. 서명은 GPU 명령 대기까지 포함한다. 비중은 세트마다 각 단계의 합을 작업 스레드의 전체 작업 시간 합으로 나누어 평균했다. 병렬 구간을 합산해 전체 완료 시간을 계산할 수 없다.

## 구현과 해석 범위

- 한 키에서 현재 리프가 속한 블록 하나를 보관한다. 리프 1,024개와 상위 공개 노드를 포함한 0~9단계 2,046개가 대상이다. 한 장치에서 한 키당 공개 노드 데이터는 0.22에서 32,736 B, 0.23에서 36,828 B, 0.25에서 40,920 B다. 256키에서는 약 8.0 / 9.0 / 10.0 MiB이며 할당·잠금 비용은 별도다. 실험은 두 장치에 각각 독립된 슬롯을 유지했다.
- 캐시 미스에서는 원래 경로로 하위 트리를 만들고 상위 노드와 일치하는지 점검한 뒤 저장했다. 적중하면 하위 트리에서 인증 경로를 읽는다. 매번 다른 리프 번호를 사용하며 서명 결과나 일회용 비밀키는 저장하지 않는다.
- 기존 B3는 첫 후보 탐색에 리프 생성을 묶는다. 적중 시 리프 작업을 생략하고 B3의 16,384개 단위 후보 탐색을 Metal에서 실행한다. 요청마다 GPU 제출과 실행 시각을 확인했다. 후보 탐색 구간의 작업 범위가 바뀌므로 전체 결과를 리프 커널만의 속도 향상으로 해석할 수 없다.
- 8코어, 8 GB의 Apple M2 Mac mini에서 버전별 단일 바이너리로 네 조건을 비교했다. Lighthouse fbd087d의 로컬 Izar 서명 경로는 동시에 최대 8개 요청을 처리한다. 0.25는 기존 orb-devnet-1 실험의 기준 구성이고 0.22와 0.23에는 버전별 어댑터를 썼다.
- 합성 검증자 256개 키와 모의 에포크, 키당 1,024개 리프 범위를 사용했다. 서로 다른 버전은 배정과 순서를 맞췄고, 공개키와 서명 루트는 규격마다 다르다. 키 준비, 네트워크 전파, 부가 검산은 제외했다. 실제 네트워크의 키 교체, 캐시 적중률 및 합의 마감 성공률은 이 결과로 추정할 수 없다.
"""
    if full and (base/'oracle_results.json').exists():
        oracle=json.loads((base/'oracle_results.json').read_text())
        audits=json.loads((folder/'audit.json').read_text())
        assert len(audits)==len(oracle)==6
        assert {(r['version'],r['series'],r['positive'],r['wrong_root_rejected']) for r in oracle}=={(a['version'],a['series'],sum(a['signatures_per_arm'].values()),sum(a['signatures_per_arm'].values())) for a in audits}
        s+=f"\n공식 CPU 코드로 준비 실행을 포함한 서명 {sum(r['positive'] for r in oracle):,}건을 독립 검산했다. 모두 원래 메시지에서 통과했고 한 비트를 바꾼 메시지는 모두 거부됐다.\n"
    if full:
        s+='\n## 1~256건 전체 결과\n'
        for v in versions:s+=f'\n### {v} 전체\n\n'+tbl(head,[row(hits[v,n]) for n in count])+'\n'
    (folder/'REPORT.ko.md').write_text(s)
if __name__=='__main__':main(Path(sys.argv[1]) if len(sys.argv)>1 else base/'tables')

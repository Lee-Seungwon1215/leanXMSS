"""Generate Korean tables and an offline interactive reader from audited measurements."""
from pathlib import Path
import csv, json,sys
from run import SIZES
base=Path(__file__).resolve().parent
target=Path(sys.argv[1]) if len(sys.argv)>1 else base/'tables'
versions=['0.22','0.23','0.25']
def read(name):
    def parse(value):
        if not value:return None
        try:return float(value)
        except ValueError:return value
    with (target/(name+'.csv')).open() as f:
        return [{k:(x if k in ('version','backend','submissions') else parse(x)) for k,x in r.items()} for r in csv.DictReader(f)]
S={(r['version'],r['n']):r for r in read('summary')}
T={(r['version'],r['n'],r['backend']):r for r in read('stages')}
H={(r['version'],r['n'],r['submissions']):r for r in read('submissions')}
all_n=sorted(set(int(n) for v,n in S))
full=all_n==list(range(1,257))
assert full or all_n==SIZES
audits=json.loads((target/'audit.json').read_text())
wins=int(sum(s['gpu_wins'] for s in S.values()))
pairs=int(sum(s['pairs'] for s in S.values()))
count=sum(a['measured_per_backend'] for a in audits)
assert all(S[v,n]['pairs']==(20 if n in SIZES else 2) for v in versions for n in all_n)
assert len(S)==3*len(all_n)
def table(heading,rows):
    return '\n'.join(['| '+' | '.join(heading)+' |','|'+''.join('---:|' for _ in heading)]+['| '+' | '.join(str(a) for a in r)+' |' for r in rows])
def compact(n,v):
    s=S[v,n]
    return f"{s['cpu_ms']:,.2f} / {s['gpu_ms']:,.2f} / **{s['speedup']:.2f}×**"
def wide(n):
    return [n,int(S['0.25',n]['pairs'])]+[round(S[v,n][k],6) for v in versions for k in ('cpu_ms','gpu_ms','speedup','latency_reduction_pct')]
with (target/'by-count.csv').open('w',encoding='utf-8-sig',newline='') as f:
    w=csv.writer(f)
    w.writerow(['건수','버전별 반복 쌍']+[v+' '+x for v in versions for x in ('CPU 전체(ms)','GPU 전체(ms)','가속비(배)','시간 단축률(%)')])
    w.writerows(wide(n) for n in all_n)
def durations(v,n):
    r=S[v,n]
    return [v]+[f'{r[k]:,.2f}' for k in ('cpu_first_ms','gpu_first_ms','cpu_ms','gpu_ms','cpu_p95_ms','gpu_p95_ms')]+[f"{r['latency_reduction_pct']:.2f}%"]
def worker(v,b):
    t=T[v,256,b]
    return [v,b.upper()]+[f'{t[k]:.3f}' for k in ('enter_ms','db_total_ms','sign_ms','self_verify_ms','worker_ms')]+[f"{t['sign_share_worker_pct']:.1f}%",f"{t['worker_parallelism']:.2f}"]
def gpu(v,n):
    t=T[v,n,'gpu']
    return [v,n]+[f'{t[k]:.3f}' for k in ('sign_ms','trial_host_ms','device_ms','host_minus_device_ms')]+[f"{t['mean_submissions']:.2f}"]
def bins(v,g):
    t=H[v,256,g]
    return [v,g,int(t['signatures']),f"{t['mean_hashes']:,.0f}",f"{t['sign_ms']:.2f}",f"{t['device_ms']:.2f}",f"{t['host_minus_device_ms']:.2f}"]
def quality(v):
    a=[S[v,n] for n in all_n]
    d=S[v,256]
    return [v,int(sum(t['pairs'] for t in a)),int(sum(t['gpu_wins'] for t in a)),sum(t['speedup']>1 for t in a),f"{d['cpu_first_order_speedup']:.2f}×",f"{d['gpu_first_order_speedup']:.2f}×",f"{d['cpu_signatures_per_second']:.1f}",f"{d['gpu_signatures_per_second']:.1f}"]
def why(v):
    t=T[v,256,'cpu']
    return [v,f"{t['sign_ms']:.2f}",f"{t['trial_host_ms']:.2f}",f"{t['sign_other_ms']:.2f}",f"{100*t['sign_other_ms']/t['sign_ms']:.1f}%"]
validation=''
if full and (base/'oracle_results.json').exists():
    verified=json.loads((base/'oracle_results.json').read_text())
    assert {(r['version'],r['series'],r['positive'],r['wrong_root_rejected']) for r in verified}=={(a['version'],a['series'],a['total_per_backend'],a['total_per_backend']) for a in audits}
    total=sum(a['positive'] for a in verified)
    validation=f'\n\n공식 버전별 CPU 검증기로 준비 실행까지 포함해 일치한 서명 {total:,}개를 독립 검산했다. 모든 서명이 원래 메시지에서 통과했고, 메시지 한 비트를 바꾼 검사에서는 모두 거부됐다.'
detail='추가로 나머지 238개 건수는 CPU 먼저 한 번, GPU 먼저 한 번씩 총 2쌍을 측정했다. 이 구간에서 세부적인 순위나 꼬리 지연을 해석하기는 어렵다.' if full else '이 표는 20쌍을 측정한 18개 건수만 담았다.'
def span(n):
    values=[S[v,n]['speedup'] for v in versions]
    return f'{min(values):.2f}~{max(values):.2f}'
limits={r['workers'] for r in audits}
assert len(limits)==1
workers=limits.pop()
titles=['건수']+[v+' CPU / GPU / 배수' for v in versions]
text=f"""# Lighthouse에서 leanXMSS 다건 서명 비교

**256건이 모두 끝날 때까지 걸린 시간은 GPU를 사용할 때 0.22에서 {S['0.22',256]['latency_reduction_pct']:.2f}%, 0.23에서 {S['0.23',256]['latency_reduction_pct']:.2f}%, 0.25에서 {S['0.25',256]['latency_reduction_pct']:.2f}% 줄었다.** 단건의 {span(1)}배 가속이 256건에서는 {span(256)}배였다. CPU도 여러 코어로 동시에 서명하며 GPU에서는 키마다 따로 제출한 명령이 같은 큐를 공유한다.

## 처리 시간과 가속비

한 칸은 **CPU 전체 시간(ms) / GPU 전체 시간(ms) / 가속비** 순서다. 같은 버전과 건수에서 CPU와 GPU의 전체 완료 시간 중앙값을 각각 구한 뒤 CPU 값을 GPU 값으로 나눴다. 각 건수에서 서로 다른 N개의 키로 같은 투표에 한 번씩 서명했다.

{table(titles,[[n]+[compact(n,v) for v in versions] for n in SIZES])}

위 18개 건수는 각각 CPU 먼저 10쌍과 GPU 먼저 10쌍이다. {detail} 각 라운드에서 건수 순서를 섞고 키의 순서와 입력을 바꿨다. 같은 쌍의 키·리프 번호·투표 내용은 동일하다. 날짜와 장치, 실행 순서가 다른 이전 실험의 수치는 사용하지 않았다.

## 256건에서 첫 결과와 마지막 결과

{table(['버전','CPU 첫 응답','GPU 첫 응답','CPU 전체','GPU 전체','CPU p95','GPU p95','단축률'],[durations(v,256) for v in versions])}

단위는 ms다. 첫 응답은 처음 결과 묶음을 받은 시각이고, 전체는 마지막 서명까지 받아 스트림이 종료된 시각이다. p95는 각 장치에서 전체 시간 20개를 정렬한 19번째 값이다. 수동 슬롯 시계를 사용했고 네트워크 지연을 측정하지 않았으므로 합의 마감 성공률을 나타내지 않는다.

## 어디서 시간이 걸렸나

Lighthouse는 이 장치에서 {workers}개까지 작업을 동시에 실행한다. 한 작업이 끝나면 다음 요청이 들어간다. 256건은 한 번에 넘긴 요청 수이고, 동시에 실행되는 키 수는 그보다 적다. 아래 숫자는 **요청 한 건의 평균 경과 시간(ms)** 이다. 앞 표의 전체 시간 중앙값과 집계 단위가 다르다.

{table(['버전','장치','진입 전','DB 합계','서명','자체 검증','작업 전체','서명 비중','평균 동시 작업'],[worker(v,b) for v in versions for b in ('cpu','gpu')])}

- 진입 전에는 대기 중인 요청의 순번과 서명 루트 준비 등이 포함된다. DB 합계는 중복 서명 방지 기록, 리프 예약, 트랜잭션 진입 대기와 커밋을 포함한다.
- 서명 비중은 배치별로 작업 스레드가 서명 함수 안에서 보낸 시간의 합을 스레드의 전체 작업 시간 합으로 나눠 평균 낸 값이다. 서로 다른 요청의 시간이 겹치므로 각 단계 평균에 256을 곱해서 전체 처리 시간을 계산할 수 없다.
- DB 연결이 하나로 제한되어도 이번 조건에서 DB에 쓴 시간은 서명 함수 안에서 보낸 시간보다 훨씬 짧았다. 작업 중에는 두 장치 모두 서명 함수가 가장 큰 비중을 차지했다.

### CPU 서명 함수 안에서의 시간

{table(['버전','전체(ms)','후보 탐색(ms)','나머지(ms)','나머지 비율'],[why(v) for v in versions])}

나머지에는 WOTS 리프 재생성, 인증 경로 구성, WOTS 체인 서명 등이 들어간다. 이 실험에서 리프 생성만 독립적으로 잰 값은 없다.

### GPU 서명 함수 안에서의 시간

{table(['버전','건수','서명 전체','탐색·리프 호스트 구간','Metal 명령 구간 합','두 구간의 차이','평균 제출 횟수'],[gpu(v,n) for v in versions for n in (1,8,256)])}

- 기존 B3 경로는 한 키에 대해 1,024개 WOTS 리프 생성과 첫 후보 탐색을 한 명령에 담는다. 16,384개 단위로 탐색하고, 필요하면 후속 명령을 제출한다. 첫 명령이 담당하는 최대 후보 수는 0.22와 0.25에서 65,536개, 0.23에서 131,072개다.
- 탐색·리프 호스트 구간에는 기기 실행과 호스트 작업이 함께 들어 있다. 요청마다 명령을 제출하고 `waitUntilCompleted()`로 완료를 기다린다. 두 구간의 차이에는 명령 구성·제출, 실행 차례 대기, 동기화, 결과 확인이 섞여 있다. 현재 계측으로는 순수한 큐 대기 시간만 분리할 수 없다.
- 동시에 여러 키를 처리할 때 이 차이가 크게 늘었다. 같은 장치에 여러 요청을 제출하고 기다리는 과정을 먼저 살펴볼 근거다. GPU 명령 구간끼리도 시간이 겹친다. 각 요청의 구간 합을 배치 경과 시간이나 GPU 점유율로 해석하면 안 된다.

### 256건 중 한 요청이 여러 번 명령을 제출할 때

{table(['버전','제출 수','서명 수','평균 탐색 해시 수','서명(ms)','Metal(ms)','호스트와 Metal 차이(ms)'],[bins(v,g) for v in versions for g in ('1','2','3','4+')])}

0.25에서 GPU 명령을 한 번만 제출한 요청으로 좁혀도 단건의 평균 서명 시간은 {H['0.25',1,'1']['sign_ms']:.2f}ms({H['0.25',1,'1']['signatures']:.0f}건), 256건 중 해당 요청의 평균은 {H['0.25',256,'1']['sign_ms']:.2f}ms({H['0.25',256,'1']['signatures']:,.0f}건)였다. 호스트와 Metal 구간의 차이는 각각 {H['0.25',1,'1']['host_minus_device_ms']:.2f}ms와 {H['0.25',256,'1']['host_minus_device_ms']:.2f}ms였다. 같은 제출 횟수 안에서도 입력마다 탐색 해시 수가 다르다.

제출이 여러 번 필요한 입력은 실제 후보 탐색량도 더 많다. 이 표는 제출 횟수와 서명 시간이 함께 늘어나는 경향을 보여준다. 추가 제출 자체의 인과적 비용은 해시 수를 통제한 별도 실험이 필요하다.

## 반복 측정과 검증

{table(['버전','전체 쌍','GPU가 빠른 쌍','GPU 중앙값이 짧은 건수 종류','256건 CPU 선행','256건 GPU 선행','256건 CPU 서명/초','256건 GPU 서명/초'],[quality(v) for v in versions])}

각 버전에서 {len(all_n)}개 크기를 측정했다. CPU 선행·GPU 선행 가속비는 256건에서 실행 순서에 따라 10쌍씩 나누어 계산했다. 처리량은 256을 해당 장치의 전체 시간 중앙값(초)으로 나눴다. 전 버전에서 {pairs:,}쌍 중 {wins:,}쌍은 GPU가 빨랐다.

준비 실행을 뺀 서명은 장치별 {count:,}건이다. 각 키에 대해 양쪽의 서명 바이트와 탐색 후보 번호가 동일했다. 반환 수, 리프 순서, 공개키, 투표 일치와 자체 검증 성공을 확인했다. GPU 명령·리프 생성 계측으로 모든 GPU 요청이 B3 경로를 사용했는지 확인했다.{validation}

## 재현 범위

- Apple M2 Mac mini, CPU 8코어, 메모리 8 GB, macOS 26.6.2, Rust 1.100.1. 각 버전은 같은 바이너리 안에서 기존 `_opt`의 CPU 경로와 Metal B3 경로를 전환했다. CPU는 원래 후보 탐색과 리프 생성을 수행한다.
- [Lighthouse fbd087d](https://github.com/sigp/lighthouse/blob/fbd087d2ebafcb5944a1e1a80e868efd13f21720/validator_client/lighthouse_validator_store/src/izar.rs) 기반의 로컬 Izar 검증자 저장소에서 `sign_izar_attestations`를 한 번씩 호출했다. 각 구현이 독립된 SQLite DB에 서명 기록을 남기며, 입력 준비와 키 확장, 바이트 비교와 추가 검산은 타이머 밖이다. 기존에 확장한 키와 Metal 파이프라인을 사용했고 추가 리프 캐시는 적용하지 않았다.
- 기존 16,000명 합성 환경에서 첫 슬롯의 256개 담당 키를 골라 여러 모의 에포크에 재사용했다. 실제 슬롯에서 각 노드가 담당하는 서명 건수의 분포나 네트워크 전파는 측정하지 않았다. 256건은 한 클라이언트에 요청을 몰아준 부하 조건이다.
- [기존 실험의 규격](https://github.com/Lee-Seungwon1215/leanXMSS/tree/1eff4a4fa5f43453b08502205c945deac2e695a2/orb-devnet-1)에 따라 0.25를 기준으로 하고 0.22와 0.23에는 버전별 Lighthouse 어댑터를 썼다. 세 버전에서 검증자 인덱스와 건수 순서는 같고, 키·서명 길이와 서명 루트가 달라 버전 차이를 한 가지 요소로 설명할 수 없다.
"""
if full:
    text+='\n## 1~256건 전체 측정표\n\n시간은 ms다. 각 버전의 CPU 중앙값 / GPU 중앙값 / 가속비를 표시했다.\n\n'
    text+=table(['건수','반복 쌍']+titles[1:],[[n,int(S['0.25',n]['pairs'])]+[compact(n,v) for v in versions] for n in all_n])+'\n'
    fields=['pairs','speedup','latency_reduction_pct','cpu_ms','gpu_ms','cpu_p95_ms','gpu_p95_ms','cpu_first_ms','gpu_first_ms','gpu_wins','gpu_signatures_per_second']
    fields_t=['enter_ms','prepare_ms','db_enter_ms','db_tx_ms','sign_ms','self_verify_ms','worker_parallelism','trial_host_ms','device_ms','host_minus_device_ms','mean_submissions','one_submit_pct']
    def pick(d,lst):return {k:d[k] for k in lst}
    data=[[[pick(S[v,n],fields),pick(T[v,n,'cpu'],fields_t),pick(T[v,n,'gpu'],fields_t)] for n in all_n] for v in versions]
    html=(base/'template.html').read_text().replace('__DATA__',json.dumps(data,separators=(',',':'),allow_nan=False))
    html=html.replace('__CHECKS__',f'CPU·GPU {pairs:,}쌍 중 GPU가 빨랐던 쌍 {wins:,}개 · 측정한 서명은 장치별 {count:,}건'+(' · 공식 CPU 라이브러리로 독립 검산 완료' if validation else ''))
    (target/'REPORT.ko.html').write_text(html.replace('8개 작업',str(workers)+'개 작업').replace('8개 동시',str(workers)+'개 동시'))
(target/'REPORT.ko.md').write_text(text)
print(target,'rows',len(S),'pairs',pairs,'GPU wins',wins)

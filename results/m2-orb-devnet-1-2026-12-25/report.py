import csv, json, statistics as st
from pathlib import Path
base=Path(__file__).resolve().parent
def read(name):return list(csv.DictReader((base/name).open()))
key=lambda r:(r['version'],r['experiment'],r['metric'])
allrows={key(r):r for r in read('tables/metrics.csv')}
versions=['0.22','0.23','0.25']
def r(v,e,m):
    return {k:float(val) for k,val in allrows[v,e,m].items() if k not in ('metric','version','experiment')}
def table(exp,metric,unit='ms'):
    mul=1000 if unit=='µs' else 1
    output=[f'| 버전 | CPU p50 ({unit}) | GPU p50 ({unit}) | CPU ÷ GPU | CPU p95 ({unit}) | GPU p95 ({unit}) |',
            '|---|---:|---:|---:|---:|---:|']
    for v in versions:
        x=r(v,exp,metric)
        output.append(f"| {v} | {x['cpu_p50_ms']*mul:.3f} | {x['gpu_p50_ms']*mul:.3f} | **{x['ratio_p50']:.2f}×** | {x['cpu_p95_ms']*mul:.3f} | {x['gpu_p95_ms']*mul:.3f} |")
    return '\n'.join(output)
def first():
    rows=read('tables/first.csv')
    text=['| 버전 | CPU 첫 요청 (ms) | GPU 첫 요청 (ms) | GPU 후속 요청 (ms) |','|---|---:|---:|---:|']
    for v in versions:
        def median(b,key):return st.median(float(x[key]) for x in rows if x['version']==v and x['experiment']=='slot' and x['backend']==b)
        text.append(f"| {v} | {median('cpu','first_vc_ms'):.2f} | {median('gpu','first_vc_ms'):.2f} | {median('gpu','rest_vc_p50_ms'):.2f} |")
    return '\n'.join(text)
def totals():
    output=['| 버전 | VC 서명 | 단건 검증 | 256건 검증, CPU 1스레드 기준 | 256건 검증, CPU 8스레드 기준 |','|---|---:|---:|---:|---:|']
    for v in versions:
        vs=[r(v,e,m)['ratio_p50'] for e,m in [('slot','vc_ns'),('slot_verify_serial','1'),('slot_verify_serial','256'),('slot_verify_rayon8','256')]]
        output.append('| '+v+' | '+' | '.join(f'{x:.2f}×' for x in vs)+' |')
    return '\n'.join(output)
def hybrid():
    lines=['| 버전 | CPU 서명·CPU 검증 | GPU 서명·CPU 검증 | GPU 서명·GPU 검증 | CPU 전용 대비 혼합 가속비 |',
           '|---|---:|---:|---:|---:|']
    entries=read("data/hybrid/votes.csv")
    assert len(entries)==72
    for v in versions:
        group=[x for x in entries if x['version']==v[-2:]]
        assert len(group)==24 and len({x['vote_root'] for x in group})==4
        times=[]
        for mode in ['CC','GC','GG']:
            selected=[x for x in group if x['mode']==mode]
            assert len(selected)==8 and all(x['included']=='4' for x in selected)
            times.append(st.median(int(x['sign_to_ack_ns']) for x in selected)/1e6)
        c,h,g=times
        lines.append(f"| {v} | {c:.3f} | {h:.3f} | {g:.3f} | **{c/h:.2f}×** |")
    return '\n'.join(lines)
s=r('0.25','slot','vc_ns')
p=r('0.25','slot_verify_rayon8','256')
faster='GPU' if p['ratio_p50']>1 else 'CPU'
reduction=100*(1-min(p['ratio_p50'],1/p['ratio_p50']))
doc=f"""# Apple M2에서 Lighthouse의 Izar 투표 서명과 검증 비교

**0.25의 첫 슬롯에 배정된 256명에 대해 서명을 한 건씩 요청했을 때, 검증자 클라이언트의 서명 시간 중앙값은 CPU {s['cpu_p50_ms']:.3f} ms, Metal B3 {s['gpu_p50_ms']:.3f} ms였다.** GPU 사용으로 {s['cut_pct']:.1f}% 줄었다. 256개 서명을 한꺼번에 검증할 때는 8스레드 CPU가 {p['cpu_p50_ms']:.3f} ms, Metal Fused가 {p['gpu_p50_ms']:.3f} ms로 {faster}의 중앙값이 {reduction:.1f}% 짧았다.

{totals()}

모든 배수는 같은 실험에서 측정한 CPU 시간 중앙값을 GPU 시간 중앙값으로 나눈 값이다. 1보다 크면 GPU가 빠르고 1보다 작으면 CPU가 빠르다. 배치 시간은 256건 전체 시간이다. p95는 오름차순으로 정렬한 표본에서 95% 위치의 값이다.

## 1. 어디까지 이더리움 환경을 재현했나

[orb-devnet-1 설계 문서](https://notes.ethereum.org/@ethpandaops/orb-devnet-1)는 조회 시점에 출시일을 미정으로 두고 [consensus-specs v1.7.3](https://github.com/ethereum/consensus-specs/releases/tag/v1.7.3)과 [leanVM bindings-v0.25.0](https://github.com/leanEthereum/leanVM/releases/tag/bindings-v0.25.0)을 지정한다. [Lighthouse fbd087d](https://github.com/sigp/lighthouse/tree/fbd087d2ebafcb5944a1e1a80e868efd13f21720)의 Izar 테스트에 계측과 Metal 실행을 추가했다.

| 항목 | 0.22 | 0.23 | 0.25 |
|---|---:|---:|---:|
| 공개키와 메시지 각각 | 32 B | 36 B | 40 B |
| 서명 | 1,556 B | 1,894 B | 2,264 B |
| 압축 전 단일 투표 SSZ | 1,700 B | 2,038 B | 2,408 B |
| 해석 | 별도 실험 규격 | 별도 실험 규격 | 개발망 지정 XMSS 규격 |

이 실험에서 실행한 것은 Lighthouse 테스트 바이너리다. 일반 운영용 비콘 노드 및 검증자 클라이언트 데몬을 배포하지 않았다. 0.22와 0.23은 키 저장소와 DB 열 길이, 서명 및 공개키 직렬화, 48바이트 식별자 접두 길이 등을 각 규격에 맞췄다. 모든 버전에서 VRF 의존성은 0.25이다. 버전끼리 메시지를 섞어 전송하지 않는다.

- **슬롯 부하 시험**은 Lighthouse의 MainnetEthSpec과 Izar 초기 상태에서 검증자 16,000명을 구성했다. 3,000명은 8,192 ETH, 3,000명은 2,048 ETH, 10,000명은 32~100 ETH 범위를 반복 배정했다. 코어 7,168명, 오빗 1,024명으로 첫 슬롯의 위원회 2개에 각 128명이 배정됐다. 세 버전에서 동일한 224명과 32명이 각각 코어와 오빗에서 선발됐다. 투표할 256명만 실제 시험 키를 만들고 나머지는 식별용 공개키를 넣었다. VRF 루트는 시험값이다. 각 버전의 초기 상태 루트가 달라서 실제 서명 메시지도 버전마다 다르다.
- **네트워크 시험**은 MinimalEthSpec 기반 로컬 비콘 체인 2개, 검증자 저장소 프로세스 1개, 모의 실행 계층을 썼다. 이 시험에서만 실제 루프백 GossipSub 전송과 블록 포함을 확인했다.
- 공용 개발망 접속, 30대 다중 클라이언트망, 실제 실행 계층, 대역폭 제한, 일주일 운영, 최종성 및 슬롯 마감 준수는 측정 범위 밖이다. 서명과 검증의 처리 시간만으로 합의가 빨라졌다고 결론 내릴 수 없다.

## 2. 검증자 클라이언트 서명

### 첫 슬롯의 서로 다른 키 256개

{table('slot','vc_ns')}

미리 준비한 투표 요청 한 건부터 Lighthouse의 sign_izar_attestations가 결과를 반환할 때까지다. 작업 승인, SQLite의 이중 서명 방지와 리프 기록, XMSS 서명, 서명기 자체 CPU 검증을 포함한다. 키 생성과 네트워크는 제외한다. 검증자 256개를 한 건씩 순차 처리했고 CPU → GPU → GPU → CPU 순서로 독립 프로세스를 실행했다. 경로당 512회 관측했으며 서로 다른 입력은 256개다. 각 실행의 첫 요청도 포함한다. 이 수치로 256명이 동시에 요청할 때의 대기 시간을 추정할 수 없다.

### 같은 시험에서 XMSS 서명 함수만 측정한 값

{table('slot','sign_ns')}

### 첫 호출 비용

{first()}

각 경로의 두 프로세스에서 첫 호출의 중앙값과 이후 255개 호출의 프로세스별 중앙값을 다시 중앙값으로 요약했다. 첫 호출은 Metal 파이프라인 준비 비용의 영향을 받을 수 있다. 프로세스 시작과 키 준비는 타이머 밖에 있다. 첫 호출 표본이 적어 원인과 분포는 확정할 수 없다.

### 보조 시험에서 같은 키로 여러 에포크에 걸쳐 요청한 경우

{table('vc','vc_ns')}

별도 키 4개를 하나씩 사용했다. 각 프로세스에서 8건을 준비 호출하고 96건을 계측했다. 각 키에서 리프와 대상 에포크를 증가시켜 CPU·GPU 각각 384건을 수집했다. 키별로 먼저 실행하는 경로를 교대했다. 실제 에포크 대기시간을 재현하지 않았다. 이 실험과 첫 슬롯 실험은 키 분포, 메시지, 초기화 비용이 달라서 수치를 서로 조합하지 않는다.

## 3. 같은 슬롯의 투표로 검증 재실행

### 단건 검증

{table('slot_verify_serial','1','µs')}

### 256건 검증과 CPU 직렬 처리

{table('slot_verify_serial','256')}

### 256건 검증과 CPU 8스레드 처리

{table('slot_verify_rayon8','256')}

256개 공개키와 서명, 하나의 서명 루트를 사용했다. CPU는 Lighthouse xmss::verify를 직렬 또는 Rayon 고정 8스레드 풀에서 실행했다. GPU는 체인 길이 정렬과 Fused 검증을 사용했다. 입력 변환과 패킹, GPU 명령 제출, 동기화와 결과 반환을 포함한 호스트 경과 시간이다. GPU 커널 시간만 뽑아 CPU 경과 시간과 비교하지 않았다. 두 표에서 GPU도 각각 새로 측정했다. 8스레드는 성능 코어 4개와 효율 코어 4개가 있는 M2에서 운영체제의 스케줄링에 맡겼다. 이 CPU 배치는 실험용 비교 구현이다.

입력 순서를 회전하면서 CPU와 GPU 순서를 번갈아 바꿨다. 8쌍을 준비 호출하고 80쌍을 기록했다. 256건은 동일 슬롯의 서명을 반복한 결과이며 서로 다른 80개 슬롯으로 해석할 수 없다. 네트워크 대기, 256개를 모으는 시간, 포크 선택 및 블록 처리는 제외했다. [쌍별 통계](tables/paired.csv)의 95% 구간은 이 입력과 장치에서 80개 실행 쌍을 복원추출한 기술 통계다. 다른 슬롯, 키 집단 또는 장치로 일반화할 수 없다.

## 4. 로컬 투표 전송과 블록 포함

시험용 검증자 32명 중 슬롯 1의 4명이 투표했다. 검증자 저장소와 송신 노드 사이는 로컬 파이프를 썼다. 노드 사이는 libp2p Noise, Yamux, GossipSub와 Lighthouse SSZ Snappy를 썼다. 수신 노드는 단건 유효성 검증, 포크 선택 반영과 풀 등록을 끝낸 뒤 별도 시험용 TCP 응답을 보냈다. 같은 투표의 중복 처리를 거부했고 슬롯 2의 블록에 각 서명이 정확히 한 번씩 포함됐다. CPU와 GPU에서 투표 루트와 두 블록의 루트가 같았다.

### 수신 노드에서 단건 투표를 검증한 시간

{table('local_net','verify_ns','µs')}

### 서명 요청부터 수신 확인까지의 로컬 경과 시간

{table('local_net','sign_to_ack_ns')}

CPU는 서명과 수신 검증 모두 CPU, GPU는 서명 B3와 수신 검증 Fused를 썼다. 송신 측 재검증과 블록 수입은 CPU를 유지했다. 응답 시간에는 프로세스 통신과 송신 측 재검증이 포함되고 블록 생성과 포함은 제외된다. 버전별 4개 투표를 각 경로에서 두 번 반복했다. 네트워크 표의 경로당 8개 관측치는 기능 확인용이며 p95는 최댓값이다. 시험용 응답은 이더리움 합의 메시지가 아니다.

**최초 요청의 변동에 주의해야 한다.** 두 구성만 비교한 위 시험에서 GPU 경로의 가장 긴 수신 확인 시간은 0.22에서 {r('0.22','local_net','sign_to_ack_ns')['gpu_max_ms']:.2f} ms, 0.23에서 {r('0.23','local_net','sign_to_ack_ns')['gpu_max_ms']:.2f} ms였다. 두 기록 모두 새 프로세스의 첫 투표에서 발생했다. 검증자 저장소 호출이 각각 140.19 ms, 227.71 ms를 차지했다. Metal 초기화, OS 스케줄링 등 개별 원인의 기여도는 이번 측정으로 구별할 수 없다. 중앙값 개선만으로 최초 요청의 지연이나 슬롯 마감 준수를 보장할 수 없다.

### 추가 시험에서 서명과 수신 검증의 장치를 따로 선택한 결과

아래는 세 구성을 같은 실험에서 직접 비교한 서명 요청부터 수신 확인까지의 중앙값이다. 단위는 ms다. CPU 전용 → GPU 서명과 CPU 검증 → GPU 서명과 GPU 검증 순서로 한 번씩 수행하고 역순으로 반복했다. 각 프로세스는 새로 시작했으며 첫 요청도 포함한다.

{hybrid()}

구성당 서로 다른 4개의 투표를 2회 반복했다. 같은 투표가 중복 수락되지 않았으며 세 구성 모두 동일한 블록 루트를 산출했다. 이 표 안의 동일 실험끼리 비교해야 한다. 표본이 작고 초기화 비용 및 로컬 스케줄링 영향이 있으므로 두 GPU 사용 방식 간의 작은 차이를 일반화하기 어렵다.

## 5. 무결성과 재현성

- Apple M2, 메모리 8 GiB, macOS 26.6.2, Rust 1.100.1. release 빌드에 opt-level 2, target-cpu=native, LTO 끔, codegen-units 16을 공통 적용했다. [열 상태 기록](log/thermal.csv)은 각 단계 시작 시점의 표본이다. 관측한 시점에서 열 상태는 정상이고 저전력 모드는 꺼져 있었다.
- 동일한 버전의 단일 실행 파일에서 CPU 경로와 Metal 경로를 바꿨다. B3는 16,384개 단위의 탐색과 리프 생성을 묶는 기존 구현이다. 버전별 최대 후보 수는 65,536개, 131,072개, 65,536개다. 새 캐시 최적화를 추가하지 않았다. 기존 키 초기화와 Metal 런타임 재사용은 유지했다.
- 시험 전용 시드와 1,024리프 범위의 제한 키를 사용했다. 경로별로 별도 임시 SQLite DB를 열고 Lighthouse의 보호 절차를 유지했다. 실제 운영 키에 이 재현 절차를 적용하면 안 된다.
- 버전별 XMSS 테스트 14개와 검증자 테스트 12개를 통과했다. 0.25에서는 추가로 Python 바인딩 벡터를 통과했다. 원본 CPU 소스의 알려진 정답과 대조하고, 416개 입력과 첫 슬롯 256개를 독립적으로 다시 서명해 바이트 단위로 확인했다. CPU와 GPU 모두 변조된 서명을 거부했다. 검증 원본은 [무결성 표](tables/checks.csv)에 요약했다.
- Rust의 직렬화 형식 추론 충돌을 해결하기 위해 로컬 objc2 0.6.5 사본에서 참조형 Retained의 범용 IntoIterator 구현 하나를 제외했다. 원래 leanVM 폴더와 원본 Lighthouse 소스에는 변경을 가하지 않았다. [코드와 패치 해시](log/sources.json)를 기록했다.
- Claude Code의 Opus 5.5, xhigh가 설계와 해석 범위를 검토했다. 실험 실행과 결과 검증은 이 Mac에서 수행했다. [재현 안내](RUN.ko.md)와 [전체 수치](tables/metrics.csv)에 세부 설정과 표본 수를 남겼다.
"""
(base/'REPORT.ko.md').write_text(doc)

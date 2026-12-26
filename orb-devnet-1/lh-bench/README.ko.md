# Lighthouse Izar 검증자 클라이언트 서명 시험

Lighthouse 커밋 [fbd087d](https://github.com/sigp/lighthouse/blob/fbd087d2ebafcb5944a1e1a80e868efd13f21720/validator_client/lighthouse_validator_store/src/izar_tests.rs#L384-L440)의 검증자 저장소 테스트를 사용한다. 공개 시험 시드와 별도의 임시 SQLite DB만 사용한다. 이 시험에는 실제 키나 운영 중인 노드가 필요하지 않다.

## 범위

한 프로세스가 한 키를 사용한다. 키는 1,024리프의 범위 제한 시험 키다. 키 생성과 서명기 초기화는 타이머 밖에 있다. 리프 0은 예약한다. 수동 슬롯 시계를 한 에포크씩 넘겨 매 호출에 새로운 대상 에포크, 서명 루트, 리프를 쓴다. 표본 간에 리프를 재사용하는 최적화나 하위 트리 캐시는 추가하지 않는다. CPU와 GPU는 각각 같은 공개 시험 입력을 재현한다.

테스트는 실제 `sign_izar_attestations` 경로에서 작업 승인, SQLite의 이중 서명 방지와 리프 기록, XMSS 서명 및 서명기 자체 검증을 거친다. 반환 후 리프 번호 및 투표 데이터가 요청과 일치하는지 검사하고 CPU로 한 번 더 검증한다. 이 경로의 시작점은 이미 준비된 `AttestationToSign`이다. 네트워크 게시, 블록 포함, 비콘 노드의 합의 유효성 검사 및 실제 슬롯 간 유휴 시간은 여기서 측정하지 않는다. 메인넷 키를 적용하거나 DB 보호를 제거하지 않는다.

## 실행 절차

별도의 시험용 Lighthouse 복사본에서 해당 연산 버전의 `lh-adapt` 패치를 먼저 적용한다. 작업 트리 밖에서 이 폴더와 Lighthouse의 절대경로를 변수에 지정하고 해당 실험에서 쓰는 Rust 환경을 불러온다.

~~~sh
python3 "$BENCH/inject.py" "$LIGHTHOUSE"
cd "$LIGHTHOUSE"
cargo test --release -p lighthouse_validator_store --lib --no-run
~~~

빌드가 출력한 `lighthouse_validator_store` 테스트 실행 파일을 `TEST_BINARY`로 지정한다. GPU를 포함한 macOS M2용 이중 경로 빌드에서 다음처럼 실행할 수 있다. 파일이 없는 새 출력 경로를 사용한다. 서로 다른 버전은 다른 디렉터리에 보관한다.

~~~sh
python3 "$BENCH/run.py" "$TEST_BINARY" "$RESULTS" --pairs 4 --count 96 --warm 8 --key 61
~~~

- 각 쌍은 별도 시험 키 ID를 쓴다. 각 쌍에서 두 프로세스를 차례대로 실행하며 먼저 실행하는 경로는 다음 쌍마다 바뀐다. 호출 하나씩 CPU와 GPU를 교대하는 실험과 구분한다.
- CPU 전용 실행 파일과 GPU 실행 파일이 따로 있다면 첫 번째 인수에 CPU 실행 파일을 넣고 `--gpu-binary`로 GPU 실행 파일을 지정한다.
- `--gap-ms`로 요청 전 지연을 넣을 수 있다. 지연은 타이머에 넣지 않는다. 기본값은 0이다. `--warm`에는 최초 GPU 컴파일을 포함한 준비 호출 수를 지정한다. 이 호출들도 원본 CSV에는 남는다.
- 같은 명령에 `--inspect`를 더하면 새 측정 없이 기존 CSV의 대응 관계를 점검하고 집계표를 재생성한다.
- 이 시험은 프로세스마다 요청이 한 건씩 실행될 때만 계측값이 유효하다. DB와 자체 검증의 단일 결과 저장소가 있으므로 다른 테스트나 동시 요청과 같이 실행하지 않는다.

## 측정 열

| 열 | 구간과 단위 |
|---|---|
| vc_ns | 검증자 저장소의 투표 서명 요청 시작부터 서명된 투표 반환까지, ns |
| db_ns | 이중 서명 검사와 리프 예약을 포함한 SQLite 트랜잭션 진입부터 커밋까지, ns |
| sign_ns | Lighthouse XMSS 어댑터의 서명 측정 구간, ns |
| self_verify_ns | 서명기의 내장 검증, ns |
| recheck_ns | 반환 후 별도로 실행한 CPU 검증, ns. vc_ns에서 제외 |
| gpu_ns | Metal 명령 버퍼에 기록된 기기 시간, ns. 공동 제출한 리프 작업을 포함 |
| hashes | 후보 탐색 해시 수. CPU 경로에서는 계측하지 않아 0으로 기록 |
| submissions | Metal 후보 탐색 명령 버퍼 제출 횟수 |
| bundled, generated_leaves | 첫 GPU 탐색과 공동 제출했는지와 Metal이 생성한 공개 리프 수. CPU 행의 0은 CPU가 리프를 생성하지 않았다는 뜻이 아니다. |

두 경로의 공개키, 대상 에포크, 슬롯, 서명 루트, 리프 번호, 서명 바이트를 전수 대조한다. GPU 경로에서 실제 Metal 시간, 1,024리프 공동 제출, 탐색 해시 수의 구간 정렬을 확인한다. `summary.csv`에서 각 쌍과 전체 측정 집합을 구분한다. p50은 중앙값, p95는 길이 n의 정렬 배열에서 1부터 세어 ceil(0.95×n)번째 값이다. 배속은 CPU 시간 ÷ GPU 실행 경로 시간이다. 자체 검증과 별도 확인 검증에는 CPU를 쓰므로 둘의 배속은 GPU 검증 속도를 나타내지 않는다.

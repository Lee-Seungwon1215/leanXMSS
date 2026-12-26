# Lighthouse 다건 서명 자료를 다시 확인하는 방법

[측정 결과](README.md) · [벤치마크 소스와 새 실험 실행 방법](../../orb-devnet-1/multivc/README.md)

저장소 루트에서 Python 3.9 이상을 사용한다. 아래 스크립트는 이번에 측정한 값을 이용하므로 Metal이나 새 Lighthouse 빌드 없이 실행할 수 있다. 임시 공간은 약 550 MB가 필요하다.

```bash
python3 -B results/m2-lighthouse-b3-multisign-2026-12-26/recheck.py
```

`raw/main`과 `raw/full`의 각 버전별 `signed.bin.NNN.xz`를 번호 순으로 풀어 연결하고, 복원한 서명과 모든 측정 파일을 [원본 SHA-256 목록](raw/SHA256SUMS)과 대조한다. 그다음 [집계 코드](../../orb-devnet-1/multivc/analyze.py)를 실행해 모든 표와 두 보고서를 바이트 단위로 비교한다. 기본 실행은 이미 저장된 공식 CPU 검산 결과를 읽는다.

## 공식 CPU 코드로 독립 검산하기

다음 명령은 공식 버전별 Rust CPU 라이브러리를 직접 빌드해 모든 서명을 추가 검증한다. 원 측정의 Rust 버전은 1.100.1이다. `--out`을 사용하면 지정한 새 폴더에 복원한 원본과 재집계 결과를 보존한다. 이 옵션을 생략하면 임시 폴더에서 검산하고 종료한다.

```bash
python3 -B results/m2-lighthouse-b3-multisign-2026-12-26/recheck.py --verify --out ../lighthouse-b3-replay
```

두 구현의 서명 바이트가 일치하는지 테스트 안에서 확인한 뒤 한 벌만 저장했다. 풀린 `signed.bin`의 순서는 측정 단계와 요청 위치 순서다. 각 조각은 최대 16,384개 서명을 담는다. 버전별 서명 크기는 1,556 / 1,894 / 2,264바이트다. `traces.csv`의 CPU 행에 기록된 순서와 리프, `batches.csv`의 서명 루트, [공개키 목록](../../orb-devnet-1/multivc/meta/)으로 검증한다.

## 자료 해석

- `raw/main`은 대표 18개 건수에 각 20쌍, `raw/full`은 그 외 238개 건수에 각 2쌍이다. 각 프로세스의 첫 16건 두 쌍은 준비 실행이다. `phase=0`은 모든 성능 통계에서 빠진다. 측정 순서는 main에서 0.22, 0.23, 0.25이고 full에서는 역순이다.
- `plan.csv`의 first가 0이면 CPU 먼저, 1이면 GPU 먼저다. offset과 홀수 stride로 256개 키 중 중복 없이 N개를 고른다. 입력 배정 순서는 세 버전이 같고 버전별 키와 genesis root는 다르다. main은 리프 32, full은 리프 320부터 시작한다.
- `batches.csv`에서 first_ns는 첫 결과 묶음 수신, wall_ns는 마지막 결과와 스트림 종료까지의 시간이다. `traces.csv`에서 poll, worker, db_begin, db_enter, db_commit, sign_begin, end는 요청 묶음 시작 기준 ns다. first_gpu_start와 first_gpu_end는 Metal 기기의 별도 시각 기준이다. 두 시계의 절대값을 직접 빼지 않는다.
- `summary.csv`는 구간별 중앙값과 비율, 처리량, 순서별 가속비와 승수, `paired.csv`는 쌍별 경과 시간과 가속비, `stages.csv`는 요청당 단계별 산술평균과 동시성, `submissions.csv`는 GPU 제출 횟수별 분해를 담는다. `audit.json`의 thermal은 시간, 열 상태, 저전력 모드 순서이며 실행 전후의 값이다. 이번 실험은 에포크마다 실제 위원회를 새로 추출하지 않고 동일한 256개 시험 키 집합에서 선택했다.
- `enter_ms`는 배치 호출에서 개별 sign_izar 진입까지(서명 루트 계산, 스트림 순번 대기 포함), `prepare_ms`는 그 후 작업 스레드 진입까지다. `db_enter_ms`는 연결 확보와 트랜잭션 시작, `db_tx_ms`는 본문과 커밋 반환까지다. `worker_ms`는 스레드 작업 진입부터 자체 검증을 포함한 반환 직전까지다.
- `sign_ms` 안에 `trial_host_ms`가 들어간다. CPU는 후보 탐색, GPU는 WOTS 리프와 탐색을 묶은 첫 명령과 필요할 때의 추가 탐색을 포함한다. `device_ms`는 각 서명의 Metal 명령별 GPU 시작과 종료 시각 차이 합이다. `host_minus_device_ms`는 GPU 경로에서 그 합을 trial_host_ms에서 뺀 값이다. 서로 다른 작업의 구간이 겹치므로 단순 합으로 배치 경과 시간이나 하드웨어 점유율을 얻을 수 없다.
- `worker_parallelism`은 각 배치에서 작업 시간 합을 전체 시간으로 나눈 뒤 평균 낸 값이다. `first_command_union_pct`는 첫 Metal 명령들의 시간을 겹친 만큼 한 번만 세어 전체 시간으로 나눈 비율이다. 추가 제출은 포함하지 않는다. `sign_share_worker_pct`는 각 배치에서 모든 작업 스레드가 서명 함수 안에서 보낸 시간의 합을 모든 스레드의 작업 시간 합으로 나눈 비율의 평균이다.

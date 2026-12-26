# 2026년 12월 25일 실험 원자료

새 장치에서 측정할 때는 [Lighthouse 구현 안내](../../orb-devnet-1/README.md)를 따른다. 이 폴더는 당시 실행 기록을 보관한다.

## 저장한 자료에서 표와 보고서 재생성

Python 3.9 이상을 사용한다. 아래 명령은 이 폴더의 집계표와 보고서를 다시 쓴다. GPU나 인터넷 연결은 필요하지 않다.

~~~bash
cd results/m2-orb-devnet-1-2026-12-25
python3 -B analyse.py
python3 -B report.py
python3 -B view_report.py
~~~

`analyse.py`는 서명과 검증의 원자료를 대조하고 집계한다. 나머지 두 스크립트는 이 측정일의 해설을 포함하는 보관용 보고서를 만든다. 새 실험의 측정값에는 당시의 관찰을 그대로 적용하지 않는다.

| 경로 | 내용 |
|---|---|
| `REPORT.ko.md` | 비교표, 측정 조건, 한계 |
| `tables/metrics.csv` | 경로별 표본 수, p50, p95, p99, 최대, 가속비, 시간 단축률 |
| `tables/first.csv` | 각 프로세스 첫 서명과 이후 요청의 중앙값 |
| `tables/paired.csv` | 재검증 80쌍의 배수와 GPU가 빠른 횟수 |
| `data/slot25/genesis.log` | 16,000명에서 첫 슬롯의 위원회와 공개키를 추출한 로그 |
| `data/slot25/00-cpu.csv` 등 | 256명의 투표를 독립적인 CPU·GPU 프로세스에서 생성한 실측치 |
| `data/slot25/replay/raw.csv` | 같은 슬롯의 투표에 대한 직렬 CPU와 GPU 검증 측정 |
| `data/slot25/parallel/raw.csv` | 같은 슬롯의 투표에 대한 8스레드 CPU와 GPU 검증 측정. 단건은 항상 직렬이며 대표 표는 위 행의 단건을 쓴다 |
| `data/pair/25/` | 소규모 루프백의 투표, 중복 거부, 블록 포함 로그 |
| `data/hybrid/25/` | CPU 전용, GPU 서명과 CPU 검증, GPU 서명과 GPU 검증을 정순과 역순으로 직접 비교한 추가 시험 |
| `data/v25/` | 보조 시험의 네 키, 준비 호출 32개와 본측정 384개 |
| `data/replay25/` | 위 보조 시험의 여러 에포크를 섞어 재검증한 자료. 동일 슬롯 256건과 구분한다 |
| `log/reference25.json`, `log/refslot25.json` | 공식 CPU 재서명과 변경된 메시지 거부 검사 |
| [버전별 패치](../../orb-devnet-1/patches/) | 지정된 Lighthouse 커밋에 적용할 소스와 Cargo.lock 변경 내역 |

경로의 25를 22 또는 23으로 바꿔 다른 버전을 확인할 수 있다. 명령과 환경을 남긴 JSON 및 로그에서 실험 장치의 홈 경로는 상대 경로로 정리했다. 경로의 기준점은 [실행 디렉터리](../../orb-devnet-1/)다. 서명 데이터는 격리된 시험용 입력과 공개키, 서명으로 구성되어 있다.

# Lighthouse의 leanXMSS 하위 트리 캐시 실험

[전체 결과](../../results/m2-lighthouse-b3-cache-2026-12-26/) · [저장된 원자료 재집계](../../results/m2-lighthouse-b3-cache-2026-12-26/RUN.ko.md) · [기존 실험 환경](../README.md)

각 버전에서 **CPU, Metal B3, CPU와 캐시, Metal B3와 캐시**를 한 실행 파일로 교차 측정한다. 키마다 장치별로 독립된 하위 트리 한 개를 보관한다. 적중하면 기존 경로에서 공개 노드를 읽어 인증 경로를 구성하고 B3의 후보 탐색은 유지한다. 미스 때는 기존 경로로 하위 트리를 만들고, 상위 노드와 대조한 후 보관한다. 원래의 키 직렬화 형식, 서명 바이트와 Metal 커널은 그대로 유지한다.

| 버전 | 캐시 패치 | 공개 시험 입력 | 하위 트리당 노드 데이터 |
|---|---|---|---:|
| 0.22.0 | [diff](patches/leanVM_0.22.0_opt.patch) | [22](meta/22/) | 32,736 B |
| 0.23.0 | [diff](patches/leanVM_0.23.0_opt.patch) | [23](meta/23/) | 36,828 B |
| 0.25.0 | [diff](patches/leanVM_0.25.0_opt.patch) | [25](meta/25/) | 40,920 B |

## Apple Silicon에서 새로 측정하기

저장소 루트에서 다음 명령을 실행한다. Metal을 사용할 수 있는 macOS 세션, Xcode 명령줄 도구, Rust, Python 3.9 이상 및 기존 Lighthouse 빌드 의존성이 필요하다. 원 측정은 Apple M2 8 GB, macOS 26.6.2, Rust 1.100.1에서 실행했다.

```bash
cd orb-devnet-1
bash setup.sh
bash cachevc/setup.sh
bash cachevc/measure.sh
```

기존 Lighthouse 구성과 lh22, lh23, lh25 및 의존성이 준비돼 있으면 첫 번째 setup.sh를 생략할 수 있다. 최초 빌드 시 원본과 의존성을 내려받는다. Python의 단언문을 사용하므로 최적화 옵션을 끈다. 시험은 로컬 합성 키와 별도 임시 DB를 사용한다. 운영 환경과 연결하지 않는다.

- [prepare.py](prepare.py)는 cb22, cb23, cb25와 cachevc 아래 세 leanVM 복사본을 만든다. 기존 실험용 복사본은 덮어쓰지 않는다. [backend.py](backend.py)가 캐시 패치를 적용하므로 diff를 따로 적용할 필요가 없다.
- [edge_test.py](edge_test.py)와 [edge_test.rs](edge_test.rs)는 키 재로드, 캐시 슬롯 분리, 스레드 공유, 블록 전환, 부분 블록 및 서명 일치를 점검한다. [manifest.py](manifest.py)는 입력과 수정된 소스의 해시를 대조한다.
- [src/inject.py](src/inject.py)와 [src/multi.rs](src/multi.rs)는 Lighthouse의 키별 서명 경로를 계측하고 한 묶음의 결과를 대조한다. [run.py](run.py)에서 실행 순서, 입력 키와 가상 에포크를 배정한다.
- [analyze.py](analyze.py), [oracle.py](oracle.py), [report.py](report.py)는 각각 원자료 대조와 통계, 공식 CPU 검증, 보고서 생성을 수행한다. 새 원자료는 cachevc/raw에, 표와 보고서는 cachevc/tables에 저장한다. 기기 정보와 해석은 원래의 M2 실험 기준이다.

## 엑셀 생성과 검산

위 명령으로 측정한 뒤 orb-devnet-1에서 실행한다.

```bash
python3 -m pip install --target cachevc/tools XlsxWriter==3.2.5 openpyxl==3.1.5
python3 -B cachevc/book.py
python3 -B cachevc/check_book.py
```

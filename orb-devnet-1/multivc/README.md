# Lighthouse 다건 서명 벤치마크

[측정 결과](../../results/m2-lighthouse-b3-multisign-2026-12-26/) · [원자료 복원과 재집계](../../results/m2-lighthouse-b3-multisign-2026-12-26/RUN.ko.md) · [기존 Lighthouse 구성](../README.md)

leanVM 0.22.0, 0.23.0, 0.25.0의 CPU와 Metal B3 경로를 같은 Lighthouse 실행 파일 안에서 교차 측정한다. 원래의 서명 연산과 Metal 커널을 유지한다. 각 요청의 시각을 독립적으로 수집하고 대조할 수 있도록 검증자 저장소와 서명 경로에 계측을 추가한다.

| 파일 | 역할 |
|---|---|
| [src/multi.rs](src/multi.rs) | 검증자별 합성 키, 별도 SQLite 저장소 두 개, 스트림 종료까지의 시간 측정, 서명 일치 확인 |
| [src/inject.py](src/inject.py) | 기존 [버전별 패치](../patches/)가 적용된 Lighthouse 복사본에 시험 코드 및 요청별 계측 추가 |
| [run.py](run.py) | 동일한 키·입력·리프를 사용하도록 실행 순서와 건수 배정 |
| [meta](meta/) | 3개 버전의 공개 시험 입력, 원본 및 계측 소스 해시, 실행 환경 |
| [analyze.py](analyze.py) · [submissions.py](submissions.py) | 요청별 시간을 대조하고 건수별 통계와 GPU 명령 제출 횟수별 통계 산출 |
| [oracle.py](oracle.py) · [src/check.rs](src/check.rs) | 공식 CPU 구현으로 서명 검산 |
| [report.py](report.py) · [template.html](template.html) | 표와 오프라인 보고서 생성 |

## 새로 측정하기

저장소 루트에서 실행한다. 호스트는 Metal을 사용할 수 있는 Apple Silicon Mac이다. 원 측정은 macOS 26.6.2, Rust 1.100.1, M2 8코어 환경에서 진행했다. Xcode 명령줄 도구, Rust, Python 3.9 이상과 기존 Lighthouse 빌드 의존성이 필요하다. 처음에는 Lighthouse 소스와 의존성을 내려받는다.

```bash
cd orb-devnet-1
bash setup.sh
bash multivc/prepare.sh
python3 -B multivc/manifest.py
bash multivc/measure.sh
```

기존 `lh22`, `lh23`, `lh25` 구성과 의존성이 준비된 경우 `setup.sh`를 생략할 수 있다. `prepare.sh`는 `mb22`, `mb23`, `mb25` 복사본을 만들고 기존 복사본을 덮어쓰지 않는다. `manifest.py`는 계측한 Rust 파일 12개를 대조한다. `measure.sh`는 기존 측정 자료가 있으면 멈춘다. 새 측정은 `multivc/raw`, 새 보고서는 `multivc/tables`에 저장한다. 공개된 합성 키만 사용하며 운영 키와 운영 DB를 사용하지 않는다.

보고서 설명은 원래의 장치와 실행 환경을 기준으로 한다. 다른 장치에서는 실험 환경과 해석을 다시 확인해야 한다. `PYTHONOPTIMIZE`를 설정하거나 Python에 `-O`를 넘기면 검산에 필요한 단언문이 비활성화된다.

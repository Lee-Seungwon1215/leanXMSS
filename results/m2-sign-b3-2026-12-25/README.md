# Apple M2의 leanXMSS 단건 서명과 B3

이 폴더는 2026년 12월 25일 Apple M2에서 측정한 V0, B1, B2, B3, R1, R2 결과를 담고 있습니다. 세 버전의 `_opt`에서 macOS `metal-trial`의 기본 서명 경로로 B3를 선택했습니다. 일반 CPU 빌드와 검증 경로는 그대로입니다.

| 버전 | V0 중앙값 | B3 중앙값 | V0 대비 단축 | R2 대비 단축 | V0 대비 탐색 해시 감소 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0.22.0 | 3.9215 ms | 3.2837 ms | 16.26% | 10.44% | 16.80% |
| 0.23.0 | 3.7907 ms | 3.2773 ms | 13.54% | 5.14% | 32.26% |
| 0.25.0 | 3.5075 ms | 3.1313 ms | 10.73% | 0.22% | 21.76% |

V0는 기존 Metal 서명입니다. B1은 후보를 16,384개씩 검사하고, B2는 첫 탐색과 인증 경로용 공개 리프 생성을 한 명령 버퍼로 제출합니다. B3는 두 기법을 함께 적용합니다. R1은 [cdk-rsx](https://github.com/3V-Interactive/cdk-rsx/blob/732401aa9d9a412398bb26a3b8589161cd480241/benches/crypto/cases/src/lean_xmss/search.cu#L77-L114)의 후보별 최소값 확인을 Metal로 옮겼고 R2는 공동 제출을 추가합니다. 여섯 조건의 제출 범위와 그리드는 버전별로 통일했습니다. 0.25의 B3와 R2는 중앙값이 비슷했습니다.

## 자료

- [상세 보고서](leanXMSS-M2-BR.ko.md)와 [엑셀](leanXMSS-M2-BR.ko.xlsx)
- [요약](leanXMSS-M2-BR.csv), [두 조건 간 비교](pairs.csv), [회차별](blocks.csv), [입력별](inputs.csv), [재시도별](retries.csv), [범위 확대 진단](scope.csv)
- [측정 당시 소스, 원자료, 재현 스크립트](leanXMSS-M2-BR.zip)와 [기본값 적용 후 검증 기록](validation.txt)

시간은 96개 입력을 조건마다 12회 교차 측정했습니다. 평균 해시 수는 별도 6회 계측했습니다. 탐색 시간은 리프 생성을 분리해서 측정했고 전체 서명은 각 조건의 실제 제출 방식을 사용했습니다. R1과 R2의 원본 전체 범위 단일 실행은 별도 진단에만 사용했고 반복 서명 통계에서 제외했습니다.

표는 기본값을 선정한 교차 실험의 기록입니다. ZIP 안의 패치는 기본값 적용 전 [기준 커밋](https://github.com/Lee-Seungwon1215/leanXMSS/tree/efc74b97c4510756d79b1ca86b7cc0323b5345af)의 실험용 차이입니다. 재현하려면 ZIP의 독립 소스와 README.ko.md를 사용하세요. 통합한 코드는 별도로 각 버전에서 서명 104개와 리프 8,192개를 대조했습니다.

## 기본 경로 확인

각 `_opt` 폴더에서 Metal을 지원하는 Mac으로 실행합니다.

```sh
cargo test --release --locked -p lean_xmss --all-features --lib metal_default_slices_and_bundles_on_retry -- --ignored --test-threads=1
```

이 테스트는 탐색 재시도가 필요한 입력에서 첫 제출의 리프 생성, 후보 수, 제출 횟수, CPU 서명과의 일치를 확인합니다.

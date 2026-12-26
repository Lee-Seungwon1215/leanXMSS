# orb-devnet-1 조건의 Lighthouse · leanXMSS 실험

[하위 트리 캐시 실험 소스](cachevc/) · [캐시 적용 전후 CPU·GPU 교차 측정 결과](../results/m2-lighthouse-b3-cache-2026-12-26/)

[다건 서명 실험 소스](multivc/) · [1~256건 CPU·GPU 교차 측정 결과](../results/m2-lighthouse-b3-multisign-2026-12-26/)

Apple M2에서 Lighthouse의 Izar 투표 서명과 검증을 CPU와 Metal로 비교했다. [실험 결과](../results/m2-orb-devnet-1-2026-12-25/README.md)와 [원자료 재집계 방법](../results/m2-orb-devnet-1-2026-12-25/RUN.ko.md)을 함께 제공한다.

[orb-devnet-1 초안](https://notes.ethereum.org/@ethpandaops/orb-devnet-1)이 지정한 XMSS 버전은 0.25.0이다. 0.22.0과 0.23.0은 공개키, 메시지, 서명 길이와 저장 형식을 버전에 맞춰 수정한 독립 실험이다. 세 버전 모두 [Lighthouse fbd087d](https://github.com/sigp/lighthouse/tree/fbd087d2ebafcb5944a1e1a80e868efd13f21720)를 사용한다.

| 버전 | 공개키 | 서명 | Lighthouse 구현 | CPU 원본 | Metal B3 및 Fused |
|---|---:|---:|---|---|---|
| 0.22.0 | 32 B | 1,556 B | [패치](patches/lighthouse-22.patch) | [0.22](../leanVM_0.22.0) | [0.22 opt](../leanVM_0.22.0_opt) |
| 0.23.0 | 36 B | 1,894 B | [패치](patches/lighthouse-23.patch) | [0.23](../leanVM_0.23.0) | [0.23 opt](../leanVM_0.23.0_opt) |
| 0.25.0 | 40 B | 2,264 B | [패치](patches/lighthouse-25.patch) | [0.25](../leanVM_0.25.0) | [0.25 opt](../leanVM_0.25.0_opt) |

## 시험 범위

- [단건 서명](lh-bench/benchmark.rs)은 검증자 저장소의 SQLite 리프 기록, XMSS 서명, 자체 검증을 포함한다. [서명 계측](lh-adapt/orb.rs)은 같은 바이너리에서 CPU와 GPU 경로를 선택한다.
- [슬롯 배정](net/scale.rs)은 검증자 16,000명, 코어 7,168명, 오빗 1,024명으로 MainnetEthSpec 시험 상태를 구성한다. 슬롯 1에 배정된 256명은 서로 다른 시험 키로 [투표에 서명](link/slot.rs)한다. 나머지 검증자는 식별용 공개키만 가진다. [검증 재실행](replay/test.rs)은 같은 슬롯의 서명을 CPU 직렬, Rayon 8스레드, Metal Fused로 비교한다.
- [루프백 통합 시험](net/README.md)은 검증자 32명인 MinimalEthSpec 체인 2개와 검증자 저장소 프로세스 1개를 사용한다. [GossipSub](net/orb_gossip.rs) 전송, [수신 검증](link/rx.rs), 중복 거부, 다음 블록에 각 서명이 한 번씩 포함되는지 확인한다.
- 공개된 합성 시드와 1,024리프 시험 키만 사용한다. 실행 계층은 모의 구현이다. 공개망 연결, 30개 노드 배포, 실제 합의 최종성은 시험 범위에서 제외한다. 운영 키와 운영 DB를 사용하지 않는다.

## 재실행

Apple Silicon Mac에 Metal, Xcode 명령행 도구, Python 3.9 이상, Git, CMake, Rust와 Cargo가 필요하다. 측정 환경은 macOS 26.6.2와 Rust 1.100.1이다. 새로 복제한 저장소에서 순서대로 실행한다.

~~~bash
cd orb-devnet-1
python3 -B verify_sources.py
bash setup.sh
python3 -B audit_injection.py
bash campaign.sh
bash check.sh
python3 -B net/hybrid.py
~~~

`setup.sh`가 지정된 Lighthouse 커밋을 내려받아 `lh22`, `lh23`, `lh25`에 각각 패치를 적용하고 release 시험 바이너리를 만든다. [호환성 처리](link/metal.py)는 objc2 0.6.5의 로컬 사본에서 Rust 형식 추론 충돌을 일으키는 참조형 반복자 구현 하나를 제외한다. 패치는 Cargo.lock을 포함한다. [검사 도구](audit_injection.py)는 패치가 반영된 소스와 폴더별 Rust 코드에서 재생성한 소스를 대조한다.

`campaign.sh`는 단건 시험, 전송 시험, 슬롯 배정과 검증을 수행한다. `check.sh`는 CPU 원본으로 서명을 다시 만들고 변경된 메시지가 거부되는지 검사한다. 마지막 명령은 CPU 전용, GPU 서명과 CPU 검증, GPU 서명과 GPU 검증을 정순과 역순으로 실행한다. 새 결과는 이 폴더의 `data/`와 `log/`에 저장한다. 측정 스크립트는 기존 결과가 있으면 중단하므로 반복 측정은 새 작업 디렉터리에서 수행한다.

## 출처

[소스 해시](sources.json)는 측정 시점의 leanVM 119개 파일과 버전별 패치의 SHA-256을 기록한다. 패치의 Cargo 경로는 이 저장소 기준 상대 경로로 바꾸고 해당 Git 인덱스와 해시를 갱신했다. 변경 전 패치 해시는 `original_patch_sha256`에 남겼다. Lighthouse에서 가져온 코드에는 [Apache License 2.0](LICENSE-Lighthouse)이 적용된다. 이 폴더의 패치는 연구용으로 수정한 내역이다.

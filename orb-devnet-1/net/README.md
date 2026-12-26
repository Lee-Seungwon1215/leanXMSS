# Lighthouse Izar 로컬 통합 시험

이 시험은 [Lighthouse fbd087d의 Izar 테스트](https://github.com/sigp/lighthouse/blob/fbd087d2ebafcb5944a1e1a80e868efd13f21720/beacon_node/beacon_chain/src/block_production/izar/tests.rs)를 확장한다. [이더리움의 12월 24일 공개 기록](https://pq.ethereum.org/updates/)과 [ethPandaOps의 orb-devnet-1 초안](https://notes.ethereum.org/@ethpandaops/orb-devnet-1)에 맞춰 제네시스부터 Izar를 사용한다. [Lighthouse의 상호운용성 가이드](https://github.com/sigp/lighthouse/blob/fbd087d2ebafcb5944a1e1a80e868efd13f21720/scripts/tests/izar/README.md)는 consensus-specs v1.7.3의 실행 요청 7개 목록과 leanVM 0.25.0을 지정한다.

## 시험 범위

| 설정 | leanVM 0.22.0 | leanVM 0.23.0 | leanVM 0.25.0 |
| --- | ---: | ---: | ---: |
| 프로필 코드 | 22 | 23 | 25 |
| XMSS 공개 키 길이 | 32 B | 36 B | 40 B |
| XMSS 서명 길이 | 1,556 B | 1,894 B | 2,264 B |
| 단일 투표 SSZ 길이, 압축 전 | 1,700 B | 2,038 B | 2,408 B |
| 적용 범위 | 실험용 규격 | 실험용 규격 | 상위 규격의 키·서명 형식 |

버전마다 독립적인 체인과 테스트 키를 생성한다. 형식이 다른 버전 사이에 투표를 교환하지 않는다. 0.22와 0.23은 Lighthouse의 키와 서명 표현을 바꾼 연구용 설정이다. 초안의 목표 규모는 30개 노드와 16,000개 검증자다. 활성 집합은 코어 7,168명과 오빗 1,024명으로 이뤄진다. 0.25를 포함해 아래 시험은 동일한 축소 조건으로 실행한다.

- 로컬 BeaconChainHarness 두 개와 LighthouseValidatorStore 하나가 별도 프로세스로 동작한다. 각 체인은 MinimalEthSpec, 검증자 32명, 코어 16명, 오빗 16명, 모의 실행 계층, 테스트 시계를 쓴다. 트랜잭션 실행이나 공개 네트워크 참여는 없다.
- 송신 체인은 슬롯 1에 실제로 배정된 위원들을 조회한다. 검증자 프로세스는 전용 SQLite 데이터베이스에서 서명 상태를 관리하고 테스트용 키의 리프 17로 투표한다. 키당 사용 가능한 범위는 0~1,023이다. 슬롯 1과 2의 블록·페이로드·PTC 테스트는 별도 리프 0~5를 사용한다.
- 송신 체인과 검증자 프로세스 간에는 표준 입출력으로 요청과 서명을 교환한다. 두 체인은 127.0.0.1로만 연결한다. 기본 시험에서 투표는 libp2p TCP, Noise, Yamux, GossipSub를 거치며 Lighthouse의 `PubsubMessage`, `SnappyTransform`, 포크 다이제스트, 서브넷 0을 사용한다. 즉시 발행을 위해 `flood_publish(true)`를 켰다. 별도 TCP 연결은 제네시스 일치 확인, 포트 협상, 검증 완료 응답을 담당한다.
- 수신 체인은 서명·서브넷을 검증한 뒤 포크 선택과 투표 풀에 반영한다. 동일 투표를 다시 검증하면 중복으로 거부되어야 한다. 슬롯 1과 2의 블록 및 페이로드를 수신 체인 안에서 생성·검증·가져오고, 슬롯 2에 수신한 모든 서명이 한 번씩 포함됐는지 검사한다.
- 전체 Lighthouse BN·VC 서비스, REST 통신, 실제 EL, 다중 클라이언트, 약한 네트워크, 장기 동기화나 최종성은 시험 범위에서 제외한다. 전체 orb-devnet-1 배포에는 별도의 Izar 지원 CL·EL, 호환 제네시스, 올바른 할당·키 패키지와 독립적인 네트워크가 필요하다. 상위 저장소의 `scripts/tests/izar/izar_interop.py`는 이미 배포한 네트워크를 관찰하는 도구다.

## 실행

저장소의 `orb-devnet-1`에서 `bash setup.sh`로 버전별 패치를 적용하고 빌드한다. 아래 명령은 개별 빌드 및 전송 시험 예시다. 공개 시험 키와 임시 DB만 사용한다.

```bash
bash build.sh 25
bash build.sh 22
bash build.sh 23
python3 -B net/run_pair.py --versions 25 22 23 --out data/pair
python3 -B net/run_pair.py --versions 25 22 23 --gpu-rx --out data/pair-gpu-rx
```

- `--gpu-rx`를 생략하면 CPU 수신 검증을 유지하며 서명 방식만 비교한다. 지정하면 두 번째 조건에서 서명과 수신 검증 양쪽에 GPU를 쓴다. 이 조건은 수신 측에서 기록한 `rx_gpu_ns`까지 검사한다. 두 조건의 출력 폴더를 구분한다.
- 기본은 `--transport gossipsub`이다. `--transport ssz`는 문제 진단용으로 SSZ를 TCP에 직접 전송한다. 이 결과는 GossipSub 성능 비교에 포함하지 않는다.
- 기본은 2쌍이며 순서는 CPU, GPU, GPU, CPU다. 각 실행은 새 프로세스로 시작한다. 콜드 스타트와 초기 Metal 준비 시간이 첫 번째 투표에 반영될 수 있다. `--pairs N`으로 반복을 늘릴 수 있다. 로그 파일이 존재하면 덮어쓰지 않는다. 기존 로그를 확인하고 요약만 다시 작성하려면 원래 인자에 `--parse-only`를 추가한다.

## 기록과 해석

각 버전 폴더에 프로세스별 실행 로그, 개별 투표의 `votes.csv`, 지표별 `summary.csv`가 남는다. 여러 버전을 한 번에 실행하면 상위 출력 폴더에도 통합 CSV를 만든다. 파서는 두 피어의 성공, CPU·GPU 간 동일한 제네시스·토픽·투표 루트·슬롯 1과 2의 블록 루트, 검증자별 서명 길이, 중복 거부, 슬롯 2의 포함 개수, GPU 커널 제출을 확인한다.

| 지표 | 측정 구간 |
| --- | --- |
| `sign_ns` | 검증자 프로세스 내부의 leanXMSS 서명 호출 |
| `vc_ns` | Lighthouse 검증자 저장소의 단건 투표 서명 호출 |
| `vc_ipc_local_check_ns` | 송신 체인의 요청부터 응답과 송신 측 추가 검증까지 |
| `verify_ns` | 수신 체인의 단건 투표 Gossip 검증 호출 |
| `verify_to_pool_ns` | 수신 검증 시작부터 포크 선택 반영·풀 삽입까지 |
| `sign_to_ack_ns` | 송신 측 요청부터 수신 측의 처리 완료 응답 도착까지 |

세부 구간은 일부 중첩된다. `sign_to_ack_ns`에는 테스트 전용 프로세스 간 통신, 추가 서명 검사와 응답도 포함되며 블록 포함 대기 시간은 제외한다. `ssz_bytes`는 Snappy 압축, TCP·Noise·Yamux 및 GossipSub 헤더를 포함하지 않는다. CSV의 가속비는 CPU 중앙값을 GPU 중앙값으로 나눈 값이고, 단축률은 100 × (1 − GPU 중앙값 / CPU 중앙값)이다. 동일한 슬롯과 키를 반복하는 소규모 기능 시험이므로 독립적인 입력 분포, 256건 배치 또는 실제 네트워크 지연의 추정에 쓰지 않는다.

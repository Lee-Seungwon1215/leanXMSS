# leanXMSS 서명과 검증을 Metal에서 실행하기

이 작업 트리는 `bindings-v0.23.0` 태그(549c90a78fec)를 사용합니다. 공개키는 36바이트, 서명은 리프 인덱스를 포함해 1894바이트입니다. 다른 버전의 키와 서명은 섞지 마세요. 기본 빌드는 원래 CPU 경로를 사용합니다.

## Metal 서명 기본값

macOS에서 `metal-trial`을 활성화하면 기본 설정인 64그룹 × 64스레드에서 B3를 사용합니다. 제출당 최대 131,072개 후보를 16,384개씩 순서대로 검사합니다. 성공한 구간을 끝까지 계산한 뒤 이후 구간의 해시 계산을 생략합니다. 인증 경로에 공개 리프 1,024개가 필요할 때 첫 탐색과 리프 생성을 한 명령 버퍼에 담습니다. 재탐색할 때는 리프를 다시 생성하지 않습니다.

부분 트리는 리프를 따로 제출합니다. 기본값과 다른 그리드나 탐색 범위 및 가변 설정은 기존 그룹별 탐색을 유지합니다. CPU 탐색은 `metal_trial::configure(None)`, CPU 리프 생성은 `metal_wots::use_cpu(true)`로 선택합니다. `metal_wots::Sample::bundled`가 참이면 탐색 GPU 시간에 리프 생성이 이미 포함돼 있습니다. [M2 측정 결과](../../results/m2-sign-b3-2026-12-25/)를 참고하세요.

## 한 번에 확인하기

macOS에서 이 저장소 최상위 폴더를 열고 다음 명령을 실행합니다.

```sh
./m2-baseline/run-metal.sh 1024
```

실행 스크립트는 PATH의 Cargo를 먼저 찾고, 없으면 이 Mac의 `$HOME/Ethereum/.m2-tools` 설치를 사용합니다. 인수를 생략하면 256개를 검사합니다. 1024를 지정하면 서로 다른 테스트 키 1,024개를 만들고 GPU로 서명한 뒤 모든 서명을 CPU로 검증합니다. 이어서 단건 검증과 1, 256, 512, 768, 1024개 단위의 배치 검증을 실행합니다. 출력의 `None`은 체인만 GPU에서 처리하는 구성입니다.

첫 번째 테스트 키의 범위는 1,024개 리프이며 나머지는 한 리프씩입니다. 예제의 시드는 공개된 테스트 값입니다. 서명 과정에서 비밀 시드가 Metal 공유 메모리로 전달됩니다. 실사용 키를 쓰지 마세요. 이 예제는 기능 확인용이며 성능 벤치마크와 합의 클라이언트 전체 동작은 다루지 않습니다.

## 기존 0.22 경로와 대응 관계

| 기능 | 활성화와 선택 | 처리 범위 |
| --- | --- | --- |
| 서명용 리프 생성 | `metal`과 `metal_wots::prepare` | `Fused`, `Two`, `Four`, `InterLeaf`. 기본값은 `InterLeaf`와 그룹 크기 32 |
| 최소 randomizer 탐색 | `metal-trial`과 `metal_trial::configure` | 고정 또는 가변 탐색 범위. `metal`도 함께 활성화 |
| 서명 측정 정보 | `metal-timings` | `take_sample()`로 직전 실행 정보 확인 |
| 단건 및 배치 체인 복원 | `metal-chains`와 `metal_chains::prepare` | `Flat`, `Pair`, `Compact`, `Sorted` |
| 배치 검증의 나머지 해시 | `metal-verify`와 `metal_chains::prepare_verify` | `Leaf`, `Split`, `Fused`, `FusedValues`, `FusedPaths`, `FusedBoth` |
| CPU 경로 구간 기록 | `m2-stages` | tracing 구간 |

Metal 서명은 별도 설정 없이 `InterLeaf`로 리프 간 병렬화를 사용합니다. 첫 커널은 스레드마다 리프 하나의 SHAKE256 출력을 GPU 전용 버퍼에 씁니다. 둘째 커널은 스레드마다 체인 하나를 끝까지 계산해 시작값을 덮어씁니다. 마지막 커널은 체인 끝값을 리프로 압축합니다. 세 커널을 한 명령 버퍼에 담아 제출합니다. 서명 스레드에서 `lean_xmss::metal_wots::prepare(lean_xmss::metal_wots::Variant::Two, 32)?`를 호출하면 `Two`로 전환합니다. `Two`는 같은 그룹에서 시작값을 만든 뒤 체인을 계산하고 별도 커널에서 리프를 압축합니다.

`metal-verify`는 `metal-chains`를 활성화하는 별칭입니다. 검증 설정은 호출 스레드별로 준비합니다. 준비하지 않은 스레드에서는 CPU 검증을 사용합니다. 일반 `verify()`는 준비 후 체인 복원에만 GPU를 씁니다. 한 건도 경로 계산까지 GPU에서 실행하려면 `prepare_verify` 후 `verify_batch`에 한 건을 전달합니다. `metal_chains::use_cpu()`로 해당 스레드의 GPU 검증 설정을 해제할 수 있습니다.

```rust
use lean_xmss::metal_chains::{self, Finish, Variant, Vote};

fn verify_votes(votes: &[Vote]) -> Result<Vec<bool>, String> {
    if votes.is_empty() {
        return Ok(Vec::new());
    }
    metal_chains::prepare_verify(Variant::Sorted, 64, votes.len(), Finish::Fused, 32)?;
    metal_chains::verify_batch(votes)
}
```

반복 측정 시에는 최대 배치 크기로 한 번만 준비한 뒤 같은 스레드에서 버퍼를 재사용합니다. `Leaf`는 WOTS 공개키 해시까지 GPU에서 계산합니다. `Split`은 WOTS 공개키와 인증 경로를 별도 커널에서 처리합니다. `Fused` 계열은 두 연산을 결합합니다. `Values`는 체인 값, `Paths`는 인증 경로, `Both`는 두 배열을 모두 열 우선으로 배치합니다. 최종 루트 비교와 입력 순서 복원은 CPU가 수행합니다.

## 버전별 처리

이 버전은 18바이트 해시, 72개 WOTS 체인, 목표 합 147을 사용합니다. 원래 Rust 구현의 `digest_input`, `randomizer_plus`, `codeword`와 키 직렬화 규칙을 유지합니다. GPU는 리프당 SHAKE256 스트림 하나를 만들고 22바이트 주소로 각 체인을 계산합니다. 서명에서 `wots_open`, 상위 트리 계산과 키 생성은 CPU 경로입니다. 검증의 메시지 인코딩 검사도 CPU가 수행합니다.

0.22의 `m2-baseline/metal-verify` 실험에서 사용한 분리형·결합형 후처리를 이 버전의 배치 API에서 직접 선택할 수 있습니다. 이전 버전 전용 측정 스크립트와 과거 결과, STARK 변경은 포함하지 않습니다.

## 재검증

Cargo가 설정된 macOS 터미널에서 다음 명령을 실행합니다. 마지막 명령은 Metal 장치가 필요한 추가 테스트만 선택합니다.

```sh
cargo test --release --locked -p lean_xmss
cargo test --release --locked -p lean_xmss --all-features -- --test-threads=1
cargo test --release --locked -p lean_xmss --all-features --lib metal_ -- --ignored --test-threads=1
```

추가 테스트는 CPU와 GPU의 최소 후보, 리프, 서명 바이트, 체인 끝값 및 개별 검증 결과를 비교합니다. 거부 벡터와 정상 입력을 섞은 배치, 마지막 32비트 후보, 자리올림과 비어 있는 입력도 포함합니다.

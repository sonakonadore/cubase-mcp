# Cubase 14 MCP 사용 가이드

이 Mac에는 서버가 `cubase`라는 이름으로 등록되어 있다. Cubase에서 프로젝트를 열고 Codex에 **“현재 Cubase 트랙 이름과 템포를 읽어줘”**라고 하면 연결과 대상 프로젝트를 함께 확인할 수 있다. 서버 실행 파일은 이 저장소의 `.venv/bin/cubase-mcp`다.

## 작업할 프로젝트 고르기

| 하고 싶은 일 | 어디에 적용되는지 | 이렇게 요청하면 된다 |
|---|---|---|
| 믹서 상태 확인, 페이더·팬·뮤트 조작, 재생·정지 | 지금 활성화된 Cubase 프로젝트 | “현재 트랙을 읽고, MCP Vocal의 페이더를 −3 dB로 맞춘 뒤 Cubase 표시값을 알려줘.” |
| 열린 프로젝트의 플러그인 조절 | 선택한 트랙의 실제 VST 파라미터 | “MCP Serum에서 첫 번째 장치의 Main Vol 값을 읽어줘.” 트랙 이름 또는 믹서 인덱스를 쓸 수 있다. |
| MIDI·오디오 이벤트, 마커, FX 리턴·센드, 새 VST3 배치 | 지정한 DAWproject 파일 | “이 교환 파일의 Keys 트랙에 4박 MIDI 클립을 만들고 첫 마디에 배치해줘.” 편집 후 Cubase의 **File → Import → DAWproject**로 연다. |
| Serum 사운드 제작 | 설치된 Serum 프로세서와 로컬 프리셋 | “Serum 2로 짧은 베이스를 만들고 WAV로 들려줘. 마음에 들면 Keys 트랙에 넣자.” |
| Omnisphere 패치 찾기·내보내기 | 설치한 STEAM 라이브러리와 VST3 프리셋 | “Omnisphere에서 벨 패치를 찾아 첫 번째 결과를 VST3 프리셋으로 내보내줘.” |

**인덱스 기준이 다르다.** 실시간 숫자 인덱스는 Cubase 믹서 순서다. 교환 파일에서는 일반 트랙과 리턴을 각각 0부터 센다. 실시간 호출에는 트랙 이름을, 파일 작업에는 `get_track_layout`으로 읽은 인덱스를 쓰면 대상을 확인하기 쉽다.

## 예제 열기

[Cubase MCP Starter.dawproject](../examples/Cubase%20MCP%20Starter.dawproject)를 Cubase의 **File → Import → DAWproject**로 열면 다음을 확인할 수 있다.

- `MCP Keys`의 첫 마디에 MIDI 번호 60, 64가 한 박씩 들어 있다. 악기를 지정하면 소리를 들을 수 있다.
- `MCP Vocal`에서 `MCP Reverb`로 향하는 포스트 페이더 센드는 선형 게인 25%다. 리턴은 빈 FX 채널로 시작한다.
- 시작 위치에 `MCP Intro` 마커가 있다.

기존 곡을 편집하려면 **File → Export → DAWproject**로 복사본을 만든다. MCP의 `select_exchange_project`로 그 파일을 선택한 뒤 편집하고, 가져오기 대화상자에서 새 프로젝트로 열어 결과를 확인한다. 파일 편집은 선택한 교환 파일에 저장된다.

## Ableton MCP에서 옮긴 작업

기준은 이 Mac의 Ableton MCP 작업 트리에서 추출한 도구 61개다. 서버의 `get_cubase_capabilities`는 각 이름과 실제 적용 대상을 반환한다. [61개 기준 목록](../neocp/cubase14/ableton-tools.json)

| 기능 | Cubase 14에서의 동작 |
|---|---|
| 클립 만들기·복사·이름 변경·삭제, MIDI 음표 읽기·쓰기·삭제 | 파일의 씬 슬롯을 편집한 후 `duplicate_to_arrangement`로 타임라인에 배치한다. 기존 타임라인의 단일 Notes 이벤트는 `scope="arrangement"`로 직접 편집할 수 있다. 도구의 음표 위치·길이는 4분음표 한 개를 1박으로 센다. |
| 클립 실행·정지 | `fire_clip`은 한 번 재생하거나 `loop=true`로 반복한다. `quantization_beats=4`를 주면 같은 파일의 클립을 공통 4박 격자에서 전환한다. MIDI는 `NeoCP Notes`를 입력으로 받는 모니터 중인 트랙으로, 오디오는 macOS 출력으로 재생한다. 트랙 번호가 Cubase 수신 트랙을 자동 선택하지 않는다. 재생 격자는 파일 템포를 따르는 MCP 미리듣기 시계다. Cubase 트랜스포트에 동기화된 네이티브 Session View는 제공하지 않는다. |
| 리턴·센드·라우팅 | 교환 파일에서 내부 출력 대상, FX 리턴과 센드를 편집한다. 활성 믹서에서는 실제 입출력 버스 이름을 읽을 수 있다. 라이브 버스 변경은 호스트가 요청한 이름을 다시 보고해야 성공한다. 14.0.10에서 테스트한 하드웨어 입력 해제 요청은 적용되지 않았다. |
| 플러그인 탐색·추가·파라미터 | Cubase VST3 스캐너에서 클래스 ID를 찾고 MediaBay 로컬 데이터베이스에서 샘플·프리셋을 검색한다. 새 장치와 프리셋은 교환 파일에 넣는다. `get_device_parameters`는 열린 트랙의 악기, 점유된 인서트 순서로 인덱싱하고 페이지별로 읽는다. `set_device_parameter`는 0~1 값 또는 Cubase 표시 문자열을 받는다. |
| Serum 2·FX·Omnisphere | Serum 제어 상태 편집·검증, 설치 자산 검색, 프리셋 읽기·쓰기, 악기·FX WAV 렌더, 후보 비교를 제공한다. Cubase용 형식은 VST3다. Serum AU 프리셋의 프로세서 상태도 VST3로 담을 수 있다. Omnisphere는 Part 1 복원을 검증한 후 내보낸다. |
| 피드백·선호·오디션 기록 | 사용자가 동의하면 이 Mac의 SQLite에 기록한다. 기본값은 꺼짐이다. |

Cubase는 내보낼 때 시간축을 초로 기록할 수 있다. 일정한 템포에서는 노트·클립의 초와 박을 상호 변환한다. **템포 자동화가 있는 초 단위 타임라인, 다른 클립을 참조만 하는 MIDI 이벤트**의 직접 노트 편집은 추가 지원이 필요하다. 음소거한 개별 음표는 MCP 전용 아카이브 항목에 보존하고 Cubase에서 발음되는 음표 목록에서는 제외한다. Cubase가 다시 내보낼 때 이 항목은 사라질 수 있다.

## 확인한 환경과 결과

- Cubase Pro 14.0.10과 NeoCP Bridge 1.3.4가 stdio MCP를 통해 연결됐다. MIDI Remote가 컨트롤 2,745개를 보고했다. 페이더 원복과 재생·정지 상태를 실제 호스트에서 다시 읽었다.
- Cubase로 가져온 뒤 다시 내보낸 파일에 MIDI 번호 60·64, 리버브 센드 0.25, 마커, Serum 2 악기 및 Serum 2 FX가 들어 있었다. 악기 VST3 상태에서 오실레이터 팬 −20을 다시 확인했다.
- 실시간 장치 조회에서 Serum 2와 Serum 2 FX가 각각 파라미터 2,623개를 보고했다. 악기 Main Vol을 50%에서 70%로 변경하고 50%로 복원했다.
- 설치된 Serum 2.1.4의 상태 스키마는 10이었다. 악기·FX를 각각 48 kHz, 2초로 렌더했다. 네이티브 프리셋 재가져오기, VST3·AU 내보내기, Omnisphere 팩토리 패치의 VST3 내보내기를 확인했다.
- CraftAnything 0.6.1로 설치된 Cubase 실행 파일의 x86_64와 arm64 슬라이스를 확인했다. REA 6.10.1로 DAWproject 번들의 arm64 Mach-O를 검사했고, Ghidra 11.4.2로 같은 모듈의 공개 진입점 `GetPluginFactory`, `bundleEntry`, `bundleExit`를 디컴파일했다. 실제 제어는 MIDI Remote와 DAWproject를 사용한다. [로컬 바이너리 관측값](cubase14-binary-evidence.json) · [Steinberg DirectAccess](https://steinbergmedia.github.io/midiremote_api_doc/advanced-topics/direct-access/) · [DAWproject 포맷](https://github.com/bitwig/dawproject)

## 오디오 분석 가속

Rust 1.74 이상과 Cargo가 있으면 설치한 MCP 가상환경의 Python으로 아래 명령을 실행한다.

```sh
.venv/bin/python scripts/build_audio_accelerator.py
```

오디오 분석의 트루피크 기본 설정(4배 오버샘플링, 모노·스테레오)에 Rust를 자동 사용한다. 네이티브 라이브러리가 없거나 입력이 기본 설정과 다르면 NumPy로 계산한다. `CUBASE_MCP_DISABLE_RUST=1`로 실행하면 항상 NumPy를 사용한다. 템포 감지는 60~200 BPM 후보와 보간에 필요한 인접 지연까지만 계산한다.

이 Mac에서 합성한 48 kHz 스테레오 120초 입력을 분석했을 때 트루피크 중앙값은 360 ms에서 82 ms로 줄었다. 전체 분석은 3.27초에서 2.74초로 줄었으며 보고서의 수치는 같았다.

## 다시 설치할 때

현재 설치된 가상환경에는 서버와 네이티브 호스트가 들어 있다. 같은 저장소를 새로 설치할 때는 저장소 루트에서 다음 명령을 실행한다. 마지막 빌드에는 Apple 명령줄 도구와 `pluginterfaces` 폴더가 들어 있는 Steinberg VST3 SDK가 필요하다.

```sh
uv sync --locked --no-editable --extra dev
sh scripts/build_processor_host.sh /path/to/vst3sdk
.venv/bin/neocp-install
codex mcp add cubase -- "$PWD/.venv/bin/cubase-mcp"
```

Cubase에서 프로젝트를 연 뒤 MIDI Remote에서 **NeoCP – Bridge**를 확인한다. 새로 설치한 스크립트가 목록에 없을 때는 **Reload Scripts**를 사용한다. 재생에 쓰는 `NeoCP Notes`와 브리지 메시지용 `NeoCP to Cubase`·`NeoCP from Cubase`는 서로 다른 포트다. [상위 프로젝트 v1.3.4](https://github.com/neox69/NeoCP/releases/tag/v1.3.4)

# 공용 빌더로 메타데이터 drift 제거

> Rust · 리팩터링
> 원본은 사내 비공개 레포입니다. 코드와 diff는 실제 커밋 그대로이고, 내부 proto 패키지 경로와 일부 룰 이름만 일반 이름으로 바꿨습니다.

## 1. 문제

비전 추론 결과를 받아 이벤트와 오버레이를 내보내는 Rust 룰 엔진에는 감지 룰이 여러 개 있었습니다. 룰마다 출력에 붙는 프레임 메타데이터(`FrameInfo`)를 **emit 위치에서 직접** 조립하고 있었고, 공용 생성자가 없었습니다.

그 결과 필드가 조금씩 달라졌습니다(drift). `capture_time`을 넘기는 룰도 있었지만, 일부 룰은 `..Default::default()` 때문에 **조용히 빠뜨리고** 있었습니다. `capture_time`이 없으면 오버레이 소비자가 bbox를 WebRTC 영상과 맞출 시각 기준이 없습니다. 그래서 프레임 단위의 영상↔감지 결과 동기화가 **에러 없이 실패**하고 있었습니다.

## 2. 선택한 방식

- 입력 형태별로 빌더를 하나씩 둡니다.
  - `frame_info_from_batch`: 스트리밍 추론 배치에서 만듦(프레임별 오버레이 경로)
  - `frame_info_from_keyframe`: 저장된 keyframe에서 만듦(해상도와 원본 타임스탬프 포함)
- 범위 안의 emit 위치를 모두 빌더로 바꿨습니다. upstream 메시지에 없는 필드(`width`/`height`)는 빌더 안에서 **이유를 주석으로 남기고** `None`으로 둡니다. 나중에 필드가 생기면 한 곳만 고치면 됩니다.
- 함수 시그니처를 바꿔야 하는 한 곳은 이번 범위에서 무리하게 고치지 않았습니다. `NOTE`와 후속 과제로 남겨 변경 범위를 좁혔습니다.

## 3. 결과

- `capture_time`을 빠뜨리던 룰 2곳을 수정해, 프레임별 오버레이 스트림에 시각 정보가 일관되게 실림
- 복붙으로 똑같았던 메타데이터 조립 블록 3곳의 중복 제거
- 새 룰은 helper 하나만 호출하면 올바른 메타데이터를 얻음. 같은 drift가 다시 생길 수 없는 구조

## 4. 코드

- [`frame_info.rs`](./frame_info.rs): 새로 추가한 공용 빌더 모듈
- [`call-sites.diff`](./call-sites.diff): 룰별 emit 위치를 바꾼 실제 diff
  - `crowd_counting`, `line_crossing_counter`: 중복 블록을 빌더 호출로 교체
  - `frame_publisher`, `image_describer`, `incident_detector`: keyframe 경로의 복붙 블록 제거
  - `ppe_violation`: `capture_time`이 빠지던 오버레이 emit을 수정. 시그니처를 바꿔야 하는 이벤트 emit은 `NOTE`로 남김
  - `zone_intrusion`: `capture_time`이 빠지던 곳 수정. 빌더에 batch를 넘기도록 시그니처를 `&str` → `&ResultBatch`로 변경

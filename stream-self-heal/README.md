# 스트림 self-heal & liveness 판정

> Python · asyncio · MediaMTX(RTSP→WebRTC) · BFF
> 원본은 사내 비공개 레포입니다. 코드는 실제 구현 그대로이고, 내부 패키지·서비스·호스트명만 일반 이름으로 바꿨습니다(설정·클라이언트 모듈은 제외해 단독 실행은 되지 않습니다).

## 1. 문제

32채널 영상 관제 화면(video wall)을 위한 BFF를 만들었습니다. 카메라 레지스트리가 RTSP 주소를 갖고 있고, 미디어 릴레이(MediaMTX)가 이를 받아 브라우저에 WebRTC로 다시 내보냅니다. 운영 중 두 가지 문제가 있었습니다.

1. **설정 drift**: 카메라 소스를 다른 호스트로 옮기면 레지스트리 주소는 바뀌지만, 릴레이에 캐시된 path는 옛 주소를 계속 당겨서 타일이 검은 화면이 됨
2. **죽은 스트림과 멈춘 스트림**: 소스 서버가 불안정해서 연결이 끊기거나(hard disconnect), **연결은 유지된 채 프레임만 끊기는**(soft freeze) 경우가 있었음. 그러면 마지막 프레임이 멈춘 타일이 화면에 그대로 남음

## 2. 제약

- 릴레이는 외부 오픈소스라 HTTP API만 쓸 수 있음
- 브라우저의 `<video>.readyState`는 freeze를 감지하지 못함(연결이 살아 있으면 정상값 유지)
- 여러 운영자가 같은 화면을 띄워 두고 polling함

## 3. 선택한 방식

**① Reconcile 루프**: 원하는 상태(레지스트리)와 실제 상태(릴레이)를 비교해 **차이 나는 path만** 고칩니다.
- 없는 path는 생성하고, RTSP 주소가 어긋난 path는 remove 후 re-add합니다. transcode path는 upstream 설정 위치가 달라서 건드리지 않습니다.
- path를 만들 때 소스 probe가 일어날 수 있어 `Semaphore(8)`로 동시성을 제한했습니다. 카메라가 한꺼번에 올라올 때 probe 폭주를 막기 위해서입니다.
- best-effort: 한 카메라가 실패해도 나머지 처리는 막히지 않습니다.

**② 미디어 계층에서 liveness 판정**: `live = ready AND bytesReceived가 직전 샘플 대비 증가`
- hard disconnect는 `ready=False`, soft freeze는 bytes가 더 늘지 않는 것으로 잡아냅니다.
- **샘플링은 최대 2초에 1회로 하고 결과를 공유합니다.** 그러지 않으면 접속한 브라우저 수나 polling 빈도에 따라 판정 간격이 달라지고, 판정 결과도 흔들립니다.
- **Fail-open**: 릴레이에 일시적으로 접근하지 못하면 "전부 죽음"이 아니라 "모름"(`{}`)을 반환합니다. 잠깐의 장애로 관제 화면 전체가 비는 것을 막기 위해서입니다.
- 프론트는 `live:false`가 **연속 2회**(약 8초) 나와야 타일을 숨기고, 살아나면 바로 복귀시킵니다. hysteresis로 깜빡임을 막습니다.

## 4. 결과

- 소스 호스트를 옮긴 뒤에도 수동 조치 없이, 다음 목록 조회 때 path가 자동으로 다시 지정됨
- 실환경 검증: 죽은 채널은 `ready=False / bytes=0`, 정상 채널은 3초마다 약 1.5~5MB씩 증가해 두 경우가 명확히 구분됨
- 멈춘 타일이 화면에서 사라지고, 헤더에 `N offline` 배지로 표시됨

## 5. 코드

- [`sources.py`](./sources.py): `/api/sources` 핸들러. reconcile 루프(`list_sources`)
- [`mediamtx.py`](./mediamtx.py): 릴레이 연동 모듈
  - `liveness()`: ready와 bytes 증가량으로 판정, 2초 샘플 공유, fail-open
  - `existing_paths()`: drift 감지용으로 `{name: source}` 반환
  - `ensure_path()`: 코덱 probe 후 passthrough와 transcode 중 선택. `runOnDemandRestart: False`로 죽은 upstream을 재시도 폭주로 두드리는 것을 막음

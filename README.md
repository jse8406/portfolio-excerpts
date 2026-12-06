# Portfolio Excerpts: 진승언 (Backend)

현재 재직 중인 회사(Vision AI 솔루션)에서 작업한 코드 중 핵심 부분을 발췌했습니다.

> ⚠️ 원본은 회사 비공개 레포입니다. 이 레포의 코드는 **실제 구현 그대로**이며, 회사·고객사·내부 패키지·호스트명 같은 식별 정보만 일반 이름으로 바꿨습니다. 의존 모듈은 제외했기 때문에 단독 실행은 되지 않습니다.

| 항목 | 한 줄 요약 | 스택 |
|---|---|---|
| [stream-self-heal](./stream-self-heal) | 32채널 영상 관제 BFF. 레지스트리↔미디어 릴레이 설정 drift를 reconcile하고, 연결은 유지된 채 프레임만 끊긴 스트림(soft freeze)을 바이트 증가량으로 판정 | Python, asyncio, MediaMTX |
| [shared-builder-refactor](./shared-builder-refactor) | 여러 감지 룰에 흩어져 있던 메타데이터 조립을 공용 빌더로 통합. 조용히 빠지던 `capture_time`을 복구해 영상↔감지 결과 동기화의 기반을 마련 | Rust |

각 폴더의 README는 **문제 → 제약 → 선택한 방식 → 결과** 순서로 작성했습니다.

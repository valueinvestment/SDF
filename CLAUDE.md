# CLAUDE.md

## Phase 10–11 컨텍스트
- 목적: 로봇 텔레메트리를 MQTT로 수신하고, 백엔드를 AWS(ECS Fargate)에 배포·운영한다.
- 원칙: 측정하지 않은 성능 수치는 문서·커밋 메시지에 쓰지 않는다. 측정값은 docs/measurements/에 조건과 함께 기록한다.
- 금지: AWS 자격증명을 코드·.env 예시·워크플로에 넣지 않는다. terraform apply/destroy를 실행하지 않는다(사람이 실행).
- 기존 WebSocket 프로토콜(프론트가 받는 메시지 스키마)은 바꾸지 않는다. 바꿔야 하면 spec에 사유를 적고 멈춘다.

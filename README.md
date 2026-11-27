# korean-intent-agent

Assist에서 선택하는 한국어 Conversation Agent. 공통 패키지의 명령·슬롯 데이터를 사용하고 HA Intent 및 기존 LLM Agent에 연결한다.

한국어 의도 문장과 슬롯 데이터의 기준은 [plplaaa2/intents의 dev 브랜치](https://github.com/plplaaa2/intents/tree/dev)다. 에이전트에서 이 데이터를 불러오는 방식은 구현 단계에서 정한다.

현재 골격은 한국어 요청을 Home Assistant 기본 로컬 에이전트에 위임한다. HACS 설치에는 공개 버전, 문서 및 이슈 주소, 담당자 정보와 브랜드 아이콘이 필요하다. [공통 설계](../architecture.md)와 [검증 계획](../compatibility.md)을 참조한다.

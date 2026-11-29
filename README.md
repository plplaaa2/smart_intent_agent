# Korea Smart Intent Agent for Home Assistant

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg?style=for-the-badge)](https://github.com/hacs/integration)
![version](https://img.shields.io/badge/version-v0.1.0-blue.svg?style=for-the-badge)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-Support%20Me-F16061?style=for-the-badge&logo=ko-fi)](https://ko-fi.com/plplaaa2)

한국어 음성 인식 결과를 보정하고 Home Assistant의 로컬 Intent와 기존 LLM 에이전트에 연결하는 Assist 대화 에이전트입니다.

한국어 Intent 문장 데이터의 개발 기준은 [plplaaa2/intents의 dev 브랜치](https://github.com/plplaaa2/intents/tree/dev)입니다. 현재 에이전트는 HA에 설치된 기본 Intent 데이터를 사용합니다.

버전 0.1.0은 한국어 요청을 Home Assistant 기본 로컬 에이전트에 위임한다. 설치와 문제 보고는 [GitHub 저장소](https://github.com/plplaaa2/smart_intent_agent)를 이용한다. 통합은 로컬에서 동작하며, 선택한 LLM 에이전트에 따라 요청이 외부로 전달될 수 있다.

## 기능

- 한국어 STT 결과의 동작 표현과 기기 이름 띄어쓰기 보정
- 노출된 이름·별칭과 유사도를 비교한 기기 제어 및 상태 조회
- 명시적인 장면 실행 요청의 이름 보정
- 영역 이름 보정 후보와 HA Intent 미리보기
- 로컬 Intent 미매칭 시 선택한 LLM 에이전트로 전달
- 날씨 조회의 LLM 우선 처리와 실패 시 로컬 폴백
- Assist 상세 디버그에서 보정 단계와 결과 확인

영역 이름 유사도 보정은 현재 미리보기까지 지원합니다. 동작 유사도 설정은 추후 기능을 위해 저장됩니다.

## 설치

### HACS

[![HACS에서 저장소 열기](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=plplaaa2&repository=smart_intent_agent)

HACS에서 이 저장소를 사용자 지정 통합 저장소로 추가하고 **Korea Smart Intent Agent**를 설치한 뒤 Home Assistant를 재시작합니다. 개발 버전을 사용할 때는 HACS에서 `dev` 브랜치를 선택합니다.

### 수동 설치

`custom_components/smart_intent_agent` 폴더 전체를 Home Assistant의 `config/custom_components/`에 복사하고 재시작합니다.

## 설정

1. **설정 → 기기 및 서비스 → 통합 추가**를 엽니다.
2. **Korea Smart Intent Agent**를 검색하여 추가합니다.
3. 통합의 **구성**에서 보정 기능, 유사도와 LLM 폴백을 설정합니다.
4. **설정 → 음성 도우미**에서 사용할 어시스턴트의 대화 에이전트로 Korea Smart Intent Agent를 선택합니다.
5. 제어할 기기를 Assist에 노출합니다.

## 보정과 디버그

## STT 보정 후보 관찰

설정 → 기기 및 서비스 → Korea Smart Intent Agent → 구성에서 STT 자동 보정(기본 끔), 영역 이름 보정(켬), 기기 이름 보정(켬), 띄어쓰기 보정(켬)을 조절할 수 있다. 영역명·기기명·동작 표현의 최소 유사도는 각각 70~95%에서 5% 단위로 선택하며, 기존 공통 점수는 가장 가까운 선택지로 가져온다. 동작 표현 보정과 그 점수는 추정 기능 구현 전까지 저장만 한다. 에이전트는 한국어 전용이다. 띄어쓰기 재시도는 STT 자동 보정과 띄어쓰기 보정이 모두 켜져 있을 때 적용된다.

STT 자동 보정이 켜져 있고 기본 에이전트가 원문에 의도 미매칭을 반환하면, HA에 로드된 한국어 Intent 템플릿에서 붙여 쓰는 표현을 찾아 공백 보정 후보를 최대 하나 만든다. 예를 들어 템플릿에 `알려줘`가 있으면 `알려 줘`를 붙여 쓸 수 있다. 슬롯에 해당하는 입력은 그대로 보존하며, HA 미리보기에서 Intent, 문장 패턴과 슬롯이 확인된 후보만 한 번 재시도한다. Assist 디버그의 `intent_output.response.speech.plain.extra_data.smart_intent_agent.spacing_retry`에서 보정 문구와 응답 유형, 오류 코드를 확인할 수 있다. 보정 문구에는 발화에 포함된 기기 이름이 들어갈 수 있다.

기기명 보정은 원문에서 대상 미매칭(`no_valid_targets`)을 반환할 때 적용한다. 켜기·끄기·열기·닫기·틀기 형태에서 Assist에 노출된 기기 이름이나 별칭이 공백을 제외하고 한 기기에만 일치하면, 기기 이름과 동작의 띄어쓰기를 함께 정리한다. HA가 같은 동작과 해당 기기 하나를 확인한 경우에만 한 번 재시도한다. 최초 오류와 보정 분기는 `spacing_retry.initial_error_code`와 `spacing_retry.mode`에 기록한다.

띄어쓰기 후보가 없거나 미리보기에서 탈락하면 원문을 기준으로 영역·이름 보정 후보를 로컬 Intent에 대조한다. STT 자동 보정과 기기 이름 보정이 켜져 있고 이름 후보의 Intent, 다른 슬롯, 대상 기기 하나가 확인되면 한 번 재시도한다. 영역 후보는 미리보기만 한다. HA가 영역만 미해결 슬롯으로 식별하면 해당 부분만 보정한다. 온도·상태·타이머 조회에서는 조건에 맞는 영역 중 70점 이상이 정확히 하나일 때만 후보로 삼는다. 다른 명령은 설정된 이름 유사도와 차점의 점수 차를 적용한다.

기기 상태 조회에서도 HA가 기기 이름만 찾지 못하면 노출된 이름·별칭을 기기 이름 유사도 기준으로 비교한다. 같은 상태 조회 Intent와 다른 슬롯, 대상 기기 하나가 확인된 경우 한 번 조회한다.

\`서재 창문 어때\`처럼 Intent가 인식되지 않은 상태 질문은 노출된 기기 이름 또는 별칭과 정확히 일치하는 기기가 하나일 때 \`서재 창문 상태\`로 미리 확인한다. HA가 같은 기기 하나의 상태 조회로 인식하면 한 번 조회한다.

명시적인 장면 실행 문장에서도 장면 이름만 찾지 못하면 노출된 장면 이름·별칭을 같은 기준으로 비교한다. 같은 실행 Intent와 다른 슬롯, 장면 하나가 확인된 경우 한 번 실행한다.

## LLM 폴백

구성 화면의 **상세 디버그**를 켜면 Assist 디버그 응답의 `speech.plain.extra_data.smart_intent_agent.steps`에 원문 처리, 공백 후보, 유사도 후보와 HA 미리보기, 재시도 및 최종 경로가 순서대로 기록된다. 유사도 후보는 상위 세 개까지 표시한다. 상세 진단에는 발화, 기기명, 영역명과 엔티티 ID가 포함될 수 있다. 기본값은 꺼짐이며, 끄면 점수와 판정 사유 등 간단한 진단만 기록한다.

동작 공백 후보가 모호하면 상세 디버그의 `spacing_retry.conflicting_candidates`에 처음 충돌한 두 후보의 보정 문장, Intent, 템플릿과 슬롯이 기록된다.

설정 → 기기 및 서비스 → Korea Smart Intent Agent → 구성에서 폴백 대화 에이전트를 선택하거나 사용 안 함으로 되돌릴 수 있다. HA 기기 제어 설정과 관계없이 별도로 등록된 대화 에이전트를 선택할 수 있다. 초기값은 사용 안 함이다.

보정 및 재시도 후 로컬 처리가 실패하면 설정한 에이전트가 사용 가능한 경우 원문을 한 번 위임한다. 일부 대상의 제어가 이미 성공한 응답은 중복 실행을 막기 위해 위임하지 않는다. 에이전트가 없거나 호출에 예외가 발생하면 로컬 오류를 반환한다. 제어 기능이 켜진 에이전트는 위임된 기기 제어 명령을 실행할 수 있다. 클라우드 에이전트를 선택하면 위임된 문장은 해당 제공자에게 전달될 수 있다.

### 날씨 조회에서 LLM 우선 사용

통합 구성에서 LLM 에이전트를 선택하고 `LLM 우선 사용`과 `날씨 조회`를 켜면, `오늘 날씨 어때`와 같은 날씨 요청을 해당 에이전트에 먼저 보낸다. 이 기능을 사용할 Assist 파이프라인에서는 **명령을 로컬에서 우선 처리**를 끈다. 그래야 HA가 기본 날씨 Intent로 먼저 답하기 전에 Korea Smart Intent Agent가 요청을 받을 수 있다.

LLM 에이전트를 사용할 수 없거나 호출 오류 또는 빈 답변을 확인하면 기본 로컬 에이전트에 원문을 한 번 보낸다. 별도 시간 제한은 두지 않는다. Assist 디버그의 `llm_first`와 `llm_to_local_fallback`에서 경로와 사유를 확인할 수 있다. LLM이 도구 오류를 문장으로 답하면 일반 응답으로 처리될 수 있다.

## 지원

문제는 [GitHub Issues](https://github.com/plplaaa2/smart_intent_agent/issues)에 Home Assistant 버전과 재현 방법을 포함해 알려주세요. 공유하는 로그에서 토큰과 개인 정보는 제거해 주세요.

[Ko-fi에서 프로젝트 후원하기](https://ko-fi.com/plplaaa2)

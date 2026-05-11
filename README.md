# KICPA LLM Evaluation

한국공인회계사(KICPA) 1차 시험을 여러 LLM에게 풀게 하여 모델 성능을 비교하는 프로젝트.

> Inspired by [hehee9/2026-CSAT](https://github.com/hehee9/2026-CSAT) (2026 수능 LLM 풀이 결과)

## 평가 대상

- **시험**: KICPA 1차
- **과목**: 회계학 · 세법 · 경영학(재무관리 포함) · 경제원론 · 상법
- **모델**: Claude / GPT / Gemini 시리즈 (확장 가능)

## 시작하기

### 1. 환경 세팅

```bash
# 가상환경
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# 의존성 설치
pip install -r requirements.txt

# 환경변수
cp .env.example .env
# .env 파일을 열어서 API 키 입력
```

### 2. 설정 파일

```bash
cp config.example.json config.json
# 필요한 모델만 남기거나 추가
```

### 3. 문제 데이터 준비

`problems/` 폴더는 저작권 보호를 위해 git에 올라가지 않습니다. KICPA 기출문제는 [한국공인회계사회 공식 사이트](https://www.kicpa.or.kr/)에서 받아 OCR 후 다음 구조로 저장:

```
problems/
├── 회계학/
│   ├── 재무회계/
│   │   ├── 1.txt
│   │   └── ...
│   └── questions.json
└── ...
```

자세한 스키마는 [CLAUDE.md](./CLAUDE.md) 참고.

### 4. 실행

```bash
# 사용 가능한 모델 확인
python scripts/api_solver.py --list-models

# 특정 과목/영역 풀이
python scripts/api_solver.py --subject 회계학 --section 재무회계

# 채점
python scripts/score.py --all

# 차트 생성
python scripts/generate_charts.py
```

## 프로젝트 구조

```
kicpa-llm-eval/
├── problems/              # 문제 데이터 (gitignored)
├── scripts/
│   ├── api_solver.py      # LLM API 호출
│   ├── score.py           # 채점
│   └── generate_charts.py # 시각화
├── results/               # 모델별 응답 결과
├── images/                # 생성된 차트
├── web/                   # 대시보드 (GitHub Pages)
├── config.example.json
├── .env.example
└── CLAUDE.md              # Claude Code용 가이드
```

## 라이선스

- 코드: MIT
- 시험 문제: 한국공인회계사회(KICPA) 저작물 (이 repo는 문제 원본을 포함하지 않음)

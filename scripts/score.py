"""
@brief LLM 응답에서 답안을 추출하고 채점하는 스크립트

@usage
    python scripts/score.py --results results/Claude_Opus_4.5_회계학_재무회계.json
    python scripts/score.py --all
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, asdict
from pathlib import Path


# ============================================================================
# Answer extraction
# ============================================================================

# "정답: 3" / "Answer: ③" / "최종 답: 3" / "정답: **③**" (bold markdown 포함)
_MD_OPT = r"\*{0,2}\s*"  # optional markdown bold prefix
_FINAL_ANSWER_PATTERNS = [
    rf"정\s*답\s*[:：]\s*{_MD_OPT}([①-⑤1-5])",
    rf"최종\s*답\s*[:：]?\s*{_MD_OPT}([①-⑤1-5])",
    rf"Answer\s*[:：]\s*{_MD_OPT}([①-⑤1-5])",
    rf"답\s*[:：]\s*{_MD_OPT}([①-⑤1-5])",
]

# ㄱㄴㄷ 처리용
_LETTER_PATTERNS = [
    r"정\s*답\s*[:：]\s*([ㄱㄴㄷㄹㅁ,\s]+)",
]

_CIRCLED_TO_INT = {"①": 1, "②": 2, "③": 3, "④": 4, "⑤": 5}


def extract_answer(text: str, question_type: str = "multiple_choice") -> int | list[int] | None:
    """
    @brief LLM 응답에서 정답을 추출
    @param text 모델의 raw 응답 텍스트
    @param question_type "multiple_choice" 또는 "multiple_select"
    @return 추출된 정답 (실패 시 None)
    """
    if not text:
        return None

    # 1) "정답: X" 형식 우선 검사 (마지막 매치 사용)
    for pat in _FINAL_ANSWER_PATTERNS:
        matches = re.findall(pat, text)
        if matches:
            last = matches[-1]
            if last in _CIRCLED_TO_INT:
                return _CIRCLED_TO_INT[last]
            if last.isdigit():
                return int(last)
            return None

    # 2) 마지막 줄에서 단독 숫자/원숫자 탐색
    lines = [ln.strip() for ln in text.strip().split("\n") if ln.strip()]
    for line in reversed(lines[-5:]):  # 마지막 5줄만
        m = re.search(r"(?:^|[\s>])([①-⑤])(?:$|[\s.])", line)
        if m:
            return _CIRCLED_TO_INT[m.group(1)]
        m = re.search(r"(?:^|[\s>])([1-5])(?:$|[\s.])", line)
        if m:
            return int(m.group(1))

    return None


# ============================================================================
# Scoring
# ============================================================================

@dataclass
class QuestionResult:
    """@brief 문제 하나에 대한 채점 결과"""
    number: int
    correct_answer: int | list[int]
    extracted_answer: int | list[int] | None
    is_correct: bool
    points: float
    earned: float


@dataclass
class ScoreReport:
    """@brief 전체 채점 리포트"""
    model: str
    subject: str
    section: str
    total_questions: int
    correct_count: int
    total_points: float
    earned_points: float
    accuracy: float  # 0~1
    cost_usd: float
    total_input_tokens: int
    total_output_tokens: int
    per_question: list[QuestionResult]


def score_results(
    results_path: Path,
    questions_meta_path: Path,
) -> ScoreReport:
    """
    @brief 결과 JSON과 문제 메타 JSON을 비교하여 채점
    """
    with open(results_path, encoding="utf-8") as f:
        results = json.load(f)
    with open(questions_meta_path, encoding="utf-8") as f:
        meta = json.load(f)

    # 문항번호 → 메타 매핑
    section = results["section"]
    meta_by_num = {
        q["number"]: q
        for q in meta["questions"]
        if q.get("section") == section or section == "전체"
    }

    per_q: list[QuestionResult] = []
    correct_count = 0
    total_points = 0.0
    earned_points = 0.0
    cost_usd = 0.0
    total_in_tok = 0
    total_out_tok = 0

    for resp in results["responses"]:
        q_meta = meta_by_num.get(resp["question_number"])
        if not q_meta:
            continue

        correct = q_meta["correct_answer"]
        points = float(q_meta.get("points", 2.5))
        total_points += points

        cost_usd += resp.get("cost_usd", 0.0)
        total_in_tok += resp.get("input_tokens", 0)
        total_out_tok += resp.get("output_tokens", 0)

        if not resp.get("success"):
            per_q.append(QuestionResult(
                number=resp["question_number"],
                correct_answer=correct,
                extracted_answer=None,
                is_correct=False,
                points=points,
                earned=0.0,
            ))
            continue

        extracted = extract_answer(
            resp.get("raw_response", ""),
            q_meta.get("type", "multiple_choice"),
        )
        is_correct = (extracted == correct)
        earned = points if is_correct else 0.0
        if is_correct:
            correct_count += 1
            earned_points += earned

        per_q.append(QuestionResult(
            number=resp["question_number"],
            correct_answer=correct,
            extracted_answer=extracted,
            is_correct=is_correct,
            points=points,
            earned=earned,
        ))

    return ScoreReport(
        model=results["model"],
        subject=results["subject"],
        section=section,
        total_questions=len(per_q),
        correct_count=correct_count,
        total_points=total_points,
        earned_points=earned_points,
        accuracy=correct_count / len(per_q) if per_q else 0.0,
        cost_usd=cost_usd,
        total_input_tokens=total_in_tok,
        total_output_tokens=total_out_tok,
        per_question=per_q,
    )


# ============================================================================
# CLI
# ============================================================================

def main():
    parser = argparse.ArgumentParser(description="KICPA Scoring")
    parser.add_argument("--results", help="단일 결과 JSON 경로")
    parser.add_argument("--results-dir", default="results", help="결과 폴더")
    parser.add_argument("--problems", default="problems", help="문제 폴더")
    parser.add_argument("--all", action="store_true", help="모든 결과 일괄 채점")
    parser.add_argument("--output", default="all_results.json", help="통합 결과 저장 경로")
    args = parser.parse_args()

    problems_dir = Path(args.problems)
    reports: list[ScoreReport] = []

    if args.all:
        results_dir = Path(args.results_dir)
        for rp in results_dir.glob("*.json"):
            with open(rp, encoding="utf-8") as f:
                meta = json.load(f)
            subject = meta["subject"]
            qmeta = problems_dir / subject / "questions.json"
            if not qmeta.exists():
                print(f"⚠️  메타 없음: {qmeta}")
                continue
            report = score_results(rp, qmeta)
            reports.append(report)
            _print_report(report)
    elif args.results:
        rp = Path(args.results)
        with open(rp, encoding="utf-8") as f:
            meta = json.load(f)
        subject = meta["subject"]
        report = score_results(rp, problems_dir / subject / "questions.json")
        reports.append(report)
        _print_report(report)
    else:
        parser.error("--results 또는 --all 중 하나는 필요합니다.")

    # 통합 결과 저장
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(
            [asdict(r) for r in reports],
            f,
            ensure_ascii=False,
            indent=2,
        )
    print(f"\n💾 통합 결과: {args.output}")


def _print_report(r: ScoreReport) -> None:
    pct = r.accuracy * 100
    print(
        f"\n[{r.model}] {r.subject} - {r.section}: "
        f"{r.correct_count}/{r.total_questions} ({pct:.1f}%) "
        f"| {r.earned_points:.1f}/{r.total_points:.1f}점 "
        f"| ${r.cost_usd:.4f} "
        f"| tokens: {r.total_input_tokens:,}in/{r.total_output_tokens:,}out"
    )


if __name__ == "__main__":
    main()

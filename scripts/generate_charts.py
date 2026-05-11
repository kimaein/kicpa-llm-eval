"""
@brief 채점 결과(all_results.json)를 바탕으로 차트를 생성

@usage
    python scripts/generate_charts.py
    python scripts/generate_charts.py --subjects 회계학
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
import numpy as np


# ============================================================================
# Font setup (Korean)
# ============================================================================

def _setup_korean_font() -> None:
    """@brief 시스템에 따라 한글 폰트 설정"""
    candidates = ["Malgun Gothic", "AppleGothic", "NanumGothic", "Pretendard"]
    available = {f.name for f in fm.fontManager.ttflist}
    for name in candidates:
        if name in available:
            plt.rcParams["font.family"] = name
            break
    plt.rcParams["axes.unicode_minus"] = False


# ============================================================================
# Chart generators
# ============================================================================

def chart_subject_summary(
    results: list[dict],
    subject: str,
    output_dir: Path,
) -> None:
    """
    @brief 특정 과목의 모델별 총점 비교 차트
    """
    subject_results = [r for r in results if r["subject"] == subject]
    if not subject_results:
        return

    # 모델별로 모든 영역 합산
    by_model: dict[str, float] = defaultdict(float)
    by_model_total: dict[str, float] = defaultdict(float)
    for r in subject_results:
        by_model[r["model"]] += r["earned_points"]
        by_model_total[r["model"]] += r["total_points"]

    models = sorted(by_model.keys(), key=lambda m: by_model[m], reverse=True)
    scores = [by_model[m] for m in models]
    totals = [by_model_total[m] for m in models]

    fig, ax = plt.subplots(figsize=(max(8, len(models) * 0.8), 6))
    bars = ax.bar(models, scores, color="#4C72B0")

    # 만점인 경우 빨간색 강조
    for bar, score, total in zip(bars, scores, totals):
        if total > 0 and score == total:
            bar.set_color("#C44E52")
        ax.text(bar.get_x() + bar.get_width() / 2, score,
                f"{score:.1f}", ha="center", va="bottom", fontsize=9)

    ax.set_title(f"{subject} - 모델별 점수", fontsize=14, fontweight="bold")
    ax.set_ylabel("점수")
    if totals:
        ax.set_ylim(0, max(totals) * 1.15)
    plt.xticks(rotation=45, ha="right")
    plt.tight_layout()

    out = output_dir / f"{subject}_score.png"
    plt.savefig(out, dpi=120)
    plt.close()
    print(f"  ✅ {out}")


def chart_section_breakdown(
    results: list[dict],
    subject: str,
    output_dir: Path,
) -> None:
    """
    @brief 과목 내 영역별 정답률 비교 (stacked or grouped bar)
    """
    subject_results = [r for r in results if r["subject"] == subject]
    if not subject_results:
        return

    sections = sorted({r["section"] for r in subject_results})
    models = sorted({r["model"] for r in subject_results})

    # model × section 정답률 매트릭스
    matrix = np.zeros((len(models), len(sections)))
    for r in subject_results:
        i = models.index(r["model"])
        j = sections.index(r["section"])
        matrix[i, j] = r["accuracy"] * 100

    fig, ax = plt.subplots(figsize=(max(10, len(models) * 1.2), 6))
    x = np.arange(len(models))
    width = 0.8 / len(sections)
    for j, sec in enumerate(sections):
        ax.bar(x + j * width, matrix[:, j], width, label=sec)

    ax.set_title(f"{subject} - 영역별 정답률 (%)", fontsize=14, fontweight="bold")
    ax.set_xticks(x + width * (len(sections) - 1) / 2)
    ax.set_xticklabels(models, rotation=45, ha="right")
    ax.set_ylabel("정답률 (%)")
    ax.set_ylim(0, 105)
    ax.legend(loc="upper right", fontsize=9)
    plt.tight_layout()

    out = output_dir / f"{subject}_breakdown.png"
    plt.savefig(out, dpi=120)
    plt.close()
    print(f"  ✅ {out}")


def chart_overall_total(results: list[dict], output_dir: Path) -> None:
    """
    @brief 전 과목 종합 총점 차트
    """
    by_model: dict[str, float] = defaultdict(float)
    by_model_total: dict[str, float] = defaultdict(float)
    for r in results:
        by_model[r["model"]] += r["earned_points"]
        by_model_total[r["model"]] += r["total_points"]

    if not by_model:
        return

    models = sorted(by_model.keys(), key=lambda m: by_model[m], reverse=True)
    scores = [by_model[m] for m in models]

    fig, ax = plt.subplots(figsize=(max(10, len(models) * 0.9), 7))
    bars = ax.bar(models, scores, color="#55A868")
    for bar, score in zip(bars, scores):
        ax.text(bar.get_x() + bar.get_width() / 2, score,
                f"{score:.1f}", ha="center", va="bottom", fontsize=9)

    ax.set_title("KICPA 1차 종합 - 모델별 총점", fontsize=15, fontweight="bold")
    ax.set_ylabel("총점 (500점 만점)")
    ax.set_ylim(0, 500)
    plt.xticks(rotation=45, ha="right")
    plt.tight_layout()

    out = output_dir / "overall_total.png"
    plt.savefig(out, dpi=120)
    plt.close()
    print(f"  ✅ {out}")


def chart_cost_performance(results: list[dict], output_dir: Path) -> None:
    """
    @brief 비용 대비 성능 산점도 (x=총비용 USD, y=정답률%)
    """
    by_model_cost: dict[str, float] = defaultdict(float)
    by_model_correct: dict[str, int] = defaultdict(int)
    by_model_total: dict[str, int] = defaultdict(int)
    for r in results:
        by_model_cost[r["model"]] += r.get("cost_usd", 0.0)
        by_model_correct[r["model"]] += r["correct_count"]
        by_model_total[r["model"]] += r["total_questions"]

    if not by_model_cost:
        return

    models = list(by_model_cost.keys())
    costs = [by_model_cost[m] for m in models]
    accuracies = [
        100 * by_model_correct[m] / by_model_total[m] if by_model_total[m] else 0
        for m in models
    ]

    fig, ax = plt.subplots(figsize=(10, 7))
    colors = plt.cm.tab10(np.linspace(0, 1, len(models)))
    for i, (m, c, a) in enumerate(zip(models, costs, accuracies)):
        ax.scatter(c, a, color=colors[i], s=120, zorder=3)
        ax.annotate(m, (c, a), textcoords="offset points", xytext=(6, 4), fontsize=8)

    ax.set_title("비용 대비 성능 (Cost vs Accuracy)", fontsize=14, fontweight="bold")
    ax.set_xlabel("총 비용 (USD)")
    ax.set_ylabel("전체 정답률 (%)")
    ax.set_ylim(0, 105)
    ax.grid(True, alpha=0.3)
    plt.tight_layout()

    out = output_dir / "cost_performance.png"
    plt.savefig(out, dpi=120)
    plt.close()
    print(f"  ✅ {out}")


def chart_token_usage(results: list[dict], output_dir: Path) -> None:
    """
    @brief 모델별 토큰 사용량 (input/output stacked bar)
    """
    by_model_in: dict[str, int] = defaultdict(int)
    by_model_out: dict[str, int] = defaultdict(int)
    for r in results:
        by_model_in[r["model"]] += r.get("total_input_tokens", 0)
        by_model_out[r["model"]] += r.get("total_output_tokens", 0)

    if not by_model_in:
        return

    models = sorted(by_model_in.keys(), key=lambda m: by_model_in[m] + by_model_out[m], reverse=True)
    ins = np.array([by_model_in[m] for m in models])
    outs = np.array([by_model_out[m] for m in models])

    fig, ax = plt.subplots(figsize=(max(10, len(models) * 0.9), 6))
    ax.bar(models, ins / 1000, label="Input", color="#4C72B0")
    ax.bar(models, outs / 1000, bottom=ins / 1000, label="Output", color="#DD8452")

    ax.set_title("모델별 토큰 사용량", fontsize=14, fontweight="bold")
    ax.set_ylabel("토큰 수 (K)")
    ax.legend()
    plt.xticks(rotation=45, ha="right")
    plt.tight_layout()

    out = output_dir / "token_usage.png"
    plt.savefig(out, dpi=120)
    plt.close()
    print(f"  ✅ {out}")


def chart_correct_heatmap(results: list[dict], subject: str, output_dir: Path) -> None:
    """
    @brief 문제별 × 모델별 정오표 히트맵
    """
    subject_results = [r for r in results if r["subject"] == subject]
    if not subject_results:
        return

    models = sorted({r["model"] for r in subject_results})
    # 문항번호 수집
    all_questions: set[int] = set()
    model_q_correct: dict[str, dict[int, bool]] = {m: {} for m in models}
    for r in subject_results:
        for pq in r.get("per_question", []):
            n = pq["number"]
            all_questions.add(n)
            model_q_correct[r["model"]][n] = pq["is_correct"]

    if not all_questions:
        return

    q_nums = sorted(all_questions)
    matrix = np.full((len(models), len(q_nums)), np.nan)
    for i, m in enumerate(models):
        for j, n in enumerate(q_nums):
            v = model_q_correct[m].get(n)
            if v is not None:
                matrix[i, j] = 1.0 if v else 0.0

    fig, ax = plt.subplots(figsize=(max(12, len(q_nums) * 0.35), max(4, len(models) * 0.5 + 1)))
    im = ax.imshow(matrix, aspect="auto", cmap="RdYlGn", vmin=0, vmax=1)

    ax.set_xticks(range(len(q_nums)))
    ax.set_xticklabels([str(n) for n in q_nums], fontsize=7)
    ax.set_yticks(range(len(models)))
    ax.set_yticklabels(models, fontsize=8)
    ax.set_title(f"{subject} - 문제별 정오표 (초록=정답, 빨강=오답)", fontsize=12, fontweight="bold")
    ax.set_xlabel("문항 번호")
    plt.colorbar(im, ax=ax, fraction=0.02, pad=0.02)
    plt.tight_layout()

    out = output_dir / f"{subject}_heatmap.png"
    plt.savefig(out, dpi=120)
    plt.close()
    print(f"  ✅ {out}")


# ============================================================================
# Main
# ============================================================================

def main():
    parser = argparse.ArgumentParser(description="KICPA Chart Generator")
    parser.add_argument("--results", default="all_results.json")
    parser.add_argument("--output", default="images")
    parser.add_argument("--subjects", nargs="*", help="특정 과목만 (생략 시 전체)")
    args = parser.parse_args()

    _setup_korean_font()

    results_path = Path(args.results)
    if not results_path.exists():
        print(f"❌ 결과 파일 없음: {results_path}")
        print("   먼저 `python scripts/score.py --all` 실행하세요.")
        return

    with open(results_path, encoding="utf-8") as f:
        results = json.load(f)

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    subjects = args.subjects or sorted({r["subject"] for r in results})

    print("📊 차트 생성 중...")
    for subj in subjects:
        print(f"\n[{subj}]")
        chart_subject_summary(results, subj, output_dir)
        chart_section_breakdown(results, subj, output_dir)
        chart_correct_heatmap(results, subj, output_dir)

    print("\n[전체 종합]")
    chart_overall_total(results, output_dir)
    chart_cost_performance(results, output_dir)
    chart_token_usage(results, output_dir)

    print(f"\n✅ 완료. 출력: {output_dir}/")


if __name__ == "__main__":
    main()

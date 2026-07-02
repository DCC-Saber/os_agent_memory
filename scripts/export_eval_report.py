from __future__ import annotations

import argparse
import csv
import html
import json
import sys
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evaluation.conflict_eval import ConflictEvaluator
from evaluation.forgetting_eval import ForgettingEvaluator
from evaluation.latency_eval import LatencyEvaluator
from evaluation.preference_eval import PreferenceEvaluator
from evaluation.retrieval_eval import RetrievalEvaluator


DEFAULT_CASES = REPO_ROOT / "tests" / "fixtures" / "evaluation_cases.json"
DEFAULT_OUT = REPO_ROOT / "eval_reports" / "evaluation_cases"


def main() -> int:
    parser = argparse.ArgumentParser(description="Export visual reports for memory evaluation cases.")
    parser.add_argument("--cases", default=str(DEFAULT_CASES), help="Path to evaluation_cases.json")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="Output path prefix or directory")
    args = parser.parse_args()

    cases_path = Path(args.cases)
    out_base = _output_base(Path(args.out))
    out_base.parent.mkdir(parents=True, exist_ok=True)

    rows = evaluate_cases(cases_path)
    summary = summarize(rows)

    json_path = out_base.with_suffix(".json")
    csv_path = out_base.with_suffix(".csv")
    md_path = out_base.with_suffix(".md")
    html_path = out_base.with_suffix(".html")

    json_path.write_text(
        json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    write_csv(csv_path, rows)
    md_path.write_text(render_markdown(summary, rows), encoding="utf-8")
    html_path.write_text(render_html(summary, rows), encoding="utf-8")

    print(f"summary: {summary['passed']}/{summary['total']} PASS, avg_score={summary['average_score']:.4f}")
    print(f"json: {json_path}")
    print(f"csv: {csv_path}")
    print(f"markdown: {md_path}")
    print(f"html: {html_path}")
    return 0 if summary["failed"] == 0 else 1


def evaluate_cases(cases_path: Path) -> list[dict[str, Any]]:
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []
    for case in cases:
        result = evaluate_case(case)
        expected = expected_range(case)
        passed = in_expected_range(result.score, case)
        rows.append(
            {
                "id": case["id"],
                "kind": case["kind"],
                "score": round(result.score, 6),
                "expected": expected,
                "verdict": "PASS" if passed else "FAIL",
                "details": compact_details(result.details),
            }
        )
    return rows


def evaluate_case(case: dict[str, Any]):
    kind = case["kind"]
    if kind == "preference":
        return PreferenceEvaluator().evaluate(extracted=case["predicted"], golden=case["gold"])
    if kind == "preference_empty_success":
        return PreferenceEvaluator(empty_gold_is_success=True).evaluate(
            extracted=case["predicted"],
            golden=case["gold"],
        )
    if kind == "retrieval":
        return RetrievalEvaluator().evaluate(
            query=case["query"],
            retrieved_results=case["retrieved"],
            relevant_results=case["relevant"],
        )
    if kind == "conflict":
        return ConflictEvaluator().evaluate(
            gold_conflicts=case["gold"],
            predicted_conflicts=case["predicted"],
        )
    if kind == "forgetting":
        return ForgettingEvaluator().evaluate(
            expected_forget_memories=case["expected_forget"],
            expected_retain_memories=case["expected_retain"],
            forget_result=case["forget_result"],
            retrieved_after_forget=case["retrieved_after_forget"],
        )
    if kind == "latency":
        return LatencyEvaluator(
            target_p95_ms=case["target_p95_ms"],
            target_p99_ms=case["target_p99_ms"],
        ).evaluate(case["latencies_ms"])
    raise ValueError(f"Unknown case kind: {kind}")


def expected_range(case: dict[str, Any]) -> str:
    parts = []
    if "min_score" in case:
        parts.append(f">= {case['min_score']}")
    if "max_score" in case:
        parts.append(f"<= {case['max_score']}")
    return " and ".join(parts) or "0.0..1.0"


def in_expected_range(score: float, case: dict[str, Any]) -> bool:
    if "min_score" in case and score + 1e-9 < case["min_score"]:
        return False
    if "max_score" in case and score > case["max_score"] + 1e-9:
        return False
    return 0.0 <= score <= 1.0


def compact_details(details: dict[str, Any]) -> dict[str, Any]:
    preferred_keys = (
        "precision",
        "recall",
        "f1",
        "recall_at_1",
        "recall_at_3",
        "precision_at_1",
        "mrr",
        "ndcg",
        "forget_success_rate",
        "false_delete_rate",
        "leakage_rate",
        "p95",
        "p99",
        "sample_confidence",
        "sla_score",
    )
    return {key: _round_value(details[key]) for key in preferred_keys if key in details}


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    passed = sum(1 for row in rows if row["verdict"] == "PASS")
    by_kind: dict[str, dict[str, Any]] = {}
    for row in rows:
        bucket = by_kind.setdefault(row["kind"], {"count": 0, "total_score": 0.0})
        bucket["count"] += 1
        bucket["total_score"] += row["score"]
    for bucket in by_kind.values():
        bucket["average_score"] = round(bucket["total_score"] / bucket["count"], 6)
        del bucket["total_score"]
    return {
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "average_score": round(sum(row["score"] for row in rows) / total, 6) if total else 0.0,
        "by_kind": by_kind,
    }


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["id", "kind", "score", "expected", "verdict", "details"])
        writer.writeheader()
        for row in rows:
            writer.writerow({**row, "details": json.dumps(row["details"], ensure_ascii=False)})


def render_markdown(summary: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    lines = [
        "# Memory Evaluation Visual Report",
        "",
        f"- Total cases: {summary['total']}",
        f"- Passed: {summary['passed']}",
        f"- Failed: {summary['failed']}",
        f"- Average score: {summary['average_score']:.4f}",
        "",
        "| Case | Kind | Score | Visual | Expected | Verdict | Key details |",
        "|---|---:|---:|---|---|---:|---|",
    ]
    for row in rows:
        lines.append(
            "| {id} | {kind} | {score:.4f} | {bar} | {expected} | {verdict} | {details} |".format(
                id=row["id"],
                kind=row["kind"],
                score=row["score"],
                bar=markdown_bar(row["score"]),
                expected=row["expected"],
                verdict=row["verdict"],
                details=json.dumps(row["details"], ensure_ascii=False),
            )
        )
    lines.append("")
    return "\n".join(lines)


def render_html(summary: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    row_html = "\n".join(render_html_row(row) for row in rows)
    kind_cards = "\n".join(
        f"<div class='card'><b>{html.escape(kind)}</b><span>{data['count']} cases</span>"
        f"<div class='score'>{data['average_score']:.4f}</div></div>"
        for kind, data in sorted(summary["by_kind"].items())
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Memory Evaluation Report</title>
  <style>
    body {{ font-family: Segoe UI, Arial, sans-serif; margin: 24px; color: #1f2937; background: #f8fafc; }}
    h1 {{ margin: 0 0 16px; }}
    .summary {{ display: grid; grid-template-columns: repeat(4, minmax(120px, 1fr)); gap: 12px; margin-bottom: 18px; }}
    .card {{ background: #fff; border: 1px solid #d8dee8; border-radius: 6px; padding: 12px; }}
    .card span {{ display: block; color: #64748b; font-size: 12px; margin-top: 4px; }}
    .score {{ font-size: 24px; font-weight: 700; margin-top: 8px; }}
    table {{ width: 100%; border-collapse: collapse; background: #fff; border: 1px solid #d8dee8; }}
    th, td {{ text-align: left; padding: 10px; border-bottom: 1px solid #e5e7eb; vertical-align: top; }}
    th {{ background: #eef2f7; font-size: 13px; }}
    .bar {{ width: 180px; height: 14px; background: #e5e7eb; border-radius: 3px; overflow: hidden; }}
    .fill {{ height: 100%; }}
    .good {{ background: #15803d; }}
    .mid {{ background: #ca8a04; }}
    .bad {{ background: #dc2626; }}
    .pass {{ color: #15803d; font-weight: 700; }}
    .fail {{ color: #dc2626; font-weight: 700; }}
    code {{ white-space: pre-wrap; font-size: 12px; }}
  </style>
</head>
<body>
  <h1>Memory Evaluation Report</h1>
  <div class="summary">
    <div class="card"><b>Total</b><div class="score">{summary['total']}</div></div>
    <div class="card"><b>Passed</b><div class="score">{summary['passed']}</div></div>
    <div class="card"><b>Failed</b><div class="score">{summary['failed']}</div></div>
    <div class="card"><b>Average Score</b><div class="score">{summary['average_score']:.4f}</div></div>
  </div>
  <div class="summary">{kind_cards}</div>
  <table>
    <thead><tr><th>Case</th><th>Kind</th><th>Score</th><th>Visual</th><th>Expected</th><th>Verdict</th><th>Details</th></tr></thead>
    <tbody>{row_html}</tbody>
  </table>
</body>
</html>
"""


def render_html_row(row: dict[str, Any]) -> str:
    score = float(row["score"])
    fill_class = "good" if score >= 0.8 else "mid" if score >= 0.4 else "bad"
    verdict_class = "pass" if row["verdict"] == "PASS" else "fail"
    width = max(0.0, min(100.0, score * 100.0))
    return (
        "<tr>"
        f"<td>{html.escape(row['id'])}</td>"
        f"<td>{html.escape(row['kind'])}</td>"
        f"<td>{score:.4f}</td>"
        f"<td><div class='bar'><div class='fill {fill_class}' style='width:{width:.1f}%'></div></div></td>"
        f"<td>{html.escape(row['expected'])}</td>"
        f"<td class='{verdict_class}'>{row['verdict']}</td>"
        f"<td><code>{html.escape(json.dumps(row['details'], ensure_ascii=False))}</code></td>"
        "</tr>"
    )


def markdown_bar(score: float, width: int = 12) -> str:
    filled = round(max(0.0, min(1.0, score)) * width)
    return "[" + "#" * filled + "." * (width - filled) + "]"


def _round_value(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 6)
    return value


def _output_base(path: Path) -> Path:
    if path.suffix:
        return path.with_suffix("")
    return path


if __name__ == "__main__":
    raise SystemExit(main())

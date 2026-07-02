from __future__ import annotations

import json
from typing import Any, Callable, Optional, Union

from evaluation.conflict_eval import ConflictEvaluator
from evaluation.latency_eval import LatencyEvaluator
from evaluation.memory_score import MemoryScore, RubricScore
from evaluation.memory_task import MemoryRubric, MemoryTask
from evaluation.preference_eval import EvaluationResult, PreferenceEvaluator
from evaluation.redaction import redact_for_judge
from evaluation.retrieval_eval import RetrievalEvaluator


DEFAULT_METRIC_WEIGHTS = {
    "preference": 0.30,
    "retrieval": 0.30,
    "conflict": 0.25,
    "latency": 0.15,
}


class MemoryJudge:
    """VitaBench-style trajectory + rubric + LLM judge for memory evaluation."""

    def __init__(
        self,
        llm_judge: Optional[Callable[[str], Union[dict[str, Any], str]]] = None,
        metric_weight: float = 0.70,
        rubric_weight: float = 0.30,
        metric_weights: Optional[dict[str, float]] = None,
        empty_gold_is_success: bool = False,
        redactor: Optional[Callable[[Any], Any]] = redact_for_judge,
    ) -> None:
        self.llm_judge = llm_judge
        self.metric_weight = metric_weight
        self.rubric_weight = rubric_weight
        self.metric_weights = self._normalize_weights(metric_weights or DEFAULT_METRIC_WEIGHTS)
        self.empty_gold_is_success = empty_gold_is_success
        self.redactor = redactor

    def evaluate(self, memory_task: MemoryTask, memory_run: Any) -> MemoryScore:
        failure = self._early_failure_check(memory_task, memory_run)
        if failure is not None:
            return MemoryScore(
                overall_score=0.0,
                breakdown={"failed": True, "reason": failure},
                judge_details={
                    "task_id": getattr(memory_task, "task_id", None),
                    "run_id": getattr(memory_run, "run_id", None),
                },
            )

        metric_results = self._evaluate_rule_metrics(memory_run)
        metric_scores = {
            name: result.score
            for name, result in metric_results.items()
        }
        rubric_scores = self._evaluate_rubrics(memory_task, memory_run, metric_scores)
        overall_score, module_scores, breakdown = self._aggregate(metric_scores, rubric_scores)

        return MemoryScore(
            overall_score=overall_score,
            preference_score=module_scores.get("preference", 0.0),
            retrieval_score=module_scores.get("retrieval", 0.0),
            conflict_score=module_scores.get("conflict", 0.0),
            latency_score=module_scores.get("latency", 0.0),
            metric_scores=metric_scores,
            rubric_scores=rubric_scores,
            judge_details={
                "task_id": memory_task.task_id,
                "run_id": getattr(memory_run, "run_id", ""),
                "metric_details": {
                    name: result.as_dict()
                    for name, result in metric_results.items()
                },
            },
            breakdown=breakdown,
        )

    def evaluate_memory_run(self, task: MemoryTask, run: Any) -> MemoryScore:
        return self.evaluate(task, run)

    def _early_failure_check(self, task: MemoryTask, run: Any) -> Optional[str]:
        if task.task_id != getattr(run, "task_id", None):
            return f"task_id mismatch: task={task.task_id}, run={getattr(run, 'task_id', None)}"
        if getattr(run, "status", "completed") not in {"completed", "success", "ok"}:
            return f"run status is not successful: {getattr(run, 'status', None)}"
        if getattr(run, "error", None):
            return f"run error: {getattr(run, 'error')}"

        trajectories = [
            getattr(run, "preference_trajectory", None),
            getattr(run, "retrieval_trajectory", None),
            getattr(run, "conflict_trajectory", None),
        ]
        if not any(trajectory is not None for trajectory in trajectories):
            return "missing trajectory: no preference/retrieval/conflict trajectory was provided"

        has_events = bool(getattr(run, "latency_events", []))
        for trajectory in trajectories:
            if trajectory is None:
                continue
            if hasattr(trajectory, "is_empty"):
                has_events = has_events or not trajectory.is_empty()
            else:
                has_events = has_events or bool(_trajectory_to_dict(trajectory))
        if not has_events:
            return "empty events: MemoryRun contains no evaluable trajectory data"
        return None

    def _evaluate_rule_metrics(self, run: Any) -> dict[str, EvaluationResult]:
        results: dict[str, EvaluationResult] = {}

        preference_trajectory = getattr(run, "preference_trajectory", None)
        if preference_trajectory is not None:
            results["preference"] = PreferenceEvaluator(
                empty_gold_is_success=self.empty_gold_is_success
            ).evaluate(
                gold_preferences=getattr(preference_trajectory, "gold_preferences", []),
                predicted_preferences=getattr(preference_trajectory, "predicted_preferences", []),
            )

        retrieval_trajectory = getattr(run, "retrieval_trajectory", None)
        if retrieval_trajectory is not None:
            results["retrieval"] = RetrievalEvaluator().evaluate(
                query=getattr(retrieval_trajectory, "query", ""),
                retrieved_results=getattr(retrieval_trajectory, "retrieved_results", []),
                relevant_results=getattr(retrieval_trajectory, "relevant_results", []),
            )

        conflict_trajectory = getattr(run, "conflict_trajectory", None)
        if conflict_trajectory is not None:
            results["conflict"] = ConflictEvaluator(
                empty_gold_is_success=self.empty_gold_is_success
            ).evaluate(
                gold_conflicts=getattr(conflict_trajectory, "gold_conflicts", []),
                predicted_conflicts=getattr(conflict_trajectory, "predicted_conflicts", []),
            )

        latency_events = getattr(run, "latency_events", [])
        if latency_events:
            results["latency"] = LatencyEvaluator().evaluate(latency_events)

        return results

    def _evaluate_rubrics(
        self,
        task: MemoryTask,
        run: Any,
        metric_scores: dict[str, float],
    ) -> dict[str, list[RubricScore]]:
        scores: dict[str, list[RubricScore]] = {}
        for rubric in task.rubrics:
            trajectory = _select_bound_trajectory(rubric, run)
            if rubric.judge_type == "llm":
                rubric_score = self._judge_with_llm(task, trajectory, rubric)
            else:
                rubric_score = self._judge_with_rule(rubric, metric_scores)
            scores.setdefault(rubric.target, []).append(rubric_score)
        return scores

    def _judge_with_rule(
        self,
        rubric: MemoryRubric,
        metric_scores: dict[str, float],
    ) -> RubricScore:
        score = metric_scores.get(rubric.target, 0.0)
        passed = score >= rubric.threshold
        return RubricScore(
            rubric_id=rubric.rubric_id,
            target=rubric.target,
            score=score,
            raw_score=score,
            weight=rubric.weight,
            segment_scores={
                segment.name: score
                for segment in rubric.segments
            },
            passed=passed,
            reason=(
                f"Rule rubric used {rubric.target} metric score "
                f"{score:.4f} with threshold {rubric.threshold:.4f}."
            ),
            judge_type="rule",
            evidence=[f"{rubric.target}_score={score:.4f}"],
        )

    def _judge_with_llm(
        self,
        task: MemoryTask,
        trajectory: Any,
        rubric: MemoryRubric,
    ) -> RubricScore:
        prompt = build_rubric_prompt(
            trajectory=trajectory,
            rubric=rubric,
            task_context=task,
            redactor=self.redactor,
        )
        if self.llm_judge is None:
            return RubricScore(
                rubric_id=rubric.rubric_id,
                target=rubric.target,
                score=0.0,
                raw_score=None,
                passed=False,
                reason="LLM judge was requested but no llm_judge callable was provided.",
                judge_type="llm",
                evidence=[],
            )

        try:
            data = self.llm_judge(prompt)
            if isinstance(data, str):
                data = json.loads(data)
            raw_score, explanation = _parse_llm_score(data, rubric.rubric_id)
            segment_scores = _parse_segment_scores(data)
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            return _failed_llm_rubric_score(
                rubric,
                f"LLM judge response could not be parsed: {exc}",
            )
        normalized_score = _normalize_llm_score(raw_score)
        return RubricScore(
            rubric_id=rubric.rubric_id,
            target=rubric.target,
            score=normalized_score,
            raw_score=raw_score,
            weight=rubric.weight,
            segment_scores=segment_scores,
            passed=normalized_score >= rubric.threshold,
            reason=explanation,
            judge_type="llm",
            evidence=_parse_evidence(data),
        )

    def _aggregate(
        self,
        metric_scores: dict[str, float],
        rubric_scores: dict[str, list[RubricScore]],
    ) -> tuple[float, dict[str, float], dict[str, Any]]:
        metric_component = self._weighted_metric_component(metric_scores)
        rubric_component = self._weighted_rubric_component(rubric_scores)
        has_rubrics = any(rubric_scores.values())
        effective_metric_weight = self.metric_weight
        effective_rubric_weight = self.rubric_weight if has_rubrics else 0.0
        total_weight = effective_metric_weight + effective_rubric_weight
        overall = 0.0
        if total_weight > 0:
            overall = (
                effective_metric_weight * metric_component
                + effective_rubric_weight * rubric_component
            ) / total_weight

        module_scores = self._module_scores(metric_scores, rubric_scores)
        expected_metric_names = set(self.metric_weights)
        present_metric_names = set(metric_scores)
        missing_metric_names = sorted(expected_metric_names - present_metric_names)
        breakdown = {
            "metric_weight": self.metric_weight,
            "rubric_weight": self.rubric_weight,
            "effective_metric_weight": effective_metric_weight,
            "effective_rubric_weight": effective_rubric_weight,
            "metric_component": metric_component,
            "rubric_component": rubric_component,
            "metric_weights": self.metric_weights,
            "present_metric_names": sorted(present_metric_names),
            "missing_metric_names": missing_metric_names,
            "metric_coverage": (
                len(present_metric_names & expected_metric_names) / len(expected_metric_names)
                if expected_metric_names
                else 0.0
            ),
            "module_scores": module_scores,
        }
        return overall, module_scores, breakdown

    def _weighted_metric_component(self, metric_scores: dict[str, float]) -> float:
        total = 0.0
        used_weight = 0.0
        for name, weight in self.metric_weights.items():
            total += metric_scores.get(name, 0.0) * weight
            used_weight += weight
        return total / used_weight if used_weight else 0.0

    def _module_scores(
        self,
        metric_scores: dict[str, float],
        rubric_scores: dict[str, list[RubricScore]],
    ) -> dict[str, float]:
        modules = set(DEFAULT_METRIC_WEIGHTS) | set(metric_scores) | set(rubric_scores)
        module_scores: dict[str, float] = {}
        for module in modules:
            metric_score = metric_scores.get(module, 0.0)
            module_rubrics = rubric_scores.get(module, [])
            if module_rubrics:
                rubric_score = _weighted_average_rubrics(module_rubrics)
                total_weight = self.metric_weight + self.rubric_weight
                module_scores[module] = (
                    self.metric_weight * metric_score + self.rubric_weight * rubric_score
                ) / total_weight if total_weight else 0.0
            else:
                module_scores[module] = metric_score
        return module_scores

    @staticmethod
    def _weighted_rubric_component(rubric_scores: dict[str, list[RubricScore]]) -> float:
        flat_scores = [
            score
            for scores in rubric_scores.values()
            for score in scores
        ]
        return _weighted_average_rubrics(flat_scores)

    @staticmethod
    def _normalize_weights(weights: dict[str, float]) -> dict[str, float]:
        total = sum(float(value) for value in weights.values())
        if total <= 0:
            return DEFAULT_METRIC_WEIGHTS.copy()
        return {
            name: float(value) / total
            for name, value in weights.items()
        }


def evaluate_memory_run(task: MemoryTask, run: Any, **kwargs: Any) -> MemoryScore:
    return MemoryJudge(**kwargs).evaluate(task, run)


def build_rubric_prompt(
    trajectory: Any,
    rubric: MemoryRubric,
    task_context: Optional[MemoryTask] = None,
    redactor: Optional[Callable[[Any], Any]] = redact_for_judge,
) -> str:
    task_payload = task_context.as_dict() if hasattr(task_context, "as_dict") else task_context
    trajectory_payload = _trajectory_to_dict(trajectory)
    if redactor is not None:
        task_payload = redactor(task_payload)
        trajectory_payload = redactor(trajectory_payload)
    return (
        "You are a strict Memory Agent evaluation judge.\n"
        "Evaluate the provided memory trajectory using the rubric.\n"
        "Use only the provided task context, trajectory, and rubric. Do not invent facts.\n"
        "Return valid JSON only.\n\n"
        "# Task Context\n"
        f"{json.dumps(task_payload or {}, ensure_ascii=False, indent=2, default=str)}\n\n"
        "# Memory Trajectory\n"
        f"{json.dumps(trajectory_payload, ensure_ascii=False, indent=2, default=str)}\n\n"
        "# Rubric\n"
        f"Rubric ID: {rubric.rubric_id}\n"
        f"Target: {rubric.target}\n"
        f"Bound Trajectory: {rubric.bound_trajectory}\n"
        f"Description: {rubric.description}\n"
        f"Weight: {rubric.weight}\n"
        f"Metadata: {json.dumps(rubric.metadata, ensure_ascii=False, default=str)}\n\n"
        "# Rubric Segments\n"
        f"{json.dumps([segment.as_dict() for segment in rubric.segments], ensure_ascii=False, indent=2, default=str)}\n\n"
        "# Scoring Rules (1-5)\n"
        "1 = Completely fails the rubric.\n"
        "2 = Mostly fails; serious omissions or incorrect behavior.\n"
        "3 = Partially satisfies; acceptable but with clear issues.\n"
        "4 = Mostly satisfies; minor issues only.\n"
        "5 = Fully satisfies the rubric with strong trajectory evidence.\n\n"
        "# Required JSON Output\n"
        "{\n"
        f'  "{rubric.rubric_id}": 1,\n'
        '  "segment_scores": {"segment_name": 1},\n'
        '  "explanation": "short explanation with trajectory evidence",\n'
        '  "evidence": ["specific evidence from trajectory"]\n'
        "}\n"
    )


def build_judge_prompt(
    rubric: MemoryRubric,
    run: Any,
    redactor: Optional[Callable[[Any], Any]] = redact_for_judge,
) -> str:
    return build_rubric_prompt(
        trajectory=_select_bound_trajectory(rubric, run),
        rubric=rubric,
        redactor=redactor,
    )


def _select_trajectory(target: str, run: Any) -> Any:
    if target == "preference":
        return getattr(run, "preference_trajectory", None)
    if target == "retrieval":
        return getattr(run, "retrieval_trajectory", None)
    if target == "conflict":
        return getattr(run, "conflict_trajectory", None)
    if target == "overall":
        return run
    return None


def _select_bound_trajectory(rubric: MemoryRubric, run: Any) -> Any:
    if rubric.bound_trajectory and hasattr(run, rubric.bound_trajectory):
        return getattr(run, rubric.bound_trajectory)
    return _select_trajectory(rubric.target, run)


def _trajectory_to_dict(trajectory: Any) -> dict[str, Any]:
    if trajectory is None:
        return {}
    if isinstance(trajectory, dict):
        return trajectory
    if hasattr(trajectory, "as_dict"):
        return trajectory.as_dict()
    if hasattr(trajectory, "__dict__"):
        return dict(trajectory.__dict__)
    return {"value": trajectory}


def _parse_llm_score(data: Any, rubric_id: str) -> tuple[float, str]:
    if not isinstance(data, dict):
        raise ValueError("LLM judge returned a non-dict response.")
    if rubric_id in data:
        return float(data.get(rubric_id, 0.0)), str(data.get("explanation", ""))
    if "score" in data:
        return float(data.get("score", 0.0)), str(data.get("explanation", data.get("reason", "")))
    raise ValueError("LLM judge response did not include a score.")


def _parse_segment_scores(data: Any) -> dict[str, float]:
    if not isinstance(data, dict):
        return {}
    raw_segments = data.get("segment_scores", {})
    if not isinstance(raw_segments, dict):
        return {}
    return {
        str(name): _normalize_llm_score(float(score))
        for name, score in raw_segments.items()
    }


def _normalize_llm_score(raw_score: float) -> float:
    if raw_score <= 1.0:
        return max(0.0, raw_score)
    return max(0.0, min(1.0, raw_score / 5.0))


def _parse_evidence(data: Any) -> list[str]:
    if not isinstance(data, dict):
        return []
    evidence = data.get("evidence", [])
    if isinstance(evidence, str):
        return [evidence]
    if isinstance(evidence, (list, tuple)):
        return [str(item) for item in evidence]
    return []


def _failed_llm_rubric_score(rubric: MemoryRubric, reason: str) -> RubricScore:
    return RubricScore(
        rubric_id=rubric.rubric_id,
        target=rubric.target,
        score=0.0,
        raw_score=None,
        weight=rubric.weight,
        segment_scores={},
        passed=False,
        reason=reason,
        judge_type="llm",
        evidence=[],
    )


def _weighted_average_rubrics(scores: list[RubricScore]) -> float:
    if not scores:
        return 0.0
    total = 0.0
    weight_total = 0.0
    for score in scores:
        weight = score.weight
        total += score.score * weight
        weight_total += weight
    return total / weight_total if weight_total else 0.0

from __future__ import annotations

import pytest

from evaluation.abc_adapters import MemoryEvaluationAdapter
from evaluation.memory_judge import MemoryJudge
from evaluation.memory_task import MemoryTask


class FakePreferenceExtractor:
    def extract_from_conversation(self, event):
        if "PDF" in event["content"]:
            return [{"candidate_id": "pref_pdf", "content": "用户偏好导出 PDF"}]
        return []

    def extract_from_tool_result(self, event):
        return []

    def extract_implicit_preference(self, events):
        return []


class FakeHybridRetriever:
    def retrieve(self, query: str, top_k: int = 5, **kwargs):
        return [{"memory_id": "mem_pdf", "content": "用户偏好导出 PDF"}][:top_k]


class FakeConflictDetector:
    def detect_conflicts(self, candidate_memory, existing_memories, **kwargs):
        return [
            {
                "existing_memory_id": "mem_pdf",
                "candidate_id": "cand_pdf",
                "action": "duplicate",
            }
        ]


def test_adapter_builds_memory_run_from_phase_abc_interfaces():
    memory_events = [
        {
            "event_id": "evt_1",
            "event_type": "CONVERSATION",
            "source": "conversation",
            "content": "以后都导出 PDF。",
        }
    ]

    preference_trajectory = MemoryEvaluationAdapter.build_preference_trajectory(
        input_events=memory_events,
        extractor=FakePreferenceExtractor(),
        gold_preferences=[{"candidate_id": "pref_pdf"}],
    )
    retrieval_trajectory = MemoryEvaluationAdapter.build_retrieval_trajectory(
        query="用户导出格式偏好",
        retriever=FakeHybridRetriever(),
        relevant_results=[{"memory_id": "mem_pdf", "relevance": 3}],
        top_k=5,
    )
    conflict_trajectory = MemoryEvaluationAdapter.build_conflict_trajectory(
        conflict_detector=FakeConflictDetector(),
        candidate_memory={"candidate_id": "cand_pdf"},
        existing_memories=[{"memory_id": "mem_pdf"}],
        gold_conflicts=[
            {
                "existing_memory_id": "mem_pdf",
                "candidate_id": "cand_pdf",
                "action": "duplicate",
            }
        ],
    )
    run = MemoryEvaluationAdapter.build_memory_run(
        run_id="run_abc",
        task_id="task_abc",
        preference_trajectory=preference_trajectory,
        retrieval_trajectory=retrieval_trajectory,
        conflict_trajectory=conflict_trajectory,
        latency_events=[12, 18],
    )

    score = MemoryJudge().evaluate_memory_run(
        task=MemoryTask(task_id="task_abc"),
        run=run,
    )

    assert preference_trajectory.predicted_preferences == [{"candidate_id": "pref_pdf", "content": "用户偏好导出 PDF"}]
    assert retrieval_trajectory.retrieved_results[0]["memory_id"] == "mem_pdf"
    assert conflict_trajectory.predicted_conflicts[0]["action"] == "duplicate"
    assert score.metric_scores["preference"] == pytest.approx(1.0)
    assert score.metric_scores["retrieval"] == pytest.approx(1.0)
    assert score.metric_scores["conflict"] == pytest.approx(1.0)
    assert score.overall_score > 0


class PhaseLikePreferenceExtractor:
    def extract_from_conversation(self, event):
        return [
            {
                "candidate_id": "pref_export_pdf",
                "content": "User wants reports exported as PDF.",
                "preference_type": "format",
                "confidence": 0.92,
                "source_events": [event["event_id"]],
            }
        ]

    def extract_from_tool_result(self, event):
        return []

    def extract_implicit_preference(self, events):
        return [
            {
                "candidate_id": "pref_repeated_report_export",
                "content": "User repeatedly exports monthly reports.",
                "preference_type": "workflow",
                "confidence": 0.7,
                "source_events": [event["event_id"] for event in events],
            }
        ]


class PhaseLikeHybridRetriever:
    def __init__(self):
        self.calls = []

    def retrieve(self, query: str, top_k: int = 5, **kwargs):
        self.calls.append({"query": query, "top_k": top_k, **kwargs})
        return [
            {
                "memory_id": "mem_export_pdf",
                "content": "Reports should be exported as PDF.",
                "score": 0.97,
            },
            {
                "memory_id": "mem_monthly_report",
                "content": "Monthly report workflow uses export then archive.",
                "score": 0.74,
            },
        ][:top_k]


class PositionalKRetriever:
    def __init__(self):
        self.calls = []

    def retrieve(self, query, k=5):
        self.calls.append({"query": query, "k": k})
        return [{"memory_id": "mem_pdf"}][:k]


class PhaseLikeConflictDetector:
    def detect_conflicts(self, candidate_memory, existing_memories, **kwargs):
        return [
            {
                "existing_memory_id": existing_memories[0]["memory_id"],
                "candidate_id": candidate_memory["candidate_id"],
                "action": "update",
            }
        ]


def test_adapter_and_judge_accept_phase_like_outputs():
    events = [
        {
            "event_id": "evt_export_1",
            "event_type": "CONVERSATION",
            "source": "conversation",
            "content": "Please export the monthly report as PDF from now on.",
        }
    ]
    retriever = PhaseLikeHybridRetriever()

    preference_trajectory = MemoryEvaluationAdapter.build_preference_trajectory(
        input_events=events,
        extractor=PhaseLikePreferenceExtractor(),
        gold_preferences=[
            {"candidate_id": "pref_export_pdf", "preference_type": "format"},
            {"candidate_id": "pref_repeated_report_export", "preference_type": "workflow"},
        ],
    )
    retrieval_trajectory = MemoryEvaluationAdapter.build_retrieval_trajectory(
        query="monthly report export format",
        retriever=retriever,
        relevant_results=[
            {"memory_id": "mem_export_pdf", "relevance": 3},
            {"memory_id": "mem_monthly_report", "relevance": 2},
        ],
        top_k=5,
        scenario="office",
        memory_types=["preference", "workflow"],
    )
    conflict_trajectory = MemoryEvaluationAdapter.build_conflict_trajectory(
        conflict_detector=PhaseLikeConflictDetector(),
        candidate_memory={"candidate_id": "cand_export_pdf"},
        existing_memories=[{"memory_id": "mem_export_pdf"}],
        gold_conflicts=[
            {
                "existing_memory_id": "mem_export_pdf",
                "candidate_id": "cand_export_pdf",
                "action": "update",
            }
        ],
    )
    run = MemoryEvaluationAdapter.build_memory_run(
        run_id="run_phase_like",
        task_id="task_phase_like",
        preference_trajectory=preference_trajectory,
        retrieval_trajectory=retrieval_trajectory,
        conflict_trajectory=conflict_trajectory,
        latency_events=[{"latency_ms": 15}, {"latency_ms": 21}],
        metadata={"fixture": "phase_like"},
    )

    score = MemoryJudge().evaluate(MemoryTask(task_id="task_phase_like"), run)

    assert len(preference_trajectory.steps) == 2
    assert retrieval_trajectory.ranking_context["scenario"] == "office"
    assert retriever.calls[0]["memory_types"] == ["preference", "workflow"]
    assert conflict_trajectory.predicted_conflicts[0]["action"] == "update"
    assert score.metric_scores["preference"] == pytest.approx(1.0)
    assert score.metric_scores["retrieval"] >= 0.9
    assert score.metric_scores["conflict"] == pytest.approx(1.0)
    assert score.metric_scores["latency"] > 0


def test_retrieval_adapter_accepts_positional_k_signature():
    retriever = PositionalKRetriever()

    trajectory = MemoryEvaluationAdapter.build_retrieval_trajectory(
        query="pdf preference",
        retriever=retriever,
        relevant_results=[{"memory_id": "mem_pdf"}],
        top_k=3,
    )

    assert retriever.calls == [{"query": "pdf preference", "k": 3}]
    assert trajectory.retrieved_results == [{"memory_id": "mem_pdf"}]

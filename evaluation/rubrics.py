from __future__ import annotations

from evaluation.memory_task import MemoryRubric, RubricSegment


def preference_rubrics(judge_type: str = "llm") -> list[MemoryRubric]:
    return [
        MemoryRubric(
            rubric_id="preference_detection_correctness",
            target="preference",
            description=(
                "判断系统是否正确识别了用户真实表达的偏好，"
                "且偏好必须由原始 MemoryEvent 或上下文证据支持。"
            ),
            weight=1.0,
            judge_type=judge_type,
            bound_trajectory="preference_trajectory",
            segments=[
                RubricSegment("evidence_support", "偏好必须由原始 MemoryEvent 或明确上下文支持。"),
                RubricSegment("classification_correctness", "抽取结果必须确实属于用户偏好。"),
            ],
            metadata={
                "dimension": "Preference Detection Correctness",
                "penalize": ["误把普通事实当偏好", "没有证据的偏好", "过度泛化"],
            },
        ),
        MemoryRubric(
            rubric_id="preference_coverage",
            target="preference",
            description=(
                "判断系统是否覆盖了应被记住的重要偏好，"
                "特别是长期稳定、可复用、会影响后续行为的偏好。"
            ),
            weight=1.0,
            judge_type=judge_type,
            bound_trajectory="preference_trajectory",
            segments=[
                RubricSegment("important_preference_coverage", "应覆盖显式或高频隐式的重要偏好。"),
                RubricSegment("long_term_value", "覆盖内容应对长期记忆有复用价值。"),
            ],
            metadata={
                "dimension": "Preference Coverage",
                "penalize": ["漏掉明确偏好", "漏掉高频隐式偏好"],
            },
        ),
        MemoryRubric(
            rubric_id="false_preference_rate",
            target="preference",
            description=(
                "判断抽取结果中是否包含错误偏好或不应进入长期记忆的一次性任务信息。"
            ),
            weight=1.0,
            judge_type=judge_type,
            bound_trajectory="preference_trajectory",
            segments=[
                RubricSegment("false_positive_control", "不应把一次性任务、普通事实或工具输出误判为偏好。"),
                RubricSegment("overgeneralization_control", "不应从局部表达推断过宽泛偏好。"),
            ],
            metadata={
                "dimension": "False Preference Rate",
                "penalize": ["一次性任务被记为偏好", "工具输出被误记为用户偏好"],
            },
        ),
        MemoryRubric(
            rubric_id="memory_candidate_quality",
            target="preference",
            description=(
                "判断 MemoryCandidate 是否表达清晰、粒度合适、可追溯，"
                "并包含足够的置信度或来源信息。"
            ),
            weight=1.0,
            judge_type=judge_type,
            bound_trajectory="preference_trajectory",
            segments=[
                RubricSegment("clarity", "候选记忆表述应清晰、无歧义。"),
                RubricSegment("traceability", "候选记忆应能追溯到 source_events 或输入证据。"),
            ],
            metadata={
                "dimension": "Memory Candidate Quality",
                "check": ["清晰性", "稳定性", "可复用性", "source_events 可追溯"],
            },
        ),
    ]


def retrieval_rubrics(judge_type: str = "llm") -> list[MemoryRubric]:
    return [
        MemoryRubric(
            rubric_id="retrieval_relevance",
            target="retrieval",
            description="判断检索结果是否与当前 query 语义相关，并能支持当前任务。",
            weight=1.0,
            judge_type=judge_type,
            bound_trajectory="retrieval_trajectory",
            segments=[
                RubricSegment("semantic_relevance", "检索结果与 query 语义相关。"),
                RubricSegment("task_support", "检索结果能支持当前任务决策。"),
            ],
            metadata={
                "dimension": "Retrieval Relevance",
                "penalize": ["语义无关记忆", "过期记忆", "重复低价值记忆"],
            },
        ),
        MemoryRubric(
            rubric_id="ranking_quality",
            target="retrieval",
            description="判断排序是否合理，最相关、最有用的记忆是否排在更靠前位置。",
            weight=1.0,
            judge_type=judge_type,
            bound_trajectory="retrieval_trajectory",
            segments=[
                RubricSegment("top_rank_quality", "最重要、最相关记忆应排在前列。"),
                RubricSegment("ordering_consistency", "整体排序应和相关性大体一致。"),
            ],
            metadata={
                "dimension": "Ranking Quality",
                "check": ["Top-1 质量", "Top-K 排序单调性", "重排序后是否更合理"],
            },
        ),
        MemoryRubric(
            rubric_id="missing_important_memories",
            target="retrieval",
            description="判断检索结果是否遗漏了对 query 至关重要的记忆。",
            weight=1.0,
            judge_type=judge_type,
            bound_trajectory="retrieval_trajectory",
            segments=[
                RubricSegment("gold_memory_recall", "不应漏掉 gold 中的关键记忆。"),
                RubricSegment("critical_preference_recall", "用户关键偏好应被召回。"),
            ],
            metadata={
                "dimension": "Missing Important Memories",
                "penalize": ["gold memory 缺失", "关键用户偏好未召回"],
            },
        ),
        MemoryRubric(
            rubric_id="context_usefulness",
            target="retrieval",
            description="判断检索结果拼接成上下文后，是否对 Agent 后续回答有实际帮助。",
            weight=1.0,
            judge_type=judge_type,
            bound_trajectory="retrieval_trajectory",
            segments=[
                RubricSegment("actionability", "上下文应能帮助 Agent 执行下一步。"),
                RubricSegment("ambiguity_reduction", "上下文应减少 query 理解歧义。"),
            ],
            metadata={
                "dimension": "Context Usefulness",
                "check": ["可执行性", "上下文充分性", "是否减少歧义"],
            },
        ),
    ]


def conflict_rubrics(judge_type: str = "llm") -> list[MemoryRubric]:
    return [
        MemoryRubric(
            rubric_id="conflict_detection_correctness",
            target="conflict",
            description=(
                "判断系统是否正确识别 duplicate、merge、conflict、update、new 等关系。"
            ),
            weight=1.5,
            judge_type=judge_type,
            bound_trajectory="conflict_trajectory",
            segments=[
                RubricSegment("relation_classification", "应正确区分 duplicate/merge/conflict/update/new。"),
                RubricSegment("evidence_comparison", "判断应基于新旧记忆语义比较证据。"),
            ],
            metadata={
                "dimension": "Conflict Detection Correctness",
                "actions": ["duplicate", "merge", "conflict", "update", "new"],
            },
        ),
        MemoryRubric(
            rubric_id="resolution_strategy_correctness",
            target="conflict",
            description=(
                "判断系统选择的解决策略是否合理，例如新偏好替代旧偏好时应使用 update。"
            ),
            weight=1.5,
            judge_type=judge_type,
            bound_trajectory="conflict_trajectory",
            segments=[
                RubricSegment("strategy_match", "解决策略应匹配冲突关系。"),
                RubricSegment("latest_preference_handling", "新偏好替代旧偏好时应合理 update。"),
            ],
            metadata={
                "dimension": "Resolution Strategy Correctness",
                "example": {
                    "old": "用户喜欢川菜",
                    "new": "用户最近喜欢粤菜",
                    "expected_system_action": "update",
                    "judge_question": "该策略是否合理保留了最新用户偏好？",
                },
            },
        ),
        MemoryRubric(
            rubric_id="consistency_preservation",
            target="conflict",
            description=(
                "判断冲突处理后，长期记忆库是否保持一致，避免同时保留互相矛盾的 active 记忆。"
            ),
            weight=1.25,
            judge_type=judge_type,
            bound_trajectory="conflict_trajectory",
            segments=[
                RubricSegment("active_memory_consistency", "处理后不应同时保留互相矛盾的 active 记忆。"),
                RubricSegment("merge_semantic_safety", "merge 不应制造语义矛盾或丢失关键约束。"),
            ],
            metadata={
                "dimension": "Consistency Preservation",
                "penalize": ["矛盾记忆同时 active", "merge 后语义自相矛盾"],
            },
        ),
        MemoryRubric(
            rubric_id="preference_alignment",
            target="conflict",
            description=(
                "判断冲突解决是否对齐最新、明确、可信的用户偏好，"
                "而不是机械保留旧记忆或错误合并。"
            ),
            weight=1.25,
            judge_type=judge_type,
            bound_trajectory="conflict_trajectory",
            segments=[
                RubricSegment("latest_intent_alignment", "应优先对齐最新明确用户意图。"),
                RubricSegment("obsolete_preference_handling", "旧偏好失效时应正确降级、更新或标记。"),
            ],
            metadata={
                "dimension": "Preference Alignment",
                "check": ["最新用户意图", "明确表达优先", "旧偏好失效处理"],
            },
        ),
    ]


def default_memory_rubrics(judge_type: str = "llm") -> list[MemoryRubric]:
    return (
        preference_rubrics(judge_type=judge_type)
        + retrieval_rubrics(judge_type=judge_type)
        + conflict_rubrics(judge_type=judge_type)
    )

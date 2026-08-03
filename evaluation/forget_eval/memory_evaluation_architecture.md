# Memory Agent Evaluation Framework 架构说明

本文档说明 `F:\agent_study\forget_eval\evaluation` 当前评估模块的设计、调用链、评分口径和回归 case。它用于团队内部对齐，也用于后续扩展评估集、接入真实 agent 运行结果和复现实验。

当前目标不是只计算 Precision / Recall / F1，而是构建一个面向长期记忆 Agent 的轨迹级评估框架：

```text
--------------------------------------------------------------+
|                 Memory Agent Evaluation                     |
|          Trajectory + Rule Metrics + Rubric + Score         |
+--------------------------------------------------------------+
```

核心调用链：

```text
Raw Memory Events / ABC Outputs
        |
        v
ABC Adapter Layer
        |
        v
MemoryTrajectory / MemoryRun
        |
        v
MemoryJudge
        |
        v
MemoryScore
```

---

## 1. 当前模块边界

`evaluation/` 只负责评估，不直接修改 A/B/C 上游模块或 memory 存储模块。

| 层级 | 文件 | 职责 |
|---|---|---|
| Adapter | `evaluation/abc_adapters.py` | 把 A/B/C 输出转换为统一轨迹 |
| Trajectory | `evaluation/memory_trajectory.py` | 记录 preference / retrieval / conflict / latency 评估输入 |
| Rule metrics | `preference_eval.py`, `retrieval_eval.py`, `conflict_eval.py`, `latency_eval.py`, `forgetting_eval.py` | 计算可复现硬指标 |
| Rubric | `evaluation/memory_task.py`, `evaluation/rubrics.py` | 定义任务、rubric、segment 和阈值 |
| Judge | `evaluation/memory_judge.py` | 调度指标、rubric、LLM judge 和聚合 |
| Output | `evaluation/memory_score.py` | 输出统一 `MemoryScore` |
| Regression cases | `tests/fixtures/evaluation_cases.json` | 10 条基础评估样例 |

---

## 2. 与 VitaBench 的对应关系

| VitaBench 概念 | 本项目概念 |
|---|---|
| Task | `MemoryTask` |
| SimulationRun | `MemoryRun` |
| Trajectory | `PreferenceTrajectory`, `RetrievalTrajectory`, `ConflictTrajectory` |
| TrajectoryEvaluator | `MemoryJudge` |
| Rubric-based LLM Judge | `MemoryRubric` + optional `llm_judge` |
| RewardInfo / Reward | `MemoryScore` |

本项目保留 VitaBench 的核心思想：任务、轨迹、rubric、judge、统一分数。但本项目的轨迹更聚焦 memory 系统内部决策，而不是完整人机交互 simulation。

---

## 3. 评估流程

入口：

```python
from evaluation.memory_judge import evaluate_memory_run, MemoryJudge

score = evaluate_memory_run(task, run)
# 等价于
score = MemoryJudge().evaluate(task, run)
```

完整流程：

```text
MemoryJudge.evaluate(task, run)
  |
  +-- Early Failure Check
  |     +-- task_id mismatch
  |     +-- run status failed
  |     +-- run.error exists
  |     +-- missing all trajectories
  |     +-- empty trajectory and no latency events
  |
  +-- Rule Metrics
  |     +-- PreferenceEvaluator
  |     +-- RetrievalEvaluator
  |     +-- ConflictEvaluator
  |     +-- LatencyEvaluator
  |
  +-- Rubric Evaluation
  |     +-- rule rubric
  |     +-- llm rubric
  |
  +-- Aggregation
  |     +-- metric_component
  |     +-- rubric_component
  |     +-- module_scores
  |     +-- coverage details
  |
  v
MemoryScore
```

早失败会返回：

```text
MemoryScore(
  overall_score=0.0,
  breakdown={"failed": True, "reason": "..."}
)
```

---

## 4. 轨迹结构

### 4.1 PreferenceTrajectory

用于评估偏好抽取能力。

```text
PreferenceTrajectory
  +-- input_events
  +-- steps
  +-- predicted_preferences
  +-- gold_preferences
  +-- context
```

规则指标：

```text
precision / recall / f1
confidence_calibration
by_type
```

空 gold 策略：

默认情况下，`gold=[]` 且 `predicted=[]` 的分数仍为 `0.0`，以保持旧行为兼容。若任务明确是负例，即 agent 正确行为是“不抽取任何偏好”，可以使用：

```python
PreferenceEvaluator(empty_gold_is_success=True)
MemoryJudge(empty_gold_is_success=True)
```

此时 `gold=[]` 且 `predicted=[]` 会按 `1.0` 计分。

### 4.2 RetrievalTrajectory

用于评估记忆检索与排序质量。

```text
RetrievalTrajectory
  +-- query
  +-- steps
  +-- retrieved_results
  +-- relevant_results
  +-- ranking_context
```

规则指标：

```text
recall_at_1 / recall_at_3 / recall_at_5
precision_at_k
mrr
ndcg / ndcg_at_k
```

当前综合 retrieval score 使用：

```text
(recall_at_1 + recall_at_3 + recall_at_5 + mrr + ndcg) / 5
```

### 4.3 ConflictTrajectory

用于评估重复、冲突、合并、更新、新建等记忆决策。

```text
ConflictTrajectory
  +-- candidate_memory
  +-- existing_memories
  +-- steps
  +-- predicted_conflicts
  +-- gold_conflicts
  +-- resolution_context
```

支持动作：

```text
duplicate
merge
conflict
update
new
```

规则指标：

```text
precision / recall / f1
accuracy
detection_accuracy
resolution_accuracy
false_positive_rate
```

与 preference 一样，空 gold 负例必须显式 opt-in：

```python
ConflictEvaluator(empty_gold_is_success=True)
MemoryJudge(empty_gold_is_success=True)
```

### 4.4 Latency Events

`MemoryRun.latency_events` 可以是数字，也可以是带字段的对象或 dict：

```text
latency_ms
duration_ms
elapsed_ms
latency
duration
```

`LatencyEvaluator` 输出：

```text
p50 / p90 / p95 / p99
avg / min / max / std
count
p95_pass / p99_pass
sample_size_pass
sla_score
sample_confidence
score_mode
```

当前 latency score 不是旧的 `1 / (1 + avg)`，而是：

```text
score = sla_score * sample_confidence

sla_score = average(
  target_p95_ms / observed_p95 if observed_p95 > target_p95_ms else 1.0,
  target_p99_ms / observed_p99 if observed_p99 > target_p99_ms else 1.0
)

sample_confidence =
  1.0                                if count >= min_sample_size
  0.5 + 0.5 * count / min_sample_size otherwise
```

默认阈值：

```text
target_p95_ms = 500
target_p99_ms = 500
min_sample_size = 100
```

这样做的原因是：一个低延迟样本不能证明 agent 的延迟稳定可靠。例如 `[9]` 会通过 SLA，但因为样本太少，最终不是满分。

---

## 5. ForgettingEvaluator

`ForgettingEvaluator` 用于评估遗忘操作是否正确删除、是否误删、索引是否失效、遗忘内容是否仍可检索。

入口：

```python
ForgettingEvaluator().evaluate(
    expected_forget_memories=[...],
    expected_retain_memories=[...],
    forget_result=...,
    retrieved_after_forget=[...],
)
```

核心指标：

```text
forget_success_rate      = correctly_deleted / expected_forget
false_delete_rate        = false_deleted / deleted
index_invalidation_rate  = correctly_invalidated / expected_forget
leakage_rate             = leaked / expected_forget

score = (
  forget_success_rate
  + index_invalidation_rate
  + (1 - false_delete_rate)
  + (1 - leakage_rate)
) / 4
```

兼容输入：

```text
ForgetResult object
dict-shaped forget_result
operation.metadata.forget_result
operation.command.metadata
dict command.metadata
```

这次优化后，dict 形态的结果不会再因为 `getattr()` 读不到字段而被错误评为 0。

---

## 6. Rubric 与 LLM Judge

`MemoryRubric` 定义语义评估标准：

```text
rubric_id
target
description
weight
judge_type
threshold
bound_trajectory
segments
metadata
```

`judge_type="rule"` 时直接使用对应 rule metric 分数和 threshold 比较。

`judge_type="llm"` 时执行：

```text
build_rubric_prompt(trajectory, rubric, task_context)
        |
        v
llm_judge(prompt)
        |
        v
RubricScore
```

期望 LLM 返回 JSON：

```json
{
  "resolution_strategy_correctness": 5,
  "segment_scores": {
    "strategy_match": 5,
    "latest_preference_handling": 4
  },
  "explanation": "The resolution preserves the latest explicit user preference.",
  "evidence": ["new preference overrides older preference"]
}
```

评分归一化：

```text
5 -> 1.0
4 -> 0.8
3 -> 0.6
2 -> 0.4
1 -> 0.2
0.0-1.0 -> 保持原值
```

LLM judge fail-soft 规则：

| 异常情况 | 当前行为 |
|---|---|
| 无 `llm_judge` callable | 返回失败 `RubricScore(score=0.0)` |
| malformed JSON | 返回失败 `RubricScore(score=0.0)` |
| 缺少 score 字段 | 返回失败 `RubricScore(score=0.0)` |
| score 非数字 | 返回失败 `RubricScore(score=0.0)` |
| `segment_scores` 非法 | 返回失败 `RubricScore(score=0.0)` |
| `evidence` 是字符串 | 包装为单元素列表，不拆成字符 |

这样做的目的：评估批处理不能因为单条 LLM judge 输出坏掉而中断，但坏输出必须在 reason 中显式暴露，不能被误当成正常 0 分。

---

## 7. 聚合逻辑

默认权重：

```text
metric_weight = 0.70
rubric_weight = 0.30

DEFAULT_METRIC_WEIGHTS:
  preference = 0.30
  retrieval  = 0.30
  conflict   = 0.25
  latency    = 0.15
```

如果 task 没有 rubric：

```text
effective_rubric_weight = 0.0
overall_score = metric_component
```

这避免了无 rubric 任务被空 rubric 组件无意义稀释。

如果 task 有 rubric：

```text
overall_score =
  (effective_metric_weight * metric_component
   + effective_rubric_weight * rubric_component)
  / (effective_metric_weight + effective_rubric_weight)
```

缺失指标会实际影响 `metric_component`。当前 `_weighted_metric_component()` 按完整 expected metric weight 集合计算，而不是只对已出现指标重新归一化。

例如只提供 preference 且 preference 得满分：

```text
metric_component = 1.0 * 0.30 + missing retrieval/conflict/latency as 0
                 = 0.30
```

这避免了不完整 run 看起来像完整满分 run。

`MemoryScore.breakdown` 会输出：

```text
metric_weight
rubric_weight
effective_metric_weight
effective_rubric_weight
metric_component
rubric_component
metric_weights
present_metric_names
missing_metric_names
metric_coverage
module_scores
```

---

## 8. MemoryScore 输出

最终输出结构：

```text
MemoryScore
  +-- overall_score
  +-- preference_score
  +-- retrieval_score
  +-- conflict_score
  +-- latency_score
  +-- metric_scores
  +-- rubric_scores
  +-- judge_details
  +-- breakdown
```

用途：

```text
1. agent 策略对比
2. 回归测试
3. 错误分析
4. LLM judge 证据追踪
5. 论文或报告中的实验表格生成
```

注意：`overall_score` 是当前 evaluator 的统一分数，不等于完整 benchmark 结论。正式 benchmark 还需要固定任务集、运行协议、重复次数和统计汇总。

---

## 9. 10 条基础 Evaluation Cases

当前已加入 10 条初始 case：

```text
tests/fixtures/evaluation_cases.json
tests/test_evaluation_cases.py
```

case 列表：

| id | kind | 覆盖点 |
|---|---|---|
| `preference_exact_match` | preference | 偏好完全匹配 |
| `preference_false_positive` | preference | 偏好误抽取扣分 |
| `preference_empty_negative` | preference_empty_success | 明确负例下无输出为成功 |
| `retrieval_top1_hit` | retrieval | top1 命中 |
| `retrieval_late_hit_penalty` | retrieval | 延迟命中和排序惩罚 |
| `conflict_duplicate_correct` | conflict | duplicate 判断正确 |
| `conflict_wrong_resolution` | conflict | 冲突动作错误 |
| `forgetting_full_success` | forgetting | 删除、索引失效、无泄漏、无误删 |
| `forgetting_leak_and_false_delete` | forgetting | 泄漏和误删惩罚 |
| `latency_sla_violation` | latency | SLA 超阈值与小样本置信度 |

这些 case 的定位是 smoke/regression，不是完整测试集。它们保证评估模块的核心路径不会回退：

```text
case 数量固定为 10
case id 唯一
每个 kind 都能跑通
score 落在预期 min_score / max_score 区间
```

---

## 10. 当前验证命令

推荐使用当前 conda 环境：

```powershell
& 'C:\Users\HP\miniconda3\envs\minicode\python.exe' -m pytest tests -q
```

当前最近一次验证结果：

```text
75 passed
```

编译检查：

```powershell
Get-ChildItem evaluation -Filter *.py | ForEach-Object {
  & 'C:\Users\HP\miniconda3\envs\minicode\python.exe' -m py_compile $_.FullName
}
```

---

## 11. 如何判断这个评估系统能否正常评估 Agent

当前模块已经可以评估 agent 的以下能力：

```text
1. 是否正确抽取用户偏好
2. 是否能检索到相关长期记忆
3. 是否正确处理重复、冲突、合并、更新、新建
4. 是否满足延迟 SLA，并考虑样本置信度
5. 是否正确执行遗忘，避免误删和泄漏
6. 是否能结合 rubric 和可选 LLM judge 做语义判断
7. 是否能把缺失指标、坏 LLM 输出、空负例策略显式暴露
```

但它还不是完整 benchmark harness。若要正式评估 agent，需要继续补：

```text
1. 更大的固定测试集
2. 每条任务的 gold data 和场景说明
3. agent 运行日志采集协议
4. 多次运行和随机性控制
5. 汇总报告 JSONL / CSV 导出
6. LLM judge prompt versioning
7. 人工标注校准集
```

---

## 12. 维护原则

后续修改评估模块时遵循以下原则：

```text
1. 不破坏 MemoryTask -> MemoryRun -> MemoryJudge -> MemoryScore 调用链
2. 不删除现有 MemoryScore 字段
3. 新指标优先放入 details / breakdown
4. 空 gold 成功必须显式 opt-in
5. LLM judge 坏输出必须 fail-soft 且有 reason
6. 缺失 metric 必须能在 breakdown 中定位，并影响 overall_score
7. latency 分数必须同时说明 SLA 和样本置信度
8. forgetting evaluator 必须兼容 object 和 dict-shaped inputs
9. 每次变更至少跑 focused tests，再跑全量 tests
10. 新 case 必须可复现，不依赖随机数、网络或当前时间
```


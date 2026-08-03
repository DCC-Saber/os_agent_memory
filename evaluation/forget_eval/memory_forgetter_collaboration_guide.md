# Memory Forgetter 协作说明文档

面向对象：负责 A/B/C/D 模块的协作者。

本文档说明当前 `memory/` 目录下 Forget Memory Core 与 Event-Driven MemoryOS 的整体设计、代码链路、模块边界，以及 A/B/C 同事需要如何对接。

---

## 1. 总体架构图

```mermaid
flowchart TB
    UI["00 用户遗忘指令"] --> API["01 MemoryForgetterAPI.execute_forget\n生成 trace_id"]
    API --> UEV["02 publish UserInputEvent\npayload.instruction"]

    subgraph ParseLayer["输入解析层"]
        UEV --> Parser["03 LLMForgetCommandParser.handle_user_input\n订阅 user.input"]
        Parser --> Parse["04 parse_instruction\nLLM 或规则 fallback"]
        Parse --> CMD["05 ForgetCommand\n应用 confirmed/execution_mode 等覆盖"]
        Parser --> ParsedEvent["06 publish ForgetCommandParsedEvent\npayload.command"]
        CMD -.->|payload.command| ParsedEvent
    end

    subgraph MatchLayer["候选匹配层"]
        ParsedEvent --> Matcher["07 MemoryMatcher.handle_command\n订阅 forget.command.parsed"]
        Matcher --> EmptyGuard{"08 query 是否为空"}
        EmptyGuard --> EmptyMatch["08a 返回空 match_results\n不匹配全部 memory"]
        EmptyGuard --> MatchSource{"09 retriever 是否接入"}
        MatchSource --> Retriever["09a C组 Retriever.retrieve"]
        MatchSource --> FullScan["09b A组 MemoryStore.list_active_memories"]
        Retriever --> LocalFilter["10 本地二次过滤\nmemory_type/sensitive/query_terms"]
        FullScan --> LocalFilter
        EmptyMatch --> MatchedEvent["11 publish MemoryMatchedEvent"]
        LocalFilter --> MatchedEvent
    end

    subgraph PolicyLayer["统一策略层"]
        MatchedEvent --> PolicyEngine["12 PolicyEngine.handle_event\n订阅 memory.matched"]
        PolicyEngine --> Policies["13 ForgetPolicy + SensitiveDataPolicy\n生命周期/整合事件也走同一引擎"]
        Policies --> Decision["14 合并 PolicyDecision\nDENY > REQUIRE_CONFIRMATION > ALLOW"]
        Decision --> DecisionEvent["15 publish PolicyDecisionEvent"]
    end

    subgraph ExecutionLayer["执行控制与唯一写入口"]
        DecisionEvent --> Controller["16 ExecutionController.handle_policy_decision"]
        Controller --> Gate{"17 最终执行门\npreview/simulate/deny/confirm/allow"}
        Gate --> Blocked["18a publish ExecutionBlockedEvent\npreview/no_match/confirmation 等"]
        Gate --> MutationReq["18b publish MemoryMutationRequestedEvent"]
        MutationReq --> Authority["19 DeletionAuthority.handle_request\n校验 memory_ids 非空"]
        Authority --> AuthCheck{"20 是否授权"}
        AuthCheck --> Rejected["20a publish MemoryMutationRejectedEvent"]
        AuthCheck --> Authorized["20b publish MemoryMutationAuthorizedEvent"]
        Authorized --> MutationService["21 MemoryMutationService.handle_authorized\n唯一状态写入服务"]
        MutationService --> StateMachine["22 MemoryStateMachine\n读取当前状态并校验迁移"]
        StateMachine --> StateCheck{"23 状态迁移是否合法"}
        StateCheck --> Rejected
        StateCheck --> StoreWrite["24 A组 MemoryStore.update_memory"]
        StoreWrite --> StateChanged["25 publish MemoryStateChangedEvent"]
    end

    subgraph SideEffects["副作用与结果层"]
        Blocked --> Aggregator["26 ResultAggregator\n监听 matched/policy/blocked/state/rejected"]
        Rejected --> Aggregator
        StateChanged --> Aggregator
        StateChanged --> VectorStore["27 C组 VectorStore\n目标 deleted/archived/superseded 时删索引"]
        UEV -. all events .-> AuditStore["28 AuditStore\n订阅 * 记录事件链"]
        StateChanged -. all events .-> AuditStore
        Aggregator --> Result["29 ForgetResult / ForgetPreview"]
    end

    Result --> Caller["30 调用方拿到稳定返回值"]
```

---

## 2. Lifecycle 与 Consolidation 架构图

```mermaid
flowchart TB
    Trigger["00 定时任务 / 手动维护"] --> Scheduler["01 LifecycleScheduler\nrun_once 或 run_scheduled"]
    Scheduler --> ScanGate{"02 scheduled gate\nsession/interval/lock 是否允许"}
    ScanGate --> Stop["02a 不满足条件\n不发布 scan"]
    ScanGate --> ScanEvent["02b publish LifecycleScanRequestedEvent"]

    subgraph ScanLayer["生命周期扫描层"]
        ScanEvent --> Manager["03 MemoryLifecycleManager.handle_scan\n订阅 lifecycle.scan.requested"]
        Manager --> ActiveRead["04 MemoryStore.list_active_memories"]
        ActiveRead --> Scorer["05 DecayScorer.score_memory\n逐条计算 retention_score"]
        Scorer --> ActionMap{"06 action 分流"}
        ActionMap --> Keep["06a keep\n不发布事件"]
        ActionMap --> DecayEvent["06b publish MemoryDecayRequestedEvent\n0.4 <= score < 0.7"]
        ActionMap --> ArchiveEvent["06c publish MemoryArchiveRequestedEvent\n低分单条"]
        ActionMap --> ConsolidateEvent["06d publish MemoryConsolidationRequestedEvent\n低分 >= 2 条后直接 return"]
    end

    subgraph ConsolidationLayer["整合层：先生成 summary"]
        ConsolidateEvent --> Consolidator["07 MemoryConsolidator.handle_request\n订阅 memory.consolidation.requested"]
        Consolidator --> SourceRead["08 MemoryStore.get_memory(source_id)"]
        SourceRead --> SourceCheck{"09 是否有 source memories"}
        SourceCheck --> FailedEvent["09a publish ConsolidationFailedEvent"]
        SourceCheck --> PromptBuilder["09b ConsolidationPromptBuilder.build_prompt"]
        PromptBuilder --> Summarizer["10 Summarizer.summarize"]
        Summarizer --> SummaryWrite["11 MemoryStore.upsert(summary_memory)\nstate=active"]
        SummaryWrite --> ConsolidatedEvent["12 publish MemoryConsolidatedEvent\nsummary 已存在"]
        ConsolidatedEvent -. 同步 handlers 返回后 .-> CompletedEvent["21 publish ConsolidationCompletedEvent"]
    end

    subgraph PolicyAndMutation["统一策略与状态迁移"]
        DecayEvent --> LifecyclePolicy["13a LifecyclePolicy\ntarget_state=active + retention_score patch"]
        ArchiveEvent --> LifecyclePolicyArchive["13b LifecyclePolicy\ntarget_state=archived"]
        ConsolidatedEvent --> ConsolidationPolicy["13c ConsolidationPolicy\ntarget_state=superseded"]
        LifecyclePolicy --> PolicyDecision["14 PolicyDecision"]
        LifecyclePolicyArchive --> PolicyDecision
        ConsolidationPolicy --> PolicyDecision
        PolicyDecision --> DecisionEvent["15 publish PolicyDecisionEvent"]
        DecisionEvent --> Controller["16 ExecutionController\n发布 MemoryMutationRequestedEvent"]
        Controller --> Authority["17 DeletionAuthority\n发布 MemoryMutationAuthorizedEvent"]
        Authority --> MutationService["18 MemoryMutationService\n调用 MemoryStateMachine"]
        MutationService --> StateTarget{"19 目标状态"}
        StateTarget --> ActivePatch["19a active\n更新 retention_score"]
        StateTarget --> Archived["19b archived\n写 archived_at"]
        StateTarget --> Superseded["19c superseded\n写 superseded_at"]
        ActivePatch --> StateChanged["20 publish MemoryStateChangedEvent"]
        Archived --> StateChanged
        Superseded --> StateChanged
        StateChanged -. consolidated handlers 完成 .-> CompletedEvent
    end

    subgraph ObserveLayer["索引 / 审计 / 锁释放"]
        StateChanged --> VectorStore["22 VectorStore\nactive 更新索引；archived/superseded 删除索引"]
        ScanEvent -. all events .-> AuditStore["23 AuditStore\n订阅 * 记录事件链"]
        StateChanged -. all events .-> AuditStore
        CompletedEvent --> LockComplete["24 LifecycleScheduler.handle_consolidation_completed\nConsolidationLock.complete"]
        FailedEvent --> LockRollback["24a LifecycleScheduler.handle_consolidation_failed\nConsolidationLock.rollback"]
    end
```

关键约束：

- `MemoryLifecycleManager` 不直接删除、不直接归档、不直接 supersede。
- `MemoryConsolidator` 只创建 summary memory，不直接修改 source memory 状态。
- source memory 只有在 `MemoryConsolidatedEvent` 之后，才允许通过统一 mutation path 变为 `superseded`。

---

## 3. 代码文件职责

| 文件 | 主要职责 | 是否写 MemoryStore |
|---|---|---|
| `memory/forgetter.py` | 保留旧版 Forget Core 数据结构与旧接口，如 `ForgetCommand`、`MatchResult`、`ForgetResult`、`MemoryForgetter` | 旧接口仍可写 |
| `memory/api.py` | 新事件驱动系统的同步入口，提供 `MemoryForgetterAPI` | 否 |
| `memory/events.py` | 定义 `Event`、`EventBus` 和所有事件类型 | 否 |
| `memory/llm_parser.py` | 将用户自然语言解析为 `ForgetCommand`，无 LLM 时 fallback 到旧规则解析 | 否 |
| `memory/matcher.py` | 匹配候选 memory，优先用 C 组 Retriever，否则扫描 A 组 MemoryStore | 否 |
| `memory/policy.py` | 统一策略判断，输出 `PolicyDecision` | 否 |
| `memory/execution.py` | 执行控制、删除授权、状态机校验、唯一 mutation service | 是，仅 `MemoryMutationService` |
| `memory/aggregator.py` | 按 `trace_id` 聚合事件，返回 `ForgetResult` | 否 |
| `memory/lifecycle.py` | 衰减评分和生命周期事件发布 | 否 |
| `memory/consolidation.py` | 创建 summary memory，发布 consolidation 事件 | 只写 summary memory |
| `memory/storage.py` | 当前 demo/mock 的 `MemoryStore`、`VectorStore`、`AuditStore` | 是，mock store |

---

## 4. 主动遗忘完整链路

### 4.1 调用入口

推荐从 `MemoryForgetterAPI` 调用：

```python
result = api.execute_forget("forget all PDF export preferences")
```

调用方不需要直接发布事件，也不需要自己读取 `EventBus.published_events`。

### 4.2 事件链路

```text
UserInputEvent
-> ForgetCommandParsedEvent
-> MemoryMatchedEvent
-> PolicyDecisionEvent
-> MemoryMutationRequestedEvent
-> MemoryMutationAuthorizedEvent
-> MemoryStateChangedEvent
-> ResultAggregator.get_result()
-> ForgetResult
```

### 4.3 每一步做什么 (import)
-------------------------
这套主动遗忘不是直接删除逻辑，而是事件驱动的状态变更管道：

输入事件产生
-> parser 解析遗忘命令
-> matcher 找候选 memory
-> PolicyEngine 调用策略集合评估风险和目标状态
-> ExecutionController 做执行门控
-> DeletionAuthority 做授权
-> MemoryMutationService 通过状态机写入状态
-> VectorStore / AuditStore / ResultAggregator 分别处理索引、副作用日志和返回结果
--------------------------------------------------------------
1. `MemoryForgetterAPI.execute_forget()`
   - 生成 `trace_id`
   - 发布 `UserInputEvent`
   - 等待 `ResultAggregator` 返回 `ForgetResult`

2. `LLMForgetCommandParser`
   - 监听 `UserInputEvent`
   - 输出 `ForgetCommand`
   - 当前没有真实 LLM client 时，复用旧 `MemoryForgetter.parse_forget_command()`
   - 支持从 payload 透传：
     - `confirmed`
     - `execution_mode`
     - `actor`
     - `metadata`

3. `MemoryMatcher`
   - 监听 `ForgetCommandParsedEvent`
   - 如果配置了 C 组 `retriever`，优先调用：

   ```python
   retriever.retrieve(
       query=query,
       top_k=100,
       scenario=command.scenario,
       memory_types=command.memory_types or None,
   )
   ```

   - 如果没有 retriever，则扫描 `MemoryStore.list_active_memories()`
   - 不管来源是 retriever 还是 full scan，都必须做本地二次过滤：
     - memory type 过滤
     - sensitive 过滤
     - query terms 过滤
   - 当 `command.sensitive_only=True` 时，`MemoryMatcher` 会只保留敏感 memory：

   ```python
   if command.sensitive_only and not self._is_sensitive(memory):
       continue
   ```

   - 当前 `_is_sensitive(memory)` 是规则式判断，命中条件包括：
     - `sensitive=True`
     - `is_sensitive=True`
     - `memory_type` / `type` 是 `sensitive`、`secret`、`credential`
     - memory 文本中包含 `password`、`secret`、`token`、`credential`、`密码`
   - 因此敏感信息链路分两层：
     - `MemoryMatcher` 负责在候选匹配阶段筛出敏感 memory。
     - `SensitiveDataPolicy` 负责在策略阶段要求确认，避免敏感遗忘请求直接执行。

4. `PolicyEngine`
   - 监听匹配、生命周期和整合相关事件。
   - 统一调用内部策略集合，合并后输出一个 `PolicyDecision`。
   - `Policy(Protocol)` 只是结构化接口定义，不是实际策略实现：

   ```python
   class Policy(Protocol):
       def evaluate(self, event: Event) -> PolicyDecision | None:
           ...
   ```

   这里的 `...` 表示“实现类必须提供 `evaluate()`，但协议本身不提供逻辑”。真正执行判断的是 `PolicyEngine` 内部注册的策略对象：

   ```python
   self.policies = [
       ForgetPolicy(),
       LifecyclePolicy(),
       ConsolidationPolicy(),
       SensitiveDataPolicy(),
       StateTransitionPolicy(),
   ]
   ```

   `PolicyEngine.handle_event()` 收到事件后，会依次调用每个 policy 的 `evaluate(event)`：
   - 不关心该事件的 policy 返回 `None`。
   - 关心该事件的 policy 返回 `PolicyDecision`。
   - 如果多个 policy 同时返回决策，则由 `_merge()` 合并，保守决策优先：`DENY > REQUIRE_CONFIRMATION > ALLOW`。

   当前核心策略职责：

   - `ForgetPolicy`：处理主动遗忘的 `MemoryMatchedEvent`。
     - 空查询/泛化查询：`requires_explicit_scope`
     - 没有匹配候选：`no_match`
     - 未实现的 `hard` / `redact`：`unsupported_deletion_mode`
     - 低置信度解析：`requires_confirmation`
     - 普通 `soft` / `archive`：`allow`

   - `SensitiveDataPolicy`：也处理 `MemoryMatchedEvent`，只关注敏感范围；例如 `sensitive_only=True` 时要求确认。
   - `LifecyclePolicy`：处理生命周期扫描产生的事件。
     - `MemoryDecayRequestedEvent`：允许更新 `retention_score`，目标状态仍为 `active`
     - `MemoryArchiveRequestedEvent`：允许状态迁移到 `archived`

   - `ConsolidationPolicy`：只处理 `MemoryConsolidatedEvent`，不处理 `MemoryConsolidationRequestedEvent`；只有 summary memory 已创建后，才允许 source memories 变为 `superseded`。
   
   - `StateTransitionPolicy`：当前是预留扩展点，`evaluate()` 返回 `None`；后续可把更复杂的状态迁移策略放到这里。

   因此架构上应理解为：`EventBus -> PolicyEngine -> policies[] -> merge -> PolicyDecisionEvent`。这些 policy 不是各自独立订阅 `EventBus`，真正订阅事件的是 `PolicyEngine`。

5. 执行控制与状态写入层
   - 这一层由 `ExecutionController`、`DeletionAuthority`、`MemoryMutationService`、`MemoryStateMachine` 协作完成。
   - 代码链路是：

   ```text
   PolicyDecisionEvent
   -> ExecutionController
   -> MemoryMutationRequestedEvent
   -> DeletionAuthority
   -> MemoryMutationAuthorizedEvent
   -> MemoryMutationService
   -> MemoryStateMachine
   -> MemoryStore.update_memory()
   -> MemoryStateChangedEvent / MemoryMutationRejectedEvent
   ```

   - `ExecutionController`：执行门。
     - 监听 `PolicyDecisionEvent`。
     - 判断 `preview`、`simulate`、`deny`、`requires_confirmation`、`execute`。
     - 如果是 preview/simulate、策略拒绝或需要确认但未确认，则发布 `ExecutionBlockedEvent`。
     - 只有允许执行时，才发布 `MemoryMutationRequestedEvent`。
     - 它不直接改 `MemoryStore`，只决定是否进入 mutation 请求。

   - `DeletionAuthority`：授权门。
     - 监听 `MemoryMutationRequestedEvent`。
     - 当前主要校验 `memory_ids` 是否非空。
     - 如果为空，发布 `MemoryMutationRejectedEvent(reason="empty_memory_ids")`。
     - 如果非空，发布 `MemoryMutationAuthorizedEvent`。
     - 后续如果要加 actor 权限、scope、合规检查，可以放在这里。

   - `MemoryMutationService`：唯一 source memory 状态写入服务。
     - 监听 `MemoryMutationAuthorizedEvent`。
     - 逐条读取 `MemoryStore.get_memory(memory_id)`。
     - 找不到 memory 时，不写 store，发布 `MemoryMutationRejectedEvent(reason="memory_not_found")`。
     - 找到 memory 后，交给 `MemoryStateMachine` 判断状态迁移是否合法。
     - 合法后调用 `MemoryStore.update_memory(memory_id, patch)`。
     - 至少一条写入成功时，发布 `MemoryStateChangedEvent`。

   - `MemoryStateMachine`：状态语义和 patch 生成器。
     - 负责判断当前状态：`deleted=True` 优先视为 `deleted`，`archived=True` 优先视为 `archived`，否则读取 `state`，缺省为 `active`。
     - 负责校验状态迁移是否合法。
     - 当前允许的状态是：`active`、`deleted`、`archived`、`superseded`。
     - 当前不支持恢复到 active，例如 `deleted -> active`、`archived -> active`、`superseded -> active` 都不允许。
     - 负责生成实际写入 patch：
       - `deleted`：写 `state="deleted"`、`deleted=True`、`deleted_at`
       - `archived`：写 `state="archived"`、`archived=True`、`archived_at`
       - `superseded`：写 `state="superseded"`、`superseded_at`
       - `active`：写 `state="active"`，并清理 `deleted/archived`
     - 如果上游传入额外 patch，例如 lifecycle decay 的 `retention_score`，会合并到最终 patch。

6. `ResultAggregator`
   - 按 `trace_id` 收集链路事件。
   - 返回兼容旧接口的 `ForgetResult`。

### 4.4 安全状态语义

`ForgetResult` 保留原有字段不变，只新增和统一 `status` 取值。调用方应优先看 `status`，再看 `matched_memory_ids`、`deleted_memory_ids` 和 `failed_memory_ids`。

| 场景 | status | success | 是否会修改 MemoryStore |
|---|---|---:|---|
| 空查询，例如 `forget memory` | `requires_explicit_scope` | `False` | 否 |
| 没有候选记忆 | `no_match` | `False` | 否 |
| 敏感记忆未确认 | `requires_confirmation` | `False` | 否 |
| 低置信度 LLM 解析结果 | `requires_confirmation` | `False` | 否 |
| `hard` / `redact` 模式 | `unsupported_deletion_mode` | `False` | 否 |
| 全部执行成功 | `success` | `True` | 是 |
| 部分执行成功、部分失败 | `partial_success` | `False` | 是，需要补偿/复核 |
| 策略拒绝 | `denied` | `False` | 否 |

关键边界：

- `confirmed=True` 只解除 `requires_confirmation`，不能解除 `requires_explicit_scope`、`no_match`、`unsupported_deletion_mode` 或 `denied`。
- 空查询不会被 matcher 当成“匹配全部 active memories”。这避免了“确认后全删”的高风险问题。
- legacy `MemoryForgetter.execute_forget()` 与 event-driven `MemoryForgetterAPI.execute_forget()` 对无候选场景统一返回 `status="no_match"`、`success=False`。

### 4.5 删除模式能力边界

| deletion_mode | legacy `MemoryForgetter` | event-driven `MemoryForgetterAPI` |
|---|---|---|
| `soft` | 支持，写入 `deleted=True/deleted_at` | 支持，状态迁移到 `deleted` |
| `archive` | 暂不在 legacy 路径执行，返回 `unsupported_deletion_mode` | 支持，状态迁移到 `archived` |
| `hard` | 暂不实现，返回 `unsupported_deletion_mode` | 暂不实现，返回 `unsupported_deletion_mode` |
| `redact` | 暂不实现，返回 `unsupported_deletion_mode` | 暂不实现，返回 `unsupported_deletion_mode` |

LLM parser 只负责把自然语言解析成 `ForgetCommand`。即使 LLM 输出 `hard` 或 `redact`，也必须经过 `PolicyEngine`，不能绕过策略层直接触发删除。

### 4.6 生命周期整体架构
生命周期链路不是用户主动删除，而是系统维护 memory 状态的后台流程。当前入口在 `memory/lifecycle.py`：

手动触发：

```python
trace_id = scheduler.run_once(force=True)
```

自动 / 计划触发：

```python
trace_id = scheduler.run_scheduled(session_count=5)
```

执行顺序：

```text
LifecycleScheduler.run_once() 或 run_scheduled()
-> LifecycleScanRequestedEvent
-> MemoryLifecycleManager.handle_scan()
-> MemoryStore.list_active_memories()
-> DecayScorer.score_memory(memory)
-> keep / decay / archive / consolidation 分流
-> MemoryDecayRequestedEvent 或 MemoryArchiveRequestedEvent 或 MemoryConsolidationRequestedEvent
-> PolicyEngine.handle_event()
-> PolicyDecisionEvent
-> ExecutionController.handle_policy_decision()
-> MemoryMutationRequestedEvent
-> DeletionAuthority.handle_request()
-> MemoryMutationAuthorizedEvent
-> MemoryMutationService.handle_authorized()
-> MemoryStateChangedEvent
```

每一步职责：

1. `LifecycleScheduler`：触发扫描，不读写 memory。
   - `run_once()` 是手动触发入口，直接发布 `LifecycleScanRequestedEvent`，常用于 demo、测试或手动维护。
   - `run_once(force=True)` 会把 `force` 放入事件 payload；当前 `MemoryLifecycleManager` 不根据 `force` 改变扫描逻辑。
   - `run_scheduled(session_count=...)` 是自动 / 计划触发入口，满足条件才发布扫描事件。
   - 自动触发条件依次是：
     - `session_count >= config.min_sessions`，默认 `min_sessions=5`
     - 距离上次扫描至少 `config.scan_interval_seconds`，默认 `600` 秒
     - 距离上次整合至少 `config.min_hours`，默认 `24` 小时
     - `ConsolidationLock.try_acquire(now)` 成功，避免重复整合扫描并发进入
   - 不满足任一条件时，`run_scheduled()` 返回 `None`，不发布 scan event。

2. `ConsolidationLock`：自动触发的节流和锁。
   - `can_scan()` 判断扫描间隔和上次整合间隔是否满足。
   - `try_acquire()` 在计划扫描发布前加锁，并记录 `last_scan_at`。
   - 收到 `ConsolidationCompletedEvent` 后，`LifecycleScheduler.handle_consolidation_completed()` 调用 `complete()`，记录 `last_consolidated_at` 并释放锁。
   - 收到 `ConsolidationFailedEvent` 后，`LifecycleScheduler.handle_consolidation_failed()` 调用 `rollback()`，释放锁，允许后续重试。

3. `MemoryLifecycleManager`：执行扫描和分流，但不写状态。
   - 监听 `LifecycleScanRequestedEvent`。
   - 读取 `MemoryStore.list_active_memories()`，只扫描 active memory。
   - 对每条 active memory 调用 `DecayScorer.score_memory(memory)`。
   - 统计 action 为 `archive` 的低分 memory。
   - 如果低分 memory 数量 `>= 2`，发布 `MemoryConsolidationRequestedEvent`，然后直接 `return`，本轮不再逐条发布 decay/archive。
   - 如果没有进入 consolidation，则逐条分流：
     - `keep`：不发布事件
     - `decay`：发布 `MemoryDecayRequestedEvent`
     - `archive`：发布 `MemoryArchiveRequestedEvent`
   - 它只发布生命周期请求事件，不直接归档、不删除、不 supersede。

4. `DecayScorer`：给单条 memory 计算保留分数。
   - `user_pinned=True` 时直接 `keep`，分数为 `1.0`。
   - `ttl_expires_at <= now` 时直接 `archive`，分数为 `0.0`。
   - 否则根据以下字段计算 `retention_score`：
     - `created_at`
     - `last_accessed_at`
     - `importance`
     - `confidence`
     - `access_count`
   - 中间变量计算：

   ```text
   age_days = memory 存在了多少天
   idle_days = memory 多久没被访问
   recency = exp(-idle_days / half_life_days)
   age_penalty = exp(-age_days / (half_life_days * 4))
   access_score = min(access_count / 10.0, 1.0)
   ```

   - 当前公式是：

   ```text
   retention_score =
       0.35 * importance
     + 0.20 * confidence
     + 0.20 * access_score
     + 0.20 * recency
     + 0.05 * age_penalty
   ```

   - 当前分数映射：
     - `retention_score >= 0.7`：`keep`
     - `0.4 <= retention_score < 0.7`：`decay`
     - `retention_score < 0.4`：`archive`

5. `LifecyclePolicy`
   - `MemoryDecayRequestedEvent` 会生成 `target_state="active"` 的决策，并把 `retention_score` 放入 `metadata.patch`。
   - `MemoryArchiveRequestedEvent` 会生成 `target_state="archived"` 的决策。
   - 这两类决策仍然必须经过 `ExecutionController`、`DeletionAuthority`、`MemoryMutationService`。

关键边界：

- 生命周期扫描层只做“发现和发请求”，不拥有最终写入权。
- decay 是 active 状态内的字段更新，不是删除。
- archive 是状态迁移，必须经过 `MemoryStateMachine` 校验。
- 多条低分 memory 优先进入自动整合，而不是先逐条归档。

### 4.7 自动整合完整链路  (import)
---------------------------------
# 简述：
consolidation 在生命周期扫描时触发；
当一次扫描发现多条低分 memory 时，不逐条 archive，而是进入整合；
MemoryConsolidator 先生成 summary memory，并把 summary 存入 MemoryStore；
然后发布 MemoryConsolidatedEvent；
ConsolidationPolicy 才允许原来的 source memories 走统一 mutation path；
最终 source memories 的状态变为 superseded；
ConsolidationCompletedEvent 传回 LifecycleScheduler，用来释放 consolidation lock。
------------------------------------------------------
自动整合由生命周期扫描触发，也可以由其他维护任务发布同样的 `MemoryConsolidationRequestedEvent`。当前实现遵循 summary-first：先生成承接信息的 summary memory，再允许旧 source memory 变为 `superseded`。

典型触发条件：
- `MemoryLifecycleManager` 在一次扫描中发现 action 为 `archive` 的低分 memory 数量 `>= 2`。
- 这时不会先逐条发布 `MemoryArchiveRequestedEvent`，而是发布一次 `MemoryConsolidationRequestedEvent`。
- 这样可以先把多条低价值 memory 压缩成一条 summary memory，避免信息在归档前丢失。

完整事件链路：

```text
MemoryConsolidationRequestedEvent
-> MemoryConsolidator.handle_request()
-> MemoryStore.get_memory(source_id)
-> ConsolidationPromptBuilder.build_prompt()
-> Summarizer.summarize()
-> MemoryStore.upsert(summary_memory)
-> MemoryConsolidatedEvent
-> PolicyEngine.handle_event()
-> ConsolidationPolicy.evaluate()
-> PolicyDecisionEvent(target_state=superseded)
-> ExecutionController.handle_policy_decision()
-> MemoryMutationRequestedEvent
-> DeletionAuthority.handle_request()
-> MemoryMutationAuthorizedEvent
-> MemoryMutationService.handle_authorized()
-> MemoryStateChangedEvent(target_state=superseded)
-> ConsolidationCompletedEvent
-> LifecycleScheduler.handle_consolidation_completed()
```

失败链路：

```text
MemoryConsolidationRequestedEvent
-> MemoryConsolidator.handle_request()
-> no_source_memories / exception
-> ConsolidationFailedEvent
-> LifecycleScheduler.handle_consolidation_failed()
-> ConsolidationLock.rollback()
```

每一步职责：

1. `MemoryConsolidator`
   - 监听 `MemoryConsolidationRequestedEvent`。
   - 从 payload 读取 `memory_ids`。
   - 用 `MemoryStore.get_memory()` 读取 source memories。
   - 如果没有任何 source memory，发布 `ConsolidationFailedEvent(reason="no_source_memories")`。
   - 如果读取到 source memories，则进入 summary-first 流程。
   - 它只创建 summary memory，不直接修改 source memory 状态。

2. `Summarizer(Protocol)` 与 `DeterministicSummarizer`
   - `Summarizer(Protocol)` 是 summarizer 接口定义，要求实现：

   ```python
   summarize(memories) -> str
   ```

   - 当前默认实现是 `DeterministicSummarizer`，用于测试和 demo 稳定输出。
   - 它不是 LLM 总结，而是把 source memories 的 `content` 拼成 summary。
   - 如果 source memories 没有可用 content，则返回默认文本 `Consolidated memory summary.`。
   - 未来可以替换成 LLM summarizer，但替换点只在 summarizer，不应改变后续 policy/mutation 链路。

3. `ConsolidationPromptBuilder`
   - 构造未来可交给 LLM 的整合 prompt。
   - 当前 prompt 会列出 source memory 的 `memory_id` 和 `content`。
   - prompt 被写入 summary memory 的 `metadata.prompt`，便于审计和后续复现。

4. summary memory 写入
   - `MemoryConsolidator` 生成 `summary_memory_id`。
   - 写入的 summary memory 至少包含：
     - `memory_id`
     - `memory_type="summary"`
     - `content`
     - `source_memory_ids`
     - `created_at`
     - `state="active"`
     - `metadata.consolidation_reason`
     - `metadata.prompt`
   - 只有 `MemoryStore.upsert(summary_memory)` 成功后，才发布 `MemoryConsolidatedEvent`。
   - 注意这里写入的是新 summary memory，不是修改 source memory。

5. `ConsolidationPolicy`
   - 不处理 `MemoryConsolidationRequestedEvent`，避免“刚请求就 supersede source memory”。
   - 只处理 `MemoryConsolidatedEvent`。
   - 从事件里读取 `source_memory_ids`，输出：

   ```text
   action_type = consolidate
   target_state = superseded
   allowed_memory_ids = source_memory_ids
   metadata.summary_memory_id = summary_memory_id
   ```

6. 统一 mutation path
   - `ExecutionController` 把 policy decision 转成 `MemoryMutationRequestedEvent`。
   - `DeletionAuthority` 做统一授权检查。
   - `MemoryMutationService` 调用 `MemoryStateMachine` 校验 `active -> superseded` 是否允许。
   - 校验通过后更新 source memory：

   ```text
   state = superseded
   superseded_at = now
   deleted = False
   archived = False
   ```

7. 完成和锁释放
   - `MemoryConsolidator` 在 summary 写入和 `MemoryConsolidatedEvent` 发布后发布 `ConsolidationCompletedEvent`。
   - `ConsolidationCompletedEvent` 主要是生命周期调度锁的完成信号，不是 source memory 写入入口。
   - `LifecycleScheduler` 监听完成事件并调用 `ConsolidationLock.complete()`，记录 `last_consolidated_at` 并释放锁。
   - 如果没有 source memories 或整合过程抛异常，则发布 `ConsolidationFailedEvent`。
   - `LifecycleScheduler` 收到失败事件后调用 `ConsolidationLock.rollback()`，释放锁，避免锁永久卡住。

关键边界：

- `MemoryConsolidationRequestedEvent` 只是请求，不代表 source memory 可以立刻变为 `superseded`。
- source memory 只有在 summary memory 已成功写入，并且 `MemoryConsolidatedEvent` 已发布后，才会进入 supersede 决策。
- `MemoryConsolidator` 是 summary 创建者，不是 source memory 状态修改者。
- `ConsolidationCompletedEvent` 是生命周期调度锁的完成信号，不是 source memory 写入入口。
- source memory 的最终状态仍以 `MemoryStateChangedEvent(target_state="superseded")` 为准。

### 4.8 retention_score 逐行计算说明

对应代码：`memory/lifecycle.py` 的 `DecayScorer.score_memory()`。

输入是一条 memory dict，输出是：

```python
DecayScore(
    memory_id=...,
    retention_score=...,
    action="keep" | "decay" | "archive",
    reasons=[...],
)
```

逐行逻辑：

1. 取当前时间

   ```python
   now = now or datetime.utcnow()
   memory_id = str(memory["memory_id"])
   ```

   - 如果测试传入 `now`，就用测试时间。
   - 否则用当前 UTC 时间。
   - `memory_id` 必须存在，否则这里会直接抛错。

2. 用户置顶直接保留

   ```python
   if memory.get("user_pinned", False):
       return DecayScore(memory_id, 1.0, "keep", ["user_pinned"])
   ```

   - `user_pinned=True` 是最高优先级。
   - 不再看年龄、访问次数、重要性、置信度。
   - 分数固定为 `1.0`，action 固定为 `keep`。

3. TTL 过期直接归档

   ```python
   ttl_expires_at = _parse_datetime(memory.get("ttl_expires_at"))
   if ttl_expires_at is not None and ttl_expires_at <= now:
       return DecayScore(memory_id, 0.0, "archive", ["ttl_expired"])
   ```

   - `ttl_expires_at` 可以是 `datetime` 或 ISO 字符串。
   - 解析失败或字段为空时，不走 TTL 分支。
   - 只要 TTL 已过期，分数固定 `0.0`，action 固定 `archive`。

4. 解析时间字段

   ```python
   created_at = _parse_datetime(memory.get("created_at")) or now
   last_accessed_at = _parse_datetime(memory.get("last_accessed_at")) or created_at
   age_days = max((now - created_at).days, 0)
   idle_days = max((now - last_accessed_at).days, 0)
   ```

   - `created_at` 缺失或解析失败时，默认等于 `now`，即年龄为 0。
   - `last_accessed_at` 缺失或解析失败时，默认等于 `created_at`。
   - `age_days` 是 memory 存在了多少天。
   - `idle_days` 是多久没有被访问。
   - `max(..., 0)` 避免未来时间导致负数。

5. 计算时间衰减项

   ```python
   recency = exp(-idle_days / max(self.half_life_days, 1.0))
   age_penalty = exp(-age_days / max(self.half_life_days * 4, 1.0))
   ```

   默认 `half_life_days=30.0`。

   - `recency = e^(-idle_days / 30)`，越久没访问越接近 0。
   - `age_penalty = e^(-age_days / 120)`，越老越接近 0，但衰减比 recency 慢。
   - `max(..., 1.0)` 防止 half-life 被配置成 0 或负数时除零。

6. 读取业务权重字段

   ```python
   importance = float(memory.get("importance", 0.5) or 0.5)
   confidence = float(memory.get("confidence", 1.0) or 1.0)
   access_count = int(memory.get("access_count", 0) or 0)
   access_score = min(access_count / 10.0, 1.0)
   ```

   默认值：

   | 字段 | 缺失或 falsy 默认值 | 含义 |
   |---|---:|---|
   | `importance` | `0.5` | 业务重要性 |
   | `confidence` | `1.0` | 抽取或写入时的可信度 |
   | `access_count` | `0` | 被读取次数 |
   | `access_score` | `min(access_count / 10, 1)` | 访问次数归一化，10 次封顶 |

   注意：这里的 `or` 表示如果字段值是 `0`，也会回退到默认值。也就是说当前代码里 `importance=0` 会按 `0.5` 处理，`confidence=0` 会按 `1.0` 处理；只有非零低值如 `0.1`、`0.3` 会保留。

7. 加权求和

   ```python
   retention_score = (
       importance * 0.35
       + confidence * 0.20
       + access_score * 0.20
       + recency * 0.20
       + age_penalty * 0.05
   )
   ```

   公式写成一行是：

   ```text
   retention_score =
       0.35 * importance
     + 0.20 * confidence
     + 0.20 * access_score
     + 0.20 * exp(-idle_days / 30)
     + 0.05 * exp(-age_days / 120)
   ```

   权重合计是 `1.0`。其中：

   - `importance` 权重最大，决定这条 memory 是否业务上值得保留。
   - `confidence` 表示这条 memory 本身是否可信。
   - `access_score` 表示是否常被使用。
   - `recency` 表示最近是否还被访问。
   - `age_penalty` 是轻量年龄惩罚，不会单独决定归档。

8. 映射 action

   ```python
   if retention_score >= 0.7:
       return "keep"
   if retention_score >= 0.4:
       return "decay"
   return "archive"
   ```

   | 分数范围 | action | 后续事件 |
   |---|---|---|
   | `>= 0.7` | `keep` | 不发布事件 |
   | `>= 0.4` 且 `< 0.7` | `decay` | `MemoryDecayRequestedEvent` |
   | `< 0.4` | `archive` | 单条时 `MemoryArchiveRequestedEvent`，多条时 `MemoryConsolidationRequestedEvent` |

9. 返回四位小数和 reasons

   ```python
   retention_score=round(retention_score, 4)
   reasons=[
       f"importance={importance:.2f}",
       f"confidence={confidence:.2f}",
       f"access_score={access_score:.2f}",
       f"recency={recency:.2f}",
   ]
   ```

   - 实际参与 action 判断的是未四舍五入的 `retention_score`。
   - 写入事件 payload 的分数是四舍五入后的值。
   - `reasons` 目前不包含 `age_penalty`，所以审计里能看到主要因素，但看不到年龄项。

#### demo 数字例子

`lifecycle_demo.py` 里有三条 memory。

`mem_hot`：

```text
created_at = now - 5 days
last_accessed_at = now - 1 day
importance = 0.9
confidence = 0.95
access_count = 8
```

近似计算：

```text
access_score = 8 / 10 = 0.8
recency = exp(-1 / 30) ~= 0.967
age_penalty = exp(-5 / 120) ~= 0.959

retention_score =
  0.35 * 0.9
+ 0.20 * 0.95
+ 0.20 * 0.8
+ 0.20 * 0.967
+ 0.05 * 0.959
~= 0.906
```

结果：`>= 0.7`，action=`keep`，不发 mutation 事件，状态保持 `active`。

`mem_stale_1`：

```text
created_at = now - 180 days
last_accessed_at = now - 160 days
importance = 0.1
confidence = 0.4
access_count = 0
```

近似计算：

```text
access_score = 0
recency = exp(-160 / 30) ~= 0.0048
age_penalty = exp(-180 / 120) ~= 0.223

retention_score =
  0.35 * 0.1
+ 0.20 * 0.4
+ 0.20 * 0
+ 0.20 * 0.0048
+ 0.05 * 0.223
~= 0.127
```

结果：`< 0.4`，action=`archive`。

`mem_stale_2`：

```text
created_at = now - 120 days
last_accessed_at = now - 100 days
importance = 0.1
confidence = 0.3
access_count = 0
```

近似计算：

```text
access_score = 0
recency = exp(-100 / 30) ~= 0.0357
age_penalty = exp(-120 / 120) ~= 0.368

retention_score =
  0.35 * 0.1
+ 0.20 * 0.3
+ 0.20 * 0
+ 0.20 * 0.0357
+ 0.05 * 0.368
~= 0.121
```

结果：`< 0.4`，action=`archive`。

因为这次扫描里低分 archive memory 有两条：

```python
low_score_ids = [score.memory_id for score in scored if score.action == "archive"]
if len(low_score_ids) >= 2:
    publish(MemoryConsolidationRequestedEvent(...))
    return
```

所以 `mem_stale_1` 和 `mem_stale_2` 不会各自发布 archive 事件，而是合并进入自动整合。整合完成后，它们通过 `ConsolidationPolicy` 变为 `superseded`。

### 4.9 状态读取、迁移和字段 patch 全过程

对应代码：`memory/execution.py` 的 `MemoryStateMachine` 和 `MemoryMutationService`。

#### 当前状态如何判断

```python
def current_state(memory):
    if memory.get("deleted", False):
        return MemoryState.DELETED
    if memory.get("archived", False):
        return MemoryState.ARCHIVED
    return MemoryState(str(memory.get("state", "active")))
```

判断顺序很重要：

1. 只要 `deleted=True`，当前状态就是 `deleted`，即使 `state` 字段写着别的值。
2. 否则只要 `archived=True`，当前状态就是 `archived`。
3. 否则读取 `state` 字段。
4. `state` 缺失时默认是 `active`。

所以当前实现里布尔字段优先级高于 `state` 字符串字段。

#### 允许的状态迁移

```python
VALID_TRANSITIONS = {
    active: {active, deleted, archived, superseded},
    archived: {archived, deleted, superseded},
    superseded: {superseded, deleted, archived},
    deleted: {deleted},
}
```

展开成表：

| from | to active | to deleted | to archived | to superseded |
|---|---:|---:|---:|---:|
| `active` | 允许 | 允许 | 允许 | 允许 |
| `archived` | 不允许 | 允许 | 允许 | 允许 |
| `superseded` | 不允许 | 允许 | 允许 | 允许 |
| `deleted` | 不允许 | 允许 | 不允许 | 不允许 |

含义：

- `active -> active` 用于 decay：状态不变，只更新 `retention_score` 等 patch。
- `active -> deleted` 用于主动遗忘 soft delete。
- `active -> archived` 用于生命周期单条低分归档。
- `active -> superseded` 用于自动整合完成后的旧 source memory。
- `archived/superseded -> deleted` 允许后续彻底从可用语义里删除。
- `deleted` 是终态，只允许幂等地再次 `deleted`。
- 当前不支持恢复：`deleted -> active`、`archived -> active`、`superseded -> active` 都不允许。

#### 每种目标状态写哪些字段

`MemoryStateMachine.build_patch(target, extra_patch)` 先写通用字段：

```python
patch = {
    "state": target.value,
    "updated_at": now,
}
```

然后按目标状态补字段。

目标 `deleted`：

```python
{
    "state": "deleted",
    "updated_at": now,
    "deleted": True,
    "deleted_at": now,
    "archived": False,
}
```

目标 `archived`：

```python
{
    "state": "archived",
    "updated_at": now,
    "archived": True,
    "archived_at": now,
    "deleted": False,
}
```

目标 `superseded`：

```python
{
    "state": "superseded",
    "updated_at": now,
    "superseded_at": now,
    "deleted": False,
    "archived": False,
}
```

目标 `active`：

```python
{
    "state": "active",
    "updated_at": now,
    "deleted": False,
    "archived": False,
}
```

最后合并 `extra_patch`：

```python
if extra_patch:
    patch.update(extra_patch)
```

因此 decay 的真实写入是：

```text
target_state = active
extra_patch = {"retention_score": score}
```

最终 patch 近似为：

```python
{
    "state": "active",
    "updated_at": now,
    "deleted": False,
    "archived": False,
    "retention_score": 0.5234,
}
```

#### mutation service 如何逐条执行

`MemoryMutationService.handle_authorized()` 收到授权事件后逐条处理 `memory_ids`：

1. 读取目标状态

   ```python
   target_state = MemoryState(str(event.payload["target_state"]))
   extra_patch = dict(event.payload.get("patch", {}) or {})
   ```

   - `target_state` 必须是 `active/deleted/archived/superseded` 之一。
   - 不合法字符串会在构造 `MemoryState(...)` 时抛错。

2. 遍历 memory ids

   ```python
   for memory_id in event.payload.get("memory_ids", []):
       memory = self.memory_store.get_memory(str(memory_id))
   ```

   - 找不到 memory 时，不写 store。
   - 记录 rejected：`{"memory_id": ..., "reason": "memory_not_found"}`。

3. 计算当前状态并校验迁移

   ```python
   current_state = self.state_machine.current_state(memory)
   if not self.state_machine.can_transition(current_state, target_state):
       rejected.append({"reason": f"invalid_transition:{current}->{target}"})
       continue
   ```

   - 不合法迁移不会部分写字段。
   - 会发布 `MemoryMutationRejectedEvent`。

4. 构造 patch 并写入 store

   ```python
   patch = self.state_machine.build_patch(target_state, extra_patch)
   self.memory_store.update_memory(str(memory_id), patch)
   ```

   - `MemoryMutationService` 是事件驱动路径里的唯一状态写入口。
   - demo `MemoryStore.update_memory()` 会 `dict.update(patch)`，然后再覆盖一次 `updated_at=datetime.utcnow()`。

5. 记录 changed 和 transitions

   ```python
   changed.append(str(memory_id))
   transitions.append({
       "memory_id": str(memory_id),
       "from_state": current_state.value,
       "to_state": target_state.value,
   })
   ```

6. 发布结果事件

   如果至少一条成功：

   ```python
   MemoryStateChangedEvent(
       payload={
           "changed_memory_ids": changed,
           "target_state": target_state.value,
           "transitions": transitions,
           "source_event": event,
       }
   )
   ```

   每条失败单独发布：

   ```python
   MemoryMutationRejectedEvent(
       payload={
           "memory_id": ...,
           "reason": ...,
           "source_event": event,
       }
   )
   ```

#### 状态变化后的副作用

`memory/storage.py` 里的 `VectorStore` 监听 `MemoryStateChangedEvent`：

```python
if target_state in {"deleted", "archived", "superseded"}:
    self.delete(changed_memory_ids)
else:
    self.updated_ids.extend(changed_memory_ids)
```

因此：

| target_state | VectorStore 行为 |
|---|---|
| `active` | 记录到 `updated_ids` |
| `deleted` | 删除向量 |
| `archived` | 删除向量 |
| `superseded` | 删除旧 source memory 向量 |

`AuditStore` 订阅 `"*"`，所以所有事件都会进入审计日志，包括 scan、policy decision、mutation requested、state changed、consolidation completed/failed。

#### 主动遗忘旧路径和事件驱动路径的状态差异

旧 `MemoryForgetter.execute_forget()` 路径：

```text
preview_forget()
-> _final_execution_gate()
-> soft_delete()
-> invalidate_indices()
-> audit_forget()
-> ForgetResult
```

旧路径的 soft delete 写入：

```python
deleted = True
deleted_at = now
```

它主要兼容已有 store 接口，如 `mark_deleted()`、`update_memory()`、`upsert()`，不使用 `MemoryStateMachine`。

事件驱动 `MemoryForgetterAPI` / lifecycle / consolidation 路径：

```text
PolicyDecisionEvent
-> MemoryMutationRequestedEvent
-> MemoryMutationAuthorizedEvent
-> MemoryMutationService
-> MemoryStateMachine
-> MemoryStateChangedEvent
```

事件驱动路径会写 canonical `state` 字段，并同步维护 `deleted/archived/superseded_at` 等字段。后续如果 A 组统一 MemoryStore，建议以事件驱动路径的 `MemoryStateMachine` 语义作为 canonical 状态语义。

---

## 5. Preview / Confirmation / Execute

### Preview

```python
preview = api.preview_forget("forget all PDF export preferences")
```

实际行为：

```text
UserInputEvent
-> parse
-> match
-> policy
-> execution.blocked(status=preview)
-> ResultAggregator
-> ForgetPreview
```

不会修改 `MemoryStore`。

### 敏感信息确认

第一次调用：

```python
result = api.execute_forget("clear all password related memories")
```

如果命中敏感 scope，会返回：

```text
status = requires_confirmation
success = False
```

确认后调用：

```python
result = api.execute_forget(
    "clear all password related memories",
    confirmed=True,
)
```

此时才进入 mutation path。

---

## 6. Memory 状态机

当前 canonical 状态：

```text
active
deleted
archived
superseded
```

状态迁移由 `MemoryStateMachine` 控制。

| 当前状态 | 允许迁移到 |
|---|---|
| active | active / deleted / archived / superseded |
| archived | archived / deleted / superseded |
| superseded | superseded / deleted / archived |
| deleted | deleted |

说明：

- `deleted -> active` 当前不允许。
- `deleted -> deleted` 是幂等删除。
- `superseded` 用于 consolidation 后的旧 memory。

---

## 7. A/B/C/D 协作边界

### A 组：MemoryStore / 数据接入

A 组需要提供或兼容：

```python
list_active_memories() -> list[MemoryRecord]
get_memory(memory_id: str) -> MemoryRecord | None
update_memory(memory_id: str, patch: dict) -> None
upsert(memory: dict) -> None
```

当前 demo 版在 `memory/storage.py`。

对接注意：

- `MemoryMatcher` 只读 active memories。
- 真正写状态由 `MemoryMutationService` 统一调用。
- MemoryRecord 至少需要：
  - `memory_id`
  - `memory_type`
  - `content`
  - `state`
  - `deleted`
  - `archived`

生命周期建议字段：

```text
created_at
last_accessed_at
importance
confidence
access_count
ttl_expires_at
user_pinned
```

### B 组：Extractor / MemoryCandidate

B 组主要负责生成可入库的 memory candidate。

建议保证候选写入后能形成以下字段：

```text
memory_id
memory_type
content
confidence
metadata
source_events
```

B 组不需要直接调用 forgetter。

### C 组：Retriever / VectorStore

C 组 Retriever 推荐接口：

```python
retrieve(
    query: str,
    top_k: int = 100,
    scenario=None,
    memory_types: list[str] | None = None,
) -> list[RetrievalResult]
```

`RetrievalResult` 支持两种形式：

```python
{"memory": memory, "score": 0.91}
```

或直接返回 memory object/dict。

对接注意：

- Forgetter 侧仍会做二次过滤。
- retriever 返回的结果不会被直接删除。
- VectorStore 当前监听 `MemoryStateChangedEvent`：
  - `deleted / archived / superseded` 会删除 active vector。

### D 组：Forget / Evaluation

D 组负责：

- `ForgetCommand`
- `MatchResult`
- `PolicyDecision`
- `ForgetResult`
- Event-driven flow
- Forget evaluation
- Lifecycle/consolidation evaluation

---

## 8. Consolidation 逻辑说明

当前 consolidation 已经不是“低分 memory 直接 superseded”。

正确链路：

```text
低分 memory 多条
-> MemoryConsolidationRequestedEvent
-> MemoryConsolidator 创建 summary memory
-> MemoryConsolidatedEvent
-> PolicyEngine 允许 source memories superseded
-> MemoryMutationService 更新 source memory 状态
```

这样能保证：

- 旧 memory 被 supersede 前，已有 summary memory 承接信息。
- 原始 memory 的状态迁移仍走统一 policy/execution/mutation path。
- 后续可以替换 `DeterministicSummarizer` 为真实 LLM summarizer。

---

## 9. 当前 Demo

### Forget flow

运行：

```bash
python main.py
```

预期：

```text
success: True
status: success
deleted_memory_ids: ['mem_pdf_1', 'mem_pdf_2']
```

### Lifecycle flow

运行：

```bash
python lifecycle_demo.py
```

预期：

```text
mem_hot 保持 active
mem_stale_1 -> superseded
mem_stale_2 -> superseded
新增 summary_* memory，状态为 active
```

---

## 10. 当前已验证测试

当前测试覆盖：

- 旧 `MemoryForgetter` 软删除和审计
- event-driven forget flow
- preview 不写 store
- sensitive forget confirmation gate
- retriever 优先匹配
- retriever 结果二次过滤
- retriever 签名 fallback
- mutation rejected aggregation
- lifecycle consolidation
- scheduler session gate
- consolidation completion lock release

运行：

```bash
pytest tests -q
```

最近验证结果：

```text
40 passed
```

---

## 11. 设计原则总结

当前系统遵循以下原则：

1. 旧核心类型不重写
   - `ForgetCommand`
   - `MatchResult`
   - `ForgetResult`
   - enums

2. 新系统通过 EventBus 解耦
   - Parser 不直接调用 Matcher
   - Matcher 不直接调用 Policy
   - Policy 不直接写 Store
   - Execution 不直接写 Store

3. 写入路径集中
   - 状态变更必须经过：

   ```text
   PolicyEngine
   -> ExecutionController
   -> DeletionAuthority
   -> MemoryMutationService
   -> MemoryStateMachine
   -> MemoryStore
   ```

4. 对外调用保持简单

   ```python
   result = api.execute_forget("...")
   preview = api.preview_forget("...")
   ```

5. Consolidation 必须先产生 summary，再 supersede 原 memory。

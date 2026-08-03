# D-01 memory/forgetter.py 技术说明文档

## 0. ASCII 流程图中的函数职责说明

`memory/forgetter.py` 的主流程可以概括为：

```text
用户自然语言遗忘指令
        |
        v
+------------------------+
| parse_forget_command() |
+------------------------+
        |
        v
+----------------+
| ForgetCommand  |
+----------------+
        |
        v
+------------------+
| execute_forget() |
+------------------+
        |
        v
+------------------+
| _match_memories  |
| / Retriever      |
+------------------+
        |
        v
+----------------+
| matched Memory |
+----------------+
        |
        v
+----------------+
| soft_delete()  |
| Memory Store   |
+----------------+
        |
        v
+----------------------+
| invalidate_indices() |
| Vector Store         |
+----------------------+
        |
        v
+----------------+
| audit_forget() |
| Audit Log      |
+----------------+
        |
        v
+----------------+
| ForgetResult   |
+----------------+
```

各函数职责如下：

`parse_forget_command()`：负责把用户输入的自然语言遗忘指令转换为结构化 `ForgetCommand`。它会根据关键词规则识别遗忘范围，例如 PDF 导出偏好、项目知识、密码/凭证类敏感记忆，并生成后续检索需要的 `query`、`query_terms`、`memory_types` 和 `sensitive_only`。

`ForgetCommand`：不是函数，而是遗忘流程的结构化中间对象。它承接 `parse_forget_command()` 的解析结果，并作为 `execute_forget()` 的输入，避免后续执行流程直接依赖自然语言文本。

`execute_forget()`：遗忘流程的总控函数。它按照“匹配记忆 -> 软删除 -> 向量索引失效 -> 审计记录 -> 返回结果”的顺序编排完整流程，并把每个阶段的结果整理为 `ForgetResult`。

`_match_memories()`：负责根据 `ForgetCommand` 匹配相关记忆。如果系统中已经接入 C 组的 Retriever，则优先使用 Retriever 召回候选记忆；如果 Retriever 尚未接入，则回退到 `memory_store` 全量扫描，方便并行开发和 mock 测试。

`_match_with_retriever()`：负责对接检索模块接口，调用 `retriever.retrieve(query, top_k, scenario, memory_types)` 获取候选记忆。Retriever 偏向提高召回率，因此该函数还会继续做删除前安全过滤，包括 `deleted` 状态、`memory_type`、敏感记忆和关键词模糊匹配。

`soft_delete()`：负责执行软删除。它不会物理删除 Memory，而是维护 `deleted=True` 和 `deleted_at=datetime.utcnow()`。优先调用 A 组 Memory Store 的原生接口，例如 `mark_deleted()` 或 `update_memory()`；如果接口暂时不存在，则回退到对象/字典字段赋值。

`invalidate_indices()`：负责向量索引失效化。Memory 被软删除后，如果 Vector Store 中仍保留对应向量，被遗忘内容仍可能被向量检索召回。因此该函数会调用 `vector_store.delete(memory_ids)` 等接口同步删除索引。

`audit_forget()`：负责生成和持久化审计日志。审计日志记录 `who`、`when`、`what`，即执行者、执行时间、遗忘命令和被删除的 memory ids，用于隐私合规、误删追踪和后续 forgetting_eval 评测。

`ForgetResult`：不是函数，而是遗忘执行结果对象。它分别记录 `matched_memory_ids`、`deleted_memory_ids` 和 `invalidated_memory_ids`，用于判断匹配、删除和索引失效三个阶段是否一致。

---

## 1. 模块职责

`forgetter.py` 是 Agent Memory System 中负责“记忆遗忘生命周期管理”的模块。它不负责记忆抽取，也不负责底层数据库或向量库实现，而是协调 Memory Store、Retriever、Vector Store 和 Audit Log 完成用户遗忘请求。

在项目整体架构中，它处于记忆使用闭环的后半段：

```text
MemoryEvent / MemoryCandidate / MemoryRecord
        |
        v
Memory Store
        |
        v
Retriever / Vector Store
        |
        v
用户提出遗忘指令
        |
        v
MemoryForgetter
        |
        +--> Memory Store: soft delete
        |
        +--> Vector Store: invalidate index
        |
        +--> Audit Store: record forget operation
```

完整遗忘流程为：

```text
用户遗忘指令
        |
        v
parse_forget_command()
        |
        v
ForgetCommand
        |
        v
execute_forget()
        |
        v
匹配相关 Memory
        |
        v
soft_delete()
        |
        v
invalidate_indices()
        |
        v
audit_forget()
        |
        v
ForgetResult
```

因此，`forgetter.py` 的核心价值是让系统具备“可控遗忘”能力：既能按用户意图删除记忆，又能保证数据可审计、可恢复，并保持检索索引一致。

---

## 2. 需求对应分析

### 2.1 功能 1：自然语言遗忘命令解析

对应代码：

- `ForgetScope`
- `ForgetCommand`
- `parse_forget_command()`
- `_extract_project_name()`
- `_keywords_from_instruction()`

D-01 要求支持自然语言遗忘命令解析。当前实现采用关键词规则，不依赖 LLM，也不引入复杂 NLP 框架，适合 MVP 阶段快速验证。

`ForgetScope` 定义四类遗忘范围：

```python
PREFERENCE = "preference"
KNOWLEDGE = "knowledge"
SENSITIVE = "sensitive"
GENERIC = "generic"
```

`parse_forget_command()` 会将自然语言指令转换为 `ForgetCommand`。

示例一：

```text
忘记所有 PDF 导出的偏好
```

解析逻辑：

- 命中 `pdf / 导出 / export`
- 同时命中 `偏好 / preference / prefer`
- 生成偏好类遗忘命令

结构化结果：

```python
scope = ForgetScope.PREFERENCE
query = "pdf export preference"
query_terms = ["pdf", "导出", "export"]
memory_types = ["preference"]
sensitive_only = False
```

示例二：

```text
删除关于项目 X 的知识
```

解析逻辑：

- `_extract_project_name()` 从“项目 X”中提取项目名
- 命中 `知识 / knowledge`
- 生成知识类遗忘命令

结构化结果：

```python
scope = ForgetScope.KNOWLEDGE
query = "X"
query_terms = ["X", "项目 X", "project X"]
memory_types = ["knowledge"]
metadata = {"project": "X", "parser": "keyword_rule"}
```

示例三：

```text
清除所有密码相关的记忆
```

解析逻辑：

- 命中 `密码 / password / secret / token / 凭证 / credential`
- 开启敏感记忆过滤

结构化结果：

```python
scope = ForgetScope.SENSITIVE
query = "password secret credential"
query_terms = ["密码", "password", "secret", "token", "凭证", "credential"]
sensitive_only = True
```

如果不命中上述规则，则进入 `GENERIC` 模式，通过 `_keywords_from_instruction()` 去除“忘记、删除、清除、所有、关于、的、记忆”等动作词，保留可用于检索的关键词。

---

### 2.2 功能 2：模糊匹配记忆

对应代码：

- `_match_memories()`
- `_match_with_retriever()`
- `_matches_terms()`
- `_memory_text()`
- `SequenceMatcher`

自然语言遗忘指令通常不会和 Memory 内容完全一致。例如用户说：

```text
忘记 PDF 导出偏好
```

但记忆中可能保存为：

```text
user prefers PDF export
```

或者：

```text
以后导出文件都使用 PDF 格式
```

因此当前实现同时支持关键词匹配和模糊匹配。

匹配流程：

```text
ForgetCommand
     |
     v
是否存在 retriever.retrieve()
     |
  +--+----------------+
  |                   |
 是                  否
  |                   |
  v                   v
_match_with_retriever  遍历 memory_store
  |                   |
  v                   v
候选记忆              全量记忆
  |                   |
  +---------+---------+
            |
            v
过滤 deleted=True
            |
            v
过滤 memory_type
            |
            v
过滤 sensitive_only
            |
            v
_matches_terms()
            |
            v
最终 matched memories
```

`_matches_terms()` 的核心逻辑：

1. 将 memory 的 `content`、`text`、`summary`、`title`、`metadata` 合并为匹配文本。
2. 对每个 `query_term` 做归一化。
3. 如果关键词直接出现在 memory 文本中，则匹配成功。
4. 否则使用 `SequenceMatcher` 计算相似度。
5. 相似度超过 `fuzzy_threshold`，则认为匹配成功。

这样设计可以覆盖大小写差异、格式差异、轻微改写和中英文表达差异。

---

### 2.3 功能 3：软删除

对应代码：

- `soft_delete()`
- `_mark_deleted_with_store()`
- `_persist_memory()`
- `_set_field()`
- `_get_memory()`

D-01 要求不允许物理删除，必须使用软删除。

采用 Soft Delete 的原因：

- 避免误删后无法恢复。
- 保留审计证据。
- 不破坏 Phase 0 表结构。
- 支持后续 forgetting_eval 计算误删率、成功率。
- 保持数据生命周期可追踪。

软删除维护两个字段：

```python
deleted = True
deleted_at = datetime.utcnow()
```

执行流程：

```text
memory_ids
    |
    v
逐个 memory_id 处理
    |
    v
优先调用 memory_store.mark_deleted()
    |
    v
否则尝试 update_memory()
    |
    v
否则尝试 update()
    |
    v
仍无接口则修改对象/字典字段
    |
    v
记录 _last_deleted_memory_ids
```

正式系统中，优先使用 A 组 Memory Store 的原始接口。并行开发或 mock 测试中，如果 store 只是 dict/object，也能通过 fallback 完成软删除。

---

### 2.4 功能 4：向量索引失效化

对应代码：

- `invalidate_indices()`

Memory Store 中的记忆被软删除后，如果 Vector Store 中仍保留向量，那么被遗忘内容仍可能被向量检索召回。这会造成：

- 用户认为已经删除，但系统仍能检索。
- 敏感信息仍可能泄露。
- Memory Store 和 Vector Store 状态不一致。
- forgetting_eval 中的信息泄露率升高。

因此，删除 Memory 后必须同步失效向量索引。

当前支持的删除接口：

```python
delete(memory_ids)
delete_memory(memory_id)
delete_embeddings(memory_ids)
remove(memory_ids)
remove_embeddings(memory_ids)
```

其中 D-01 与 C-03 文档最匹配的是：

```python
vector_store.delete(memory_ids)
```

如果对接的是 C-02 的单条接口：

```python
delete_memory(memory_id)
```

代码会循环逐条删除。

---

### 2.5 功能 5：审计日志

对应代码：

- `AuditLog`
- `audit_forget()`

审计日志记录：

```python
action
command
actor
memory_ids
created_at
metadata
```

对应 D-01 要求中的：

```text
who: actor
when: created_at
what: command + memory_ids
```

为什么需要审计日志：

- 遗忘操作涉及隐私和合规，需要可追溯。
- 出现误删时，需要知道是谁、何时、基于什么指令删除了哪些记忆。
- 支持后续恢复、人工复核和责任定位。
- 为 D-07 forgetting_eval 提供评测数据。

`audit_forget()` 会优先写入 `audit_store`，如果没有独立审计存储，则尝试写入 `memory_store`。

支持接口：

```python
append_audit_log()
add_audit_log()
audit()
log()
```

---

## 3. 核心数据结构讲解

### 3.1 ForgetScope

`ForgetScope` 是遗忘范围枚举，用于表达用户想遗忘哪一类记忆。

字段说明：

`PREFERENCE`：偏好类记忆，例如 PDF 导出格式偏好、工具使用偏好。

`KNOWLEDGE`：知识类记忆，例如项目知识、工具经验、问题解决方案。

`SENSITIVE`：敏感记忆，例如密码、token、secret、凭证。

`GENERIC`：通用遗忘命令，适用于无法归入前三类的指令。

它的作用是让自然语言意图变成可执行的程序范围控制。

---

### 3.2 ForgetCommand

`ForgetCommand` 是自然语言解析后的结构化命令。

字段说明：

```python
instruction
```

原始用户指令，用于审计和复盘。

```python
query
```

面向 Retriever 的检索查询。例如 PDF 偏好命令会生成 `pdf export preference`。

```python
scope
```

遗忘范围，对应 `ForgetScope`。

```python
query_terms
```

本地匹配和二次过滤使用的关键词列表。

```python
memory_types
```

记忆类型过滤条件，用于限制删除范围，例如 `["preference"]` 或 `["knowledge"]`。

```python
sensitive_only
```

是否只删除敏感记忆。密码、token、凭证类命令会设置为 `True`。

```python
scenario
```

场景过滤字段，预留给 `HybridRetriever.retrieve(..., scenario=...)`。

```python
metadata
```

扩展信息，例如解析器类型、项目名、actor。

---

### 3.3 ForgetResult

`ForgetResult` 是遗忘执行结果。

它同时保存：

```python
matched_memory_ids
deleted_memory_ids
invalidated_memory_ids
```

原因是遗忘流程有三个关键阶段：

```text
匹配到了哪些记忆
        |
实际软删除了哪些记忆
        |
实际失效了哪些向量索引
```

这三者不一定永远相等。例如：

- 匹配成功，但 soft delete 失败。
- soft delete 成功，但 Vector Store 不可用。
- 向量索引接口异常。

分开记录可以帮助开发组快速定位问题，也便于后续评测遗忘成功率和索引失效完整性。

---

### 3.4 AuditLog

`AuditLog` 是遗忘操作审计记录。

字段说明：

```python
action
```

操作类型，目前为 `forget`。

```python
command
```

完整遗忘命令，包括原始指令和结构化解析结果。

```python
actor
```

执行者，即 who。

```python
memory_ids
```

被遗忘的记忆，即 what。

```python
created_at
```

操作发生时间，即 when。

```python
metadata
```

扩展信息，目前记录 `matched_count`。

---

## 4. 核心函数讲解

### 4.1 parse_forget_command()

输入：

```python
instruction: str
```

处理流程：

1. 使用 `normalize_text()` 归一化输入。
2. 判断是否为 PDF 导出偏好遗忘。
3. 判断是否为项目知识遗忘。
4. 判断是否为密码/凭证敏感记忆遗忘。
5. 若都不匹配，则进入 GENERIC 兜底解析。

输出：

```python
ForgetCommand
```

它的设计目标是把用户语言转换为后续系统可以稳定执行的结构化参数。

---

### 4.2 execute_forget()

`execute_forget()` 是总控函数。

流程：

```text
匹配
 ↓
删除
 ↓
索引失效
 ↓
审计
 ↓
结果返回
```

它执行：

1. `_match_memories(command)`
2. `memory_key(memory)` 提取 ID
3. `soft_delete(memory_ids)`
4. `invalidate_indices(memory_ids)`
5. `audit_forget(command)`
6. 返回 `ForgetResult`

每个阶段都有异常捕获，错误会进入 `ForgetResult.errors`，便于调用方和测试用例定位。

---

### 4.3 soft_delete()

负责软删除。

核心行为：

- 不物理删除 memory。
- 优先调用 store 原生接口。
- 维护 `deleted=True`。
- 维护 `deleted_at=datetime.utcnow()`。
- 记录成功删除的 memory ids。

该函数保证“遗忘”不是破坏性删除，而是可审计、可恢复的生命周期状态变更。

---

### 4.4 invalidate_indices()

负责同步删除向量索引。

执行条件：

- `memory_ids` 非空
- `vector_store` 存在

支持接口：

```python
delete
delete_memory
delete_embeddings
remove
remove_embeddings
```

它的目标是保证 Memory Store 与 Vector Store 一致，避免被软删除的记忆仍然通过向量检索被召回。

---

### 4.5 audit_forget()

负责创建审计日志并持久化。

它记录：

- 谁执行：`actor`
- 何时执行：`created_at`
- 删除了什么：`memory_ids`
- 基于什么命令：`command`
- 匹配数量：`matched_count`

该函数是隐私合规和误删追踪的关键。

---

### 4.6 _match_memories()

负责选择匹配策略。

如果存在 Retriever：

```python
self._match_with_retriever(command)
```

否则：

```python
遍历 memory_store
```

它会过滤：

- 已删除记忆
- 不符合 memory_type 的记忆
- 不符合 sensitive_only 的记忆
- 不符合 query_terms 的记忆

---

### 4.7 _match_with_retriever()

负责对接 C 组检索模块。

优先调用：

```python
retriever.retrieve(
    query=query,
    top_k=self.retrieval_top_k,
    scenario=command.scenario,
    memory_types=command.memory_types or None,
)
```

如果检索器不支持这些关键字参数，则降级为：

```python
retriever.retrieve(query, top_k=self.retrieval_top_k)
```

Retriever 返回候选结果后，Forgetter 仍会做删除前安全过滤。这一点很重要，因为检索是召回导向，而删除是高风险操作，必须更谨慎。

---

## 5. 设计亮点

### 5.1 与 Memory Store 解耦

`MemoryForgetter` 不直接操作 SQLite，不关心底层表结构。它通过注入的 `memory_store` 调用：

```python
mark_deleted()
update_memory()
update()
```

这符合 A 组 `memory/store.py` 的职责边界。

---

### 5.2 与 Vector Store 解耦

`invalidate_indices()` 不绑定 FAISS 或某个具体向量库，只依赖删除接口。

这使得后续无论使用 FAISS、内存向量库，还是其他向量服务，都可以通过适配方法接入。

---

### 5.3 支持 Retriever 检索

`_match_memories()` 优先使用 C 组 Retriever。这意味着遗忘命令可以复用：

- BM25 关键词检索
- 向量检索
- HybridRetriever
- 场景过滤
- memory type 过滤

---

### 5.4 支持模糊匹配

通过 `SequenceMatcher` 和字段聚合，代码可以匹配轻微改写、格式差异、中英文表达差异，提高遗忘召回率。

---

### 5.5 支持审计追踪

`AuditLog` 明确记录 who、when、what，是隐私合规、误删恢复和后续评测的基础。

---

### 5.6 支持并行开发

当前项目是四人协作模式，A/C 模块可能尚未完全合入。因此代码保留 fallback：

- 没有 Retriever 时扫描 Memory Store。
- 没有 Store 原生接口时修改对象字段。
- 没有独立 Audit Store 时尝试写入 Memory Store。

这符合任务文档中的“上游延期时，下游可用 mock 对象推进”。

---

### 5.7 容错性设计

`execute_forget()` 对软删除、索引失效和审计分别捕获异常，并写入 `ForgetResult.errors`。

这样即使某个环节失败，也可以返回结构化结果，而不是直接中断系统。

---

## 6. 与任务书验收点对照

### 6.1 验收点 1：遗忘命令解析准确率 ≥ 85%

当前实现覆盖任务卡明确给出的三类核心命令：

- PDF 导出偏好
- 项目 X 的知识
- 密码相关敏感记忆

每类都有明确关键词规则，且规则可解释、可测试。对于未覆盖表达，`GENERIC` 模式提供关键词兜底。

---

### 6.2 验收点 2：软删除不丢失数据

当前代码没有任何物理删除。

只维护：

```python
deleted = True
deleted_at = datetime.utcnow()
```

这保证原始数据仍保留，支持恢复、审计和评测。

---

### 6.3 验收点 3：审计日志完整

`AuditLog` 记录：

```text
who: actor
when: created_at
what: memory_ids + command
```

并通过 `audit_forget()` 写入审计存储或 Memory Store。

---

### 6.4 验收点 4：索引失效化无遗漏

`execute_forget()` 在软删除后立即调用：

```python
invalidate_indices(memory_ids)
```

同一批 `memory_ids` 会同步传给 Vector Store 删除接口，成功失效的 ID 会记录在：

```python
ForgetResult.invalidated_memory_ids
```

这使测试可以直接检查索引失效是否完整。

---

## 7. 本轮对话形成的实现与文档结论

本轮对话围绕 D-01 `memory/forgetter.py` 完成了以下工作和共识：

1. 先确认项目当前目录中只有 `evaluation/`、`tests/` 和架构文档，缺少实际 `memory/store.py`、`retrieval/`、`models/` 等模块。
2. 初版实现采用兼容式设计，通过 `memory_store`、`vector_store`、`audit_store` 注入完成软删除、索引删除和审计。
3. 读取 `Phase_1_并行开发任务安排表(1).docx` 后，明确 D-01 属于四人协作任务，可以按文档中的原始接口开发。
4. 代码随后调整为优先对接文档接口：
   - `retriever.retrieve(query, top_k, scenario, memory_types)`
   - `memory_store.mark_deleted(...)`
   - `vector_store.delete(memory_ids)`
5. 审计日志增强为显式记录 `actor`，满足 who/when/what 要求。
6. 后续根据代码评审需求，已在源码中为每个功能点补充中文注释，方便其他合作者理解职责边界。
7. 当前设计既对齐任务书接口，又保留 mock/fallback 能力，适合 Phase 1 并行开发。

---

## 8. 总结

`memory/forgetter.py` 是 Agent Memory System 中负责“遗忘能力”的核心模块。它将用户自然语言遗忘指令转换为结构化命令，并协调检索、存储、向量索引和审计模块完成完整遗忘闭环。

它在系统中的价值体现在四个方面：

Memory Lifecycle：让记忆从可用状态进入已删除但可追踪状态，完善记忆生命周期管理。

Privacy Protection：支持用户遗忘偏好、项目知识和敏感信息，降低隐私泄露风险。

Compliance：通过审计日志记录 who、when、what，使遗忘操作可追溯。

Retrieval Consistency：删除 Memory 后同步删除 Vector Index，避免被遗忘内容继续被检索召回。

整体来看，当前实现符合 D-01 的 MVP 要求：规则清晰、职责边界明确、支持并行开发、兼容文档接口，并为后续 D-07 `forgetting_eval.py` 的遗忘成功率、误删率和信息泄露率评测提供了基础。

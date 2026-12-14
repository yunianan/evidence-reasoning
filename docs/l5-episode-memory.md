# 第五层汇总与 Memory（EpisodeMemory）

本文说明本仓库新增的“第五层汇总与 Memory 存储”：一期诊疗结束时把整个周期压缩成
结构化 `EpisodeSummary`，写入 SQLite 数据库并同步到外部文档知识库，下一期创建会话时
自动召唤回来，作为 L2 访谈 Prompt 的**只读**输入。

L5 的入口位于 `layers/layer5/`，疗程汇总和持久化由 `memory/` 实现。单轮治疗回复的危害、边界和质量检查由 `layers/layer4/review/` 在放行前完成。

网页中的风险筛查、ASQ、BSSA和安全计划在正常对话中进行。L1最终要求紧急或专业转介时，系统在返回转介页面前，用一个SQLite事务保存L5安全中断摘要及完整对话。完整对话位于同一数据库的 `safety_referrals` 表，关联 `episode_memory`，包含逐条消息、消息时间、消息ID和本次L1安全评估结果。记录保留首次转介时的内容，重复保存保持幂等，按患者删除记忆时关联记录一并删除。

转介页面显示保存状态，提供“重试保存”和“查看对话记录”。`GET /v1/session/{session_id}/messages` 在核对浏览器Cookie后优先读取已保存的转介对话，可在Redis过期后使用。`POST /v1/session/{session_id}/save-referral` 可重试保存当前仍有效的转介会话。此功能沿用 `MEMORY_ENABLED` 和 `MEMORY_DB_PATH` 配置。

## 一、为什么需要它

诊疗流程由 L1 安全检查、L2 评估、L3 诊断及 L4 治疗与回复审核组成。L5 在疗程结束时汇总这些阶段的记录，回答以下问题。

1. **这一期诊疗最后得出了什么结论？** 访谈、量表、诊断、疗法和执行轮次散落在各层状态里。
2. **下一期能不能接着上次继续？** 会话是内存对象，进程退出即丢失。
3. **出了问题能不能追溯？** 需要能指回原始会话、证据节点、报告哈希和结束原因。

所以新增一条周期级链路：

```text
L1/L2/L3/L4 运行 → 会话结束
        ↓
EpisodeSummary（第五层汇总，确定性、无模型调用）
        ↓                    ↓
SQLite 数据库         外部文档知识库（每期 Markdown + JSONL 索引）
        ↓                    ↓
    下一期 create_session：召回 → 渲染 Prompt 块 → L2 只读上下文
```

## 二、代码结构

```text
memory/
├── schemas.py      # EpisodeSummary、EpisodeSafety/Intake/Diagnosis/... 与校验和
├── summarizer.py   # 从编排层状态生成汇总（不使用 LLM，结果可复现）
├── store.py        # SQLite 存储：episode_memory / audit / meta 三张表
├── documents.py    # 外部文档知识库：Markdown + episodes.jsonl + index.md
├── prompt.py       # 下期 Prompt 渲染（有界、明确“不是本轮事实”）
├── service.py      # 召回、落库、文档同步、文档重建
├── reindex.py      # python -m memory.reindex：从文档重建数据库
└── forget.py       # python -m memory.forget：按患者删除记忆
```

`EpisodeSummary` 是唯一的跨模块契约；换成 PostgreSQL/MySQL 时只需替换 `store.py`，
`service.py`、Prompt 渲染和编排器接口不变。

## 三、周期如何开始与结束

| 时机 | 编排器行为 |
|---|---|
| `create_session(session_id, patient_ref)` | 按 `patient_ref` 召回历史 → 计算本期 `cycle_index` → 把 Prompt 块放进 `PipelineSession.prior_memory` → 传给 `L2AssessmentService.create_session(prior_memory=...)` |
| 每轮 L4 | 记录 `l4_turns`（目标、技术、子阶段、是否重写）和 `l5_reviews`（是否通过、失败原因） |
| `end_session(session_id, reason=...)` | 生成汇总 → 写数据库 → 写外部文档 → 路由置为 `ENDED` |
| 会话终止（危机 / 模型失败 / 其他 `STOPPED`） | `_finish(terminal=True)` 自动落库一次，结束原因按 L1 状态映射为 `safety_stop` / `model_error` / `aborted` |
| 重复结束同一会话 | 按 `session_id` 幂等，不会重复写记录 |

`terminal` 自动落库失败不会改变会话结论：只追加内部标记
`memory_record_failed:<异常类型>`，患者可见回复不受影响。

## 四、EpisodeSummary 字段

分组字段（完整定义见 `docs/layer-schema-reference.md` 的“第五层汇总与 Memory”一节）：

| 分组 | 关键字段 | 用途 |
|---|---|---|
| 标识 | `episode_id`、`patient_ref`、`cycle_index`、`session_id` | 跨周期定位 |
| 时间 | `started_at`、`ended_at`、`created_at` | 周期边界 |
| 结束 | `termination`、`termination_detail`、`final_route` | 为什么结束 |
| 安全 | `safety.max_risk_level`、`crisis_seen`、`safety_flags`、`decision_paths` | 风险轨迹 |
| 评估 | `intake.chief_complaints`、`emotions`、`duration_days`、`scales`、`missing_dimensions` | 续接访谈 |
| 诊断 | `diagnosis.primary_code/label`、`therapy_type`、`plugins`、`verifier_routing` | 已复核结论 |
| 治疗 | `treatment.turns`、`techniques`、`goals`、`fallback_turns` | 执行轨迹 |
| 审核 | `review.reviewed_turns`、`passed_turns`、`last_fail_reasons` | L4 单轮审核统计 |
| 文本 | `narrative`、`key_facts`、`open_issues` | 人可读总结 |
| Prompt | `next_session_prompt` | 当期已渲染的下期 Prompt 块 |
| 追溯 | `trace.evidence_ids`、`report_hash`、`internal_flags`、`l2/l4_session_id` | 指回原始材料 |
| 完整性 | `checksum`（SHA-256 覆盖除自身外的全部字段） | 防篡改 / 防损坏 |

汇总是**确定性**的：不调用任何模型，只读取编排层已确认的状态，因此同样输入必然得到
同样摘要；`narrative` 由模板生成，便于回归测试。

## 五、数据库

默认路径：`artifacts/memory/episode_memory.sqlite3`（可用 `MEMORY_DB_PATH` 覆盖）。

```sql
CREATE TABLE episode_memory (
  episode_id TEXT PRIMARY KEY,
  schema_version TEXT NOT NULL,
  patient_ref TEXT NOT NULL,
  session_id TEXT NOT NULL,
  cycle_index INTEGER NOT NULL,
  started_at TEXT NOT NULL,
  ended_at TEXT NOT NULL,
  termination TEXT NOT NULL,
  summary_json TEXT NOT NULL,   -- 完整 EpisodeSummary（含 checksum）
  summary_text TEXT NOT NULL,
  checksum TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
-- 唯一索引 (patient_ref, cycle_index)
-- 普通索引 (patient_ref, ended_at DESC)、(session_id)
```

- 记录**不可静默改写**：同一 `episode_id` 内容变化或同一患者同一周期换了 episode，
  会抛 `MemoryConflictError`。
- 读取时重算校验和；被篡改或损坏的记录抛 `MemoryIntegrityError`，不会带着错误内容进入 Prompt。
- `episode_memory_audit` 记录 `saved` / `deleted_patient` 事件；`memory_meta` 保存 Schema 版本。

## 六、外部文档知识库

默认目录：`artifacts/memory/documents/<患者目录>/`（可用 `MEMORY_DOC_DIR` 覆盖）。

```text
artifacts/memory/documents/
└── patient-a/                      # patient_ref 原样可用时用原名，否则 p-<hash16>
    ├── episodes.jsonl              # 一行一期，含 checksum，可重建数据库
    ├── index.md                    # 周期索引
    └── episodes/
        └── EP-0001-xxxxxxxx.md     # 人可读的整期总结（含“下一期 Prompt 输入”）
```

- JSONL 是“事实来源副本”，`EpisodeMemoryDocuments.hydrate(store)` 可从文档完整重建数据库；
  CLI 为 `python -m memory.reindex`。
- 写入是原子的（临时文件 + `os.replace`）。
- 数据删除：`python -m memory.forget --patient <ref> --yes` 同时删数据库记录和文档目录。

## 七、Prompt 注入与使用规则

`memory/prompt.py` 渲染如下结构（默认最多 3 期、最多 1800 字符，超出时丢弃最旧的行）：

```text
【跨周期诊疗记忆｜只读参考】
以下是既往诊疗周期的结构化记录，仅用于保持连续性、避免重复询问，并温和核对变化。
它们不是本轮患者事实，不得写入证据节点，也不得覆盖 L1 安全结论或本轮患者原话；
如果与本轮陈述冲突，以本轮患者原话为准。不要向患者复述记录编号或量表分数细节。
- 第1期（2026-11-13 结束，患者结束本次会话）：主诉 情绪低落、…；量表 PHQ-9=14（中度）；…
使用要求：只把这些记录当作背景；需要引用时先以本轮提问请患者重新确认，
确认后再由 L2 证据规则写入患者画像。
```

注入点只有一处：`L2AssessmentService._response_context()` 的 `prior_memory` 字段，
最终进入 `build_mi_response_prompt()` 的 `context`。同时：

- `L2SessionState.prior_memory` 保存同一份只读上下文，便于开发者画像与追溯；
- `L2AssessmentService._analysis_context()` **刻意不包含** `prior_memory`，因此记忆不可能被
  语义抽取模型当成患者事实，也就不可能生成 `EvidenceNode`；
- L2 提示词规则第 11 条明确：记忆不得写入 evidence、不得复述量表分数/诊断措辞/内部编号、
  冲突时以本轮患者原话为准。

## 八、编排器与终端接口

```python
pipeline = FiveLayerOrchestrator()                       # Memory 默认启用
outcome = pipeline.create_session(patient_ref="patient-a")
...
pipeline.end_session(session_id, reason="patient_exit")  # 生成并保存本期总结

pipeline.get_episode_summary(session_id)                 # EpisodeSummary | None
pipeline.list_patient_episodes("patient-a")              # 历史各期
pipeline.get_memory_recall("patient-a")                  # MemoryRecall（含 Prompt 文本）
pipeline.get_memory_document_path(session_id)            # 外部文档路径（开发者专用）
```

终端入口 `main.py` 新增命令：`/memory`（记忆库状态）、`/summary`（本期总结）、
`/end`（结束并保存）。`/exit` 也会先保存本期总结。

网页点击「结束本期」调用 `POST /v1/session/{session_id}/end`。开始下一期时，后端使用同一浏览器的持久 Cookie 找到既往疗程摘要。

`patient_ref` 解析顺序：`create_session(patient_ref=...)` → 环境变量 `MEMORY_PATIENT_REF`
→ `local-patient`。它应当是医院内部的患者假名标识，不要写真实姓名。

## 九、配置

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `MEMORY_ENABLED` | `true` | 关闭后不读不写 Memory，其余流程不变 |
| `MEMORY_DB_PATH` | `artifacts/memory/episode_memory.sqlite3` | SQLite 文件路径（相对路径按当前工作目录） |
| `MEMORY_DOC_DIR` | `artifacts/memory/documents` | 外部文档根目录 |
| `MEMORY_PATIENT_REF` | `local-patient` | 终端入口未显式传入时的患者标识 |

## 十、验证

```powershell
& '.\.venv\Scripts\python.exe' -m pytest tests/test_episode_memory.py -q
& '.\.venv\Scripts\python.exe' -m pytest tests/test_orchestrator_memory.py -q
& '.\.venv\Scripts\python.exe' -m pytest -q
```

覆盖点：校验和与防篡改、周期唯一性与不可覆盖、文档写入/读取/重建、Prompt 长度上界与
只读声明、从编排器生成汇总、危机自动 `safety_stop`、跨期召回、记忆不进入证据。

## 十一、可追溯性与隐私

- 每条记忆都带 `trace`：L2/L4 会话 ID、证据节点 ID、L3 报告哈希、内部标记。
- 数据库与文档都带同一 `checksum`，任一侧被改动都会在校验时被拒绝。
- 记忆不含原始对话全文，只保留结构化浓缩字段；文档与数据库均位于 `artifacts/memory/`，
  已在 `.gitignore` 中忽略，按医疗数据管理。
- 删除能力按患者粒度提供（数据库 + 文档）。

## 十二、已知限制

- 网页已接入结束疗程和下一期召回。疗程历史查询由编排器提供，尚无对应网页入口。
- SQLite 适合单机原型；多实例部署需要换成共享数据库，并保持 `EpisodeSummary` 契约不变。
  单进程中，保存时重新核对周期编号并串行同步文档。
- 记忆当前只注入 L2 访谈 Prompt；若后续要在 L4 治疗 Prompt 中使用，应复用同一
  `prior_memory` 块并同样标注“不是本轮事实”。
- Prompt 记忆是有界摘要，不替代完整病历；需要更细的检索时可在 `episodes.jsonl` 上再加向量索引。

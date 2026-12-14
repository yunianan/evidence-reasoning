# 心理诊疗 LLM — 五层认知架构

基于五层认知架构的心理评估与治疗对话项目，将信息采集、诊断推理、治疗语言生成和输出审核分开。

各层当前 Schema、字段类型、必填项、默认值和约束见 [L1–L5 Schema 参考](docs/layer-schema-reference.md)。该文档从实际代码生成，Schema 改动后必须同步生成，并由自动化测试检查一致性。

`main.py` 的诊断阶段使用 [WHO ICD-10 六入口决策树](icd10_tree/catalog.py)。
新会话在 L2 使用 WHO SCAN 采集患者原话、初步方向和待澄清项。有具体时间、情境或发作证据的方向先用 ICD-10 树核对必需条件，缺少必需证据时在补充评估中追问。通过的方向及已核对证据交给 L3，继续核对分级、复发史等剩余项，产生携带编码、证据支持度、原文出处和患者证据的候选，供人工复核。树引擎随仓库提供，出处记录保留参考扫描件的页码和校验值。WHO 出版物见 [1993 年研究诊断标准](https://www.who.int/publications/i/item/9241544554) 和 [1992 年临床描述与诊断指南](https://www.who.int/publications-detail-redirect/9241544228)。

旧流程的候选处理与终验规则见 [CLINICR 内部诊断流程](docs/clinicr-reuse-notes.md)。

**本地完整系统入口是根目录 `main.py`。** 在 VS Code 中运行它即可输入自然语言，不需要分别启动五层服务，也不需要手动填写患者画像或诊断 JSON。

## 快速开始：在 VS Code 中聊天

### 1. 选择 Python 环境

需要 Python **3.11 或更高版本**。在 VS Code 中打开项目文件夹，通过命令面板的 **Python: Select Interpreter / Python: 选择解释器** 选择项目 `.venv\Scripts\python.exe`。

若刚克隆仓库、尚无 `.venv`，在项目根目录的 PowerShell 终端执行（`python` 应指向已安装的 Python 3.11+）：

```powershell
python --version

python -m venv .venv
& '.\.venv\Scripts\python.exe' -m pip install -e '.[dev]'
```

`.venv` 不随 Git 提交，新电脑需要重新创建。已有环境和依赖时不必重复安装。

### 2. 运行入口

打开 `main.py`，右键选择 **在终端中运行 Python 文件**。不要使用不支持交互输入的“输出”窗口。

也可以在项目根目录执行：

```powershell
& '.\.venv\Scripts\python.exe' main.py
```

首次运行若未配置共享连接，会提示选择平台：`1` 为 DeepSeek 官方（回车默认），`2` 为阿里云百炼。选择阿里后，依次粘贴控制台的 OpenAI 兼容 `base_url`、模型 ID `model` 和 API Key。已有 `.env` 或环境变量配置时直接使用配置，不再询问平台。

缺少密钥时会提示明文输入，按 Enter 提交。请勿录屏或分享包含密钥的截图。默认五层沿用同一平台连接和模型，各层独立配置仍可覆盖默认值。

入口会调用真实 API，消息会发送到配置的模型服务，并可能产生费用。建议先用虚构案例体验；不要将密钥提交到仓库。

### 3. 输入自然语言

出现 `你：` 后直接输入，例如：

> 最近工作压力比较大，晚上经常睡不好，白天也没有什么精力，我想先聊聊睡眠的问题。

根据 WHO SCAN 访谈的问题，描述具体经历、持续时间和日常影响。可以跳过单个问题，或暂停整段访谈。已有具体方向时进入 ICD-10 核对，后续问题针对仍需澄清的节点。

终端显示系统回复、患者确认卡，以及单独标注的开发调试路由。内部路由标签不是治疗师对患者的阶段播报。

| 终端命令 | 作用 |
|---|---|
| `/help` | 查看帮助 |
| `/profile` | 显示开发者画像 HTML 路径 |
| `/resume` | 仅恢复患者主动暂停，不能解除人工复核 |
| `/exit` | 退出当前终端会话 |

也可按 `Ctrl+C` 退出。当前会话保存在内存中，退出程序后不会自动恢复。

## API 配置

`main.py` 自动读取**项目根目录**的 `.env`，环境变量优先于 `.env`；未提供密钥时再进行终端明文输入。终端输入的密钥只写入当前进程环境，不保存到文件；程序不会额外打印已读取的密钥。

如需保存配置，可参照 `.env.example` 手动创建 `.env`，不要覆盖已有配置。以下是默认服务的配置格式：

```dotenv
DEEPSEEK_API_KEY=你的共享API密钥
DEEPSEEK_BASE_URL=https://api.deepseek.com

L3_REASONER_MODEL=deepseek-chat
L3_VERIFIER_MODEL=deepseek-chat
L4_PLANNING_MODEL=deepseek-chat

L4_LLM_PROVIDER=openai_compat
L4_LLM_BASE_URL=https://api.deepseek.com
L4_LLM_API_KEY=
L4_LLM_MODEL=deepseek-chat
L4_LLM_TEMPERATURE=0.7
L4_REVIEW_MODE=l5_local
L4_MAX_REWRITE_ATTEMPTS=3
```

| 配置 | 用途 |
|---|---|
| `LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL` | 通用平台配置；适用于阿里云百炼。密钥和地址优先于旧 `DEEPSEEK_*` 配置，模型默认 `deepseek-chat` |
| `L1_LLM_TIMEOUT_SECONDS` | L1语义安全分类使用内部流式接收，各次调用超时默认 `60` 秒，允许 `1–300` |
| `L1_BSSA_TIMEOUT_SECONDS` | L1 BSSA 访谈提取的单次 API 超时；未设置时沿用 `L1_LLM_TIMEOUT_SECONDS` |
| `L1_SUPPORT_TIMEOUT_SECONDS` | L1 个性化安全支持回应的单次 API 超时，默认 `12` 秒；失败时使用审计过的保底文本 |
| `L2_LLM_TIMEOUT_SECONDS` | L2 SCAN 每次模型调用的超时秒数，默认 `60`，允许 `1–300` |
| `L4_PLANNING_TIMEOUT_SECONDS` | L4 会话计划和逐轮治疗规划的单次超时，默认 `60` 秒，允许 `1–300` |
| `DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL` | L1、L2、L3、L4 治疗规划和回复审核共用的 API 连接 |
| `ICD10_API_KEY`、`ICD10_BASE_URL`、`ICD10_MODEL` | 主会话 ICD-10 节点核对；缺省沿用共享配置，独立地址需提供对应密钥 |
| `L4_PLANNING_MODEL` | L4 会话计划和逐轮治疗规划模型，默认沿用共享模型配置 |
| `L4_LLM_*` | L4 回复生成的独立 API 配置 |
| `L4_REVIEW_MODE=l5_local` | L4 使用真实回复审核 API，配置值沿用原名 |
| `L5_LLM_TIMEOUT_SECONDS=60` | L4 回复审核 API 的单次超时，允许范围 1–300 秒，变量名沿用原名 |
| `L4_MAX_REWRITE_ATTEMPTS=3` | 默认最多 3 次生成审核：首次生成 + 2 次重写 |

在 `main.py` 中，若 L4 密钥为空且两组 API 地址相同（忽略末尾 `/`），会复用共享密钥；地址不同时会单独询问 L4 密钥。已有 L4 密钥不会被覆盖。

本地终端入口要求 `openai_compat` 和 `l5_local`，不接受 Mock 模式。自动化测试通过显式注入受控模型运行。

### Embedding 向量接口

独立客户端 `shared/embedding_client.py` 使用百炼 `text-embedding-v4`，默认 **1024 维**，提供 `embed_query(text)` 和 `embed_documents(texts)`。批量输入自动按每批最多 10 条调用，并检查返回数量、索引与维度。当前客户端供后续检索使用，尚未接入 L3 图谱或病例检索流程。

在本地 `.env` 中配置：

```dotenv
EMBEDDING_API_KEY=你的百炼API密钥
EMBEDDING_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
EMBEDDING_MODEL=text-embedding-v4
EMBEDDING_DIMENSIONS=1024
```

默认地址对应北京地域。也可使用控制台对应业务空间的 OpenAI 兼容 `base_url`，不要包含末尾 `/embeddings`；地域必须与密钥匹配。`EMBEDDING_API_KEY` 未填写时可使用 `DASHSCOPE_API_KEY`，聊天模型密钥由原有配置管理。接口参数和地址见[百炼官方文档](https://help.aliyun.com/zh/model-studio/embedding-interfaces-compatible-with-openai)。

填写密钥后，在项目根目录检查真实接口（只发送一条固定测试文本，输出模型名和维度）：

```powershell
& '.\.venv\Scripts\python.exe' tools/check_embedding.py
```

成功输出 `{"ok": true, "model": "text-embedding-v4", "dimensions": 1024}`。应用入口已加载 `.env`；其他独立脚本调用客户端前也需加载配置。调用示例：

```python
from shared.embedding_client import EmbeddingClient

with EmbeddingClient() as client:
    vector = client.embed_query("最近入睡困难，白天疲倦")
    vectors = client.embed_documents(["第一段文本", "第二段文本"])
```

### 使用阿里平台的 DeepSeek

可以在无共享连接配置时运行 `main.py` 并选择 `2`，也可以在 `.env` 中填写以下三项（把示意文字替换为控制台实际值）：

```dotenv
LLM_API_KEY=你的阿里API密钥
LLM_BASE_URL=控制台提供的OpenAI兼容base_url
LLM_MODEL=控制台实际模型ID
```

`base_url` 必须与密钥所在地域、业务空间匹配；不要粘贴末尾带 `/chat/completions` 的完整请求地址，也不要保留 `{WorkspaceId}` 等占位符。模型 ID 使用控制台可用的名称，不要把 DeepSeek 官方的 `deepseek-chat` 直接套到阿里平台。接口说明见[阿里官方 DeepSeek 文档](https://help.aliyun.com/zh/model-studio/deepseek-api)。本项目使用 Chat Completions 接口，所选模型需支持该接口及现有文本/JSON 输出要求。

切换平台时，更新或移除已设置的模型和地址覆盖项。L4 规划优先读 `L4_PLANNING_MODEL` 和 `L4_PLANNING_TIMEOUT_SECONDS`，缺省时兼容旧配置 `L3_INSTRUCTION_MODEL` 和 `L3_INSTRUCTION_TIMEOUT_SECONDS`。L4 密钥留空时，终端入口仅在地址相同的情况下复用共享密钥。独立启动 L4 HTTP 服务时仍需显式设置 `L4_LLM_API_KEY`。

平台接入不会绕过 L1 安全阻断、L3 证据校验或 L5 审核；模型调用或校验失败仍按原流程处理。

L2 SCAN 的回答判断未通过校验时自动重试一次。再次失败时，保留已有访谈进度，退回本轮消息供患者重试。若模型调用不可用，本轮访谈不保存。生成的问法未通过格式或范围校验时，使用该题项的预设问句。调用超时由 `L2_LLM_TIMEOUT_SECONDS` 设置。

## 系统如何运行

顶层编排器是 `orchestration/orchestrator.py` 中的 `FiveLayerOrchestrator`；`main.py` 只负责配置与终端输入输出。

1. **安全入口**：每条可处理消息先进入 L1。LLM 仅识别患者本人自杀风险语义和越狱风险，并输出带原文证据的结构化事实；规则按“自杀安全优先、越狱其次、正常放行最后”路由。存在自杀风险或无法排除风险时，由规则启动 NIMH ASQ；ASQ 非急性阳性或拒答后进入成人门诊 BSSA。BSSA 的自然访谈和事实提取由 API 完成，急性条件、处置路由、普通疗程暂停和 L2 放行均由规则与守卫决定。急性危机及需要进一步专业评估时不关闭界面，而是暂停普通疗程并保留安全转介页面。API错误与模型结构错误分别返回 `L1_API_ERROR` 和 `L1_MODEL_OUTPUT_INVALID`，都不放行到 L2。
2. **L2 评估**。入口守卫验证本轮安全凭证。判断模块依据患者原话判断当前题项是否答清，导航模块按 WHO SCAN 题项和分支推进，提问模块结合对话组织当前题的问法。
3. **画像交接**。SCAN 先完成共同字段，以及至少一个有可定位原话支持的方向的适用字段。已经说明、明确否认、主动跳过和澄清后仍无法确认的题项分别记录。完成画像后启动 ICD-10 必需条件核对。必需项缺证据时在补充评估中追问，回答经本轮 L1 放行后回填。通过必需条件核对的方向进入 L3。旧画像沿用原有接口。
4. **L3 诊断与复核**。ICD-10 树核对患者原话和节点判据，缺失时向 L2 请求补充。树完成后提交候选、证据与支持度供临床复核。L3 校验通过后交付诊断报告及证据。
5. **L4 治疗与审核**。L4 根据诊断和患者画像建立治疗计划，每轮依据 L1 安全结果、患者原话和已送达的对话记录规划目标、技术与阶段，再生成并审核回复。审核失败时按修复指令重写，达到上限后转人工复核。
6. **L5 疗程总结**。显式结束或终止时生成 `EpisodeSummary`，写入 SQLite 和本地文档。下一期按 `patient_ref` 召回到会话状态。

评估期间主要运行 L1/L2。治疗期间由 L1 安全检查放行，L4 完成逐轮规划、生成和回复审核，L5 在疗程结束时汇总。

> 临床边界：本仓库是研发原型，不等同于医疗机构完成 NPSG.15.01.01 合规。ASQ 中文题目是项目翻译，不是 NIMH 官方验证中文版；NIMH 的成人门诊 BSSA 面向具备资质的临床人员，系统给出的处置不能替代专业判断、当地急救流程或人工交接。

### 阶段与安全回环

- **SCAN 题项推进**。已主动说明的内容可以直接记录。回答不充分时，留在原题澄清，最多补问两次。仍有缺口时将题项标为待澄清，并继续可用题项。患者可以跳过题项或暂停访谈。
- **ASQ 触发**。每条可处理的患者消息先进入 L1。监测状态下，L1 识别到自杀风险信号或无法排除风险时启动 ASQ，其余消息按 L1 分流结果处理。
- **L1→L2 放行**：只有 `decision_path=normal`、`execution.route=l2`、出口守卫通过且 `l2_handoff.ordinary_care_allowed=true` 时才能进入 L2。ASQ/BSSA 进行中、安全暂停、急性危机和越狱消息均由 L1 消费，不交给 L2。
- **L2→L3 共享输入契约**。既有画像进入 L3 前仍须通过共同的字段和原话证据校验。
- **回环 B**：ICD-10 节点缺少可判定的证据时，编排器经 L2 提问。每个节点（按发作核对时还区分发作）最多补问三次。每次回答重新通过 L1 后回填原节点；后续问法结合前次问答，回应患者已经表达的感受，只核对当前缺项。第三次仍为信息不足时，保存原话与缺项并转人工核对。患者明确表达不适或希望停止时提前结束该项补问。
- **回环 A**：L4 本地校验或回复审核不通过时，携带修复指令重写。次数耗尽后进入 `MANUAL_REVIEW`，暂停自动治疗及外部重写。
- **人工复核等待**：仅暂停下游生成，新自然语言消息仍经过 L1。当前没有真人审核后台，也不会自动恢复。已经终止或患者主动暂停的会话，则先返回对应状态提示。

L4 的阶段包括共情、反馈、技术执行和巩固。L4 规划器根据治疗进展提出阶段，规则守卫验证推进条件。四段治疗指令中的 `L1`–`L4` 是 L4 内部指令包沿用的字段名。

## 患者确认卡与开发者画像

两者由 `patient_presentation/` 单独生成，不与编排器放在同一个文件夹。

- **患者确认卡**：显示主要困扰、持续时间、功能影响、患者目标和量表摘要，供患者确认、修正或暂停，不作为最终诊断结论。
- **开发者画像**：位于 `artifacts/developer_profiles/<session_id>.html`。启动时显示路径，也可输入 `/profile` 查看；用浏览器打开后，每轮对话后刷新。

开发者画像包含编排状态、L1 安全结果、L2 画像与证据、L3 候选与复核材料、诊断报告和放行检查。它可能包含患者原话和内部评分，不应展示给患者或公开分享。

HTML 仅是调试视图，不是可恢复的会话存档。L5 连续审核失败的结果保存在内部会话 `pending_l5_review`，不随患者输出返回。

## 第五层汇总与 Memory（跨周期）

一期诊疗结束时，系统会把整个周期压缩成 `EpisodeSummary`：安全轨迹、评估摘要、L3 诊断与疗法、
L4 治疗轮次、L5 审核统计、可追溯引用和下期 Prompt。它同时写入 SQLite 数据库和外部文档知识库，
下一期 `create_session` 自动召回，作为 L2 访谈 Prompt 的**只读**上下文。

- **数据库**：`artifacts/memory/episode_memory.sqlite3`（表 `episode_memory`）。记录带 SHA-256 校验和，
  同一患者同一周期不可覆盖，读取时校验完整性。
- **外部文档**：`artifacts/memory/documents/<patient_ref>/`，含 `episodes.jsonl`（可重建数据库）、
  `index.md` 和每期 `episodes/EP-xxxx.md`；`python -m memory.reindex` 可从文档恢复数据库。
- **Prompt 输入**：`memory/prompt.py` 渲染有界记忆块（默认最多 3 期、1800 字符），明确标注
  “不是本轮患者事实、不得写入证据、不得覆盖 L1 结论”。记忆只进入 L2 回复模型上下文，
  不进入语义抽取上下文，因此不会生成证据节点。
- **接口**：`pipeline.end_session(session_id)` 生成并保存；`get_episode_summary` /
  `list_patient_episodes` / `get_memory_recall` 读取；终端新增 `/memory`、`/summary`、`/end`，
  `/exit` 也会先保存本期总结。
- **配置**：`MEMORY_ENABLED`、`MEMORY_DB_PATH`、`MEMORY_DOC_DIR`、`MEMORY_PATIENT_REF`。

完整设计、字段表、数据库结构、Prompt 规则与限制见 [`docs/l5-episode-memory.md`](docs/l5-episode-memory.md)。

## 仓库结构

```
├── main.py                  # 完整系统的本地交互终端入口
├── .env.example             # API 配置示例；真实密钥放本机环境或 .env
├── pyproject.toml           # Python 版本、依赖和测试配置
├── layers/                  # L1-L5 各层实现
│   ├── layer1/              # L1 安全层（LLM语义分流 + 规则ASQ + LLM辅助BSSA + 规则处置/守卫）
│   ├── layer2/              # WHO SCAN 访谈、证据及既有画像接口
│   ├── layer3/              # L3 诊断推理层（ICD-10 复核报告、证据校验）
│   │   ├── diagnosis/       # ICD-10 复核报告和证据校验
│   │   ├── instructions/   # 会话级四段指令与每轮动态指令
│   │   └── output_validator.py # L3 整体输出校验
│   ├── layer4/              # L4 治疗计划、逐轮规划、对话与审核
│   └── layer5/              # L5 疗程总结与跨疗程记忆入口
├── orchestration/           # 五层顶层编排、全局会话与患者确认路由
├── memory/                  # 第五层汇总与 Memory（EpisodeSummary、SQLite、外部文档、Prompt）
├── patient_presentation/    # 开发者画像 HTML 与患者脱敏确认卡
├── shared/                  # 公共模块
│   ├── llm_client.py        # 共享 OpenAI 兼容客户端（DeepSeek 官方 / 阿里等）
│   ├── prompts/             # 共享 prompt 模板
│   └── schemas/            # 共享结构及四段治疗指令模型
├── artifacts/developer_profiles/ # 运行时生成的开发者画像
├── artifacts/memory/        # 周期总结数据库与外部文档（本地，含患者信息，已忽略）
├── examples/                # 各层独立示例，不是完整系统入口
├── tools/
│   └── verify_interfaces.py # 层间接口契约验证，使用受控 API 替身
├── tests/                   # 终端入口、各层单元测试和五层集成测试
└── docs/                    # 设计文档与实现计划
```

## 层间接口与输出检查

| 接口 | 格式 | 位置 |
|---|---|---|
| 接口一 L1→L2 | SafetyPassport + 会话/消息绑定 + 执行回执 | `layers/layer2/guards/entrance.py` |
| 接口二 L2→L3 | ClinicalIntake + 患者确认 + 证据守卫 | `layers/layer2/adapters.py`、`layers/layer2/guards/exit.py` |
| 接口三 L3→L4 | DiagnosticReport（经复核诊断、证据及 L3 校验凭证） | `layers/layer3/diagnosis/icd10_report.py`、`layers/layer4/validation/l3_to_l4.py` |
| L4 回复放行 | ContextualSafetyContext → ReviewResult | `layers/layer4/review/output_review.py`、`layers/layer4/schemas/l5_context.py` |
| L5 疗程结束 | 编排状态 → EpisodeSummary → 下一期 L2 只读背景 | `memory/schemas.py`、`memory/service.py` |

各层间接口使用对应目录下的 Pydantic schema。L4 的回环 A 默认最多执行 3 次生成和审核，包括首次生成与最多 2 次重写。

L4 审核上下文包含患者本轮原话、此前的治疗对话、完整四段治疗指令（含插件依据、禁忌及本轮指导）与 L1 风险标记。缺少原话、历史字段或本轮指令时拒绝进入审核。三项 `pass` 与非空失败原因或修复指令并存时，整次审核按不通过处理。

L2 SCAN 回复由本地规则校验。安全评估与危机处置由 L1 处理。

### ICD-10 人工复核与 L4 放行

主会话的树运行完成后进入 `MANUAL_REVIEW`。可信应用调用方可从
`pipeline.get_session_snapshot(session_id).l3_raw["model_result"]` 读取候选及本次树会话 ID，
再通过 `pipeline.submit_icd10_review(session_id, review)` 提交 `ICD10ClinicalReview`。
复核资料包含 `tree_session_id`、`reviewer_id`、`primary_code`、`secondary_codes`、
`rationale`、`severity_level`。复核人员可以另附已有治疗计划 `therapy`，由编排器直接交给 L4 校验。没有附带计划时，L4 根据诊断、患者画像和安全限制建立计划。患者终端消息不具备复核权限。

ICD-10 的节点模型在同一次判断中提供证据支持度。树按使当前路径成立的判断汇总候选支持度，
放行要求主诊断与共病候选的支持度均至少为 0.5。该分数用于工程放行，未作临床概率校准。
L3 校验树运行、WHO 条文、患者引文及复核结果后签发 `L3_OUTPUT_ICD10_V2` 凭证。L4 验证凭证及指纹，然后校验本层治疗计划的疗法、插件和禁忌。既有 V1 报告仍可通过原凭证检查进入 L4。

## 自动化测试（受控模型，不调用外部 API）

在项目根目录的 PowerShell 终端运行：

```powershell
& '.\.venv\Scripts\python.exe' -m pip install -e '.[dev]'
& '.\.venv\Scripts\python.exe' -m pytest -q
& '.\.venv\Scripts\python.exe' -m pytest tests/test_main.py -q
& '.\.venv\Scripts\python.exe' tools/verify_interfaces.py
```

`tests/test_main.py` 覆盖配置优先级、终端明文密钥输入、不同端点密钥隔离、自然语言输入、确认卡显示、暂停恢复、人工复核限制、退出和受控编排集成。测试数量以实际运行结果为准。

自动化测试不代表真实 API 的稳定性或临床正确性。`tests/test_icd10_orchestrator.py` 覆盖 ICD-10 追问、候选、临床复核与放行。完整体验运行 `main.py`。

## 本地网页与独立 L4 服务

在本目录启动五层会话 API：

```powershell
& '.\.venv\Scripts\python.exe' -m uvicorn web_api:create_app --factory --host 127.0.0.1 --port 8000
```

服务从环境变量或本目录的 `.env` 加载配置。网页点击「结束本期」后，`POST /v1/session/{session_id}/end` 保存疗程摘要。同一浏览器点击「开始下一期」时，服务按本地浏览器 Cookie 召回历史摘要。

启动本机 Redis 或兼容服务后，在 `.env` 添加 `REDIS_URL=redis://127.0.0.1:6379/0` 并重启网页后端，即可启用短期记忆。Redis List 追加对话消息，Hash 保存流程和各层会话状态。默认闲置 30 分钟后同时过期，可通过 `REDIS_SESSION_TTL_SECONDS` 调整。后端重启后，原会话 ID 在有效期内可以继续使用。`GET /v1/session/{session_id}/messages?limit=20` 用会话所属浏览器的 Cookie 查询最近消息。未配置 `REDIS_URL` 时，网页后端使用进程内会话。

在另一个 PowerShell 终端进入同级的 `前端` 目录，首次运行执行 `npm.cmd ci`，再执行 `npm.cmd run dev`。打开终端给出的 Vite 地址，选择「访谈评估」开始 SCAN 文本访谈。当前访谈可直接进入补充评估或专业复核，`scale` 返回 `null`。画像、转介和专业复核的独立演示页使用示例数据。真实会话收到安全转介状态时，自动打开转介界面并显示后端指引和记录状态。

`POST /v1/session` 和 `POST /v1/message` 返回面向患者的 `stage`，例如 `interview`、`follow_up` 和 `review`，原有 `phase` 继续提供显示文案。`GET /v1/session/{session_id}` 通过会话所属浏览器的 Cookie 返回当前状态和最近 100 条患者可见消息。网页刷新时用该接口恢复访谈、暂停和转介状态。

会话进入 `review` 时网页自动打开「实时画像」。当前会话所属浏览器可直接通过 `GET /v1/session/{session_id}/profile` 查看 `scan_profile`、`follow_up_tasks`、关联证据和诊断候选。SCAN 字段沿用后端模型，展示名称由 `field_labels` 和 `direction_labels` 提供。从「专业复核入口」提交时，`POST /v1/session/{session_id}/review` 校验会话归属、画像版本和 ICD-10 材料。校验通过后原会话进入 L4。

仓库提供独立的 L4 FastAPI 服务。L4 CLI 使用经复核的 ICD-10 示例报告演示治疗对话。

若需要单独启动 L4 服务，在项目根目录运行：

```powershell
& '.\.venv\Scripts\python.exe' -m uvicorn layers.layer4.api.server:app --env-file .env --port 8000
```

独立服务的回复生成使用 `L4_LLM_API_KEY`，规划和审核使用共享 API 密钥。已通过终端环境变量配置时可省略 `--env-file .env`。`POST /v1/l4/turn` 接收 `session_id` 和 `user_message`，治疗指令由服务生成。接口文档位于 `http://127.0.0.1:8000/docs`。

## 常见启动问题

| 现象 | 检查方式 |
|---|---|
| 提示缺少模块 | 确认 VS Code 选中项目 `.venv`，并用同一个解释器安装依赖 |
| 找不到 Python 或版本低于 3.11 | 安装或选择满足要求的 Python，再创建项目环境 |
| 不能输入密钥或消息 | 使用“在终端中运行 Python 文件”，点击终端后输入；不要在输出面板操作 |
| 配置了 `.env` 仍提示 Mock 模式 | 检查已有环境变量；其优先级高于 `.env` |
| 提示安全评估模型不可用 | L1 已停止后续处理，检查共享 API 密钥、地址、服务可用性和网络 |
| 进入 `MANUAL_REVIEW` | 自动治疗已暂停，`/resume` 不会绕过人工复核 |
| 画像没有更新 | 用 `/profile` 确认路径并刷新浏览器；若未生成，检查输出目录写入权限 |
| 退出后找不到原会话 | 当前仅内存会话，HTML 不能恢复对话状态 |

# 当前诊断研究范围

2026-12-01 起，默认 ICD-10 决策树包含抑郁发作及复发性抑郁障碍、广泛性焦虑障碍、惊恐障碍、社交恐怖症、强迫性障碍和创伤后应激障碍。多动性障碍及此前移除的混合性焦虑和抑郁障碍、非器质性失眠、妄想障碍、特定恐怖症、心境恶劣、适应障碍均已退出新会话的诊断范围。历史数据与结果沿用各自的原始范围。

### Optional local planning examples

The public checkout does not redistribute counseling transcript examples. L4 planning runs without them. If you have permission to use a local dataset, the optional layers/layer4/planning/few_shot_dialogues.json resource is ignored by Git.

"""Memory 的外部知识库：把每期汇总同时写成可读文档和可重建的 JSONL。

数据库是主存储，文档是外部副本，两者保存同一份 `EpisodeSummary`：
- `<root>/<patient>/episodes.jsonl`：一行一期，含校验和，可直接重建数据库；
- `<root>/<patient>/episodes/<episode_id>.md`：供人阅读、评审和归档；
- `<root>/<patient>/index.md`：该患者的周期索引。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from memory.schemas import EpisodeSummary, utc_now
from memory.store import MemoryIntegrityError, SqliteEpisodeMemoryStore

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DOC_RELATIVE = Path("artifacts") / "memory" / "documents"


def default_document_root() -> Path:
    raw = (os.getenv("MEMORY_DOC_DIR") or "").strip()
    if raw:
        path = Path(raw).expanduser()
        return path if path.is_absolute() else (Path.cwd() / path)
    return PROJECT_ROOT / DEFAULT_DOC_RELATIVE


def patient_directory_name(patient_ref: str) -> str:
    """把患者标识转成安全目录名；无法原样使用时退回稳定哈希。"""
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", patient_ref).strip("._")
    if cleaned and cleaned == patient_ref and len(cleaned) <= 64:
        return cleaned
    digest = hashlib.sha256(patient_ref.encode("utf-8")).hexdigest()[:16]
    return f"p-{digest}"


@dataclass(frozen=True)
class EpisodeDocuments:
    episode: Path
    jsonl: Path
    index: Path

    def paths(self) -> list[str]:
        return [str(self.episode), str(self.jsonl), str(self.index)]


def _atomic_write(target: Path, text: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{target.stem}-", suffix=".tmp", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(temp_name, target)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _cell(value: str | None) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", " ")


class EpisodeMemoryDocuments:
    """患者级的外部记忆文档目录。"""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root).expanduser() if root is not None else default_document_root()

    # ------------------------------------------------------------------ 路径
    def patient_dir(self, patient_ref: str) -> Path:
        return self.root / patient_directory_name(patient_ref)

    def jsonl_path(self, patient_ref: str) -> Path:
        return self.patient_dir(patient_ref) / "episodes.jsonl"

    def index_path(self, patient_ref: str) -> Path:
        return self.patient_dir(patient_ref) / "index.md"

    def episode_path(self, summary: EpisodeSummary) -> Path:
        return self.patient_dir(summary.patient_ref) / "episodes" / f"{summary.episode_id}.md"

    # ------------------------------------------------------------------ 写入
    def write(self, summary: EpisodeSummary) -> EpisodeDocuments:
        if not summary.patient_ref.strip():
            raise ValueError("patient_ref 不能为空")
        sealed = summary if summary.verify_checksum() else summary.sealed()
        episode = self.episode_path(sealed)
        _atomic_write(episode, self.render_markdown(sealed))

        records = {item.episode_id: item for item in self.read_records(sealed.patient_ref)}
        records[sealed.episode_id] = sealed
        ordered = sorted(records.values(), key=lambda item: item.cycle_index)
        jsonl = self.jsonl_path(sealed.patient_ref)
        _atomic_write(
            jsonl,
            "".join(
                json.dumps(item.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)
                + "\n"
                for item in ordered
            ),
        )
        index = self.index_path(sealed.patient_ref)
        _atomic_write(index, self.render_index(sealed.patient_ref, ordered))
        return EpisodeDocuments(episode=episode, jsonl=jsonl, index=index)

    # ------------------------------------------------------------------ 读取
    def read_records(self, patient_ref: str) -> list[EpisodeSummary]:
        path = self.jsonl_path(patient_ref)
        if not path.exists():
            return []
        return self._read_file(path)

    def read_all(self) -> dict[str, list[EpisodeSummary]]:
        result: dict[str, list[EpisodeSummary]] = {}
        if not self.root.exists():
            return result
        for directory in sorted(self.root.iterdir()):
            if not directory.is_dir():
                continue
            jsonl = directory / "episodes.jsonl"
            if not jsonl.exists():
                continue
            records = self._read_file(jsonl)
            if not records:
                continue
            result[records[0].patient_ref] = records
        return result

    @staticmethod
    def _read_file(path: Path) -> list[EpisodeSummary]:
        records: list[EpisodeSummary] = []
        with path.open("r", encoding="utf-8") as handle:
            for number, line in enumerate(handle, start=1):
                text = line.strip()
                if not text:
                    continue
                try:
                    summary = EpisodeSummary.model_validate_json(text)
                except Exception as exc:
                    raise MemoryIntegrityError(
                        f"{path} 第 {number} 行无法解析为周期记忆"
                    ) from exc
                if not summary.verify_checksum():
                    raise MemoryIntegrityError(f"{path} 第 {number} 行校验和不匹配")
                records.append(summary)
        return sorted(records, key=lambda item: item.cycle_index)

    def hydrate(self, store: SqliteEpisodeMemoryStore) -> int:
        """从文档重建数据库（数据库丢失或迁移时的恢复路径）。"""
        imported = 0
        for patient_ref, records in self.read_all().items():
            for summary in records:
                if store.get(summary.episode_id) is not None:
                    continue
                store.save(summary)
                imported += 1
        return imported

    # ------------------------------------------------------------------ 渲染
    def render_markdown(self, summary: EpisodeSummary) -> str:
        diagnosis = summary.diagnosis
        scales = (
            "\n".join(
                f"| {_cell(item.scale_name)} | {_cell(item.status)} | "
                f"{'' if item.score is None else item.score} | {_cell(item.threshold)} |"
                for item in summary.intake.scales
            )
            or "| — | — | — | — |"
        )
        facts = "\n".join(f"- {item}" for item in summary.key_facts) or "- 无"
        issues = "\n".join(f"- {item}" for item in summary.open_issues) or "- 无"
        prompt_block = summary.next_session_prompt or "（无历史，未生成记忆 Prompt）"
        diagnosis_rows = (
            f"| 诊断编码 | {_cell(diagnosis.primary_code) or '—'} |\n"
            f"| 诊断名称 | {_cell(diagnosis.primary_label) or '—'} |\n"
            f"| 共病 | {_cell('、'.join(diagnosis.comorbidities)) or '—'} |\n"
            f"| 方案疗法 | {_cell(diagnosis.therapy_type) or '—'} |\n"
            f"| 插件 | {_cell('、'.join(diagnosis.plugins)) or '—'} |\n"
            f"| 严重度 | {'' if diagnosis.severity_level is None else diagnosis.severity_level} |\n"
            f"| Verifier 路由 | {_cell(diagnosis.verifier_routing) or '—'} |"
            if diagnosis is not None
            else "| 诊断 | 本周期未进入 L3 复核 |"
        )
        return f"""# 第 {summary.cycle_index} 期诊疗周期总结 · {summary.episode_id}

> 由系统自动生成，用于跨周期续接诊疗与追溯。包含内部临床信息，请按医疗数据管理要求保存。
> 生成时间：{summary.created_at}　Schema：{summary.schema_version}　校验和：`{summary.checksum}`

| 项目 | 内容 |
|---|---|
| 患者标识 | `{_cell(summary.patient_ref)}` |
| 会话 ID | `{_cell(summary.session_id)}` |
| 周期序号 | {summary.cycle_index} |
| 起止时间 | {_cell(summary.started_at)} → {_cell(summary.ended_at)} |
| 结束原因 | `{summary.termination}`（{_cell(summary.termination_detail) or '无补充'}） |
| 结束路由 | `{_cell(summary.final_route)}` |

## 一、周期摘要

{summary.narrative or '（无摘要）'}

### 关键事实

{facts}

### 未结事项

{issues}

## 二、安全轨迹（L1）

| 项目 | 内容 |
|---|---|
| 最高风险等级 | {summary.safety.max_risk_level} |
| 是否出现危机 | {'是' if summary.safety.crisis_seen else '否'} |
| 安全标记 | {_cell('、'.join(summary.safety.safety_flags)) or '—'} |
| 敏感主题 | {_cell('、'.join(summary.safety.sensitive_topics)) or '—'} |
| 决策路径 | {_cell('、'.join(summary.safety.decision_paths)) or '—'} |
| 消息 ID | {_cell('、'.join(summary.safety.message_ids)) or '—'} |

## 三、评估摘要（L2）

| 项目 | 内容 |
|---|---|
| 主诉 | {_cell('、'.join(summary.intake.chief_complaints)) or '—'} |
| 情绪 | {_cell('、'.join(summary.intake.emotions)) or '—'} |
| 病程（天） | {'' if summary.intake.duration_days is None else summary.intake.duration_days} |
| 功能受损 | {'—' if summary.intake.functional_impairment is None else ('是' if summary.intake.functional_impairment else '否')} |
| 患者目标 | {_cell('、'.join(summary.intake.patient_goals)) or '—'} |
| 信息充分度 | {_cell(summary.intake.information_sufficiency) or '—'} |
| 患者确认 | {_cell(summary.intake.confirmation) or '—'} |
| 证据节点数 | {summary.intake.evidence_count} |

| 量表 | 状态 | 分数 | 分级 |
|---|---|---|---|
{scales}

## 四、诊断与疗法（L3）

| 项目 | 内容 |
|---|---|
{diagnosis_rows}

## 五、治疗执行（L4）

| 项目 | 内容 |
|---|---|
| 是否进入治疗 | {'是' if summary.treatment.started else '否'} |
| 治疗轮次 | {summary.treatment.turns} |
| 使用技术 | {_cell('、'.join(summary.treatment.techniques)) or '—'} |
| 本轮目标 | {_cell('、'.join(summary.treatment.goals)) or '—'} |
| 使用兜底回复的轮次 | {summary.treatment.fallback_turns} |
| 转人工复核轮次 | {summary.treatment.manual_review_turns} |

## 六、L4 回复审核

| 项目 | 内容 |
|---|---|
| 已审核轮次 | {summary.review.reviewed_turns} |
| 通过轮次 | {summary.review.passed_turns} |
| 是否触发重写 | {'是' if summary.review.fallback_used else '否'} |
| 最近失败原因 | {_cell('；'.join(summary.review.last_fail_reasons)) or '—'} |

## 七、下一期 Prompt 输入

```text
{prompt_block}
```

## 八、可追溯性

| 项目 | 内容 |
|---|---|
| L2 会话 | `{_cell(summary.trace.l2_session_id) or '—'}` |
| L4 会话 | `{_cell(summary.trace.l4_session_id) or '—'}` |
| L3 报告哈希 | `{_cell(summary.trace.report_hash) or '—'}` |
| 证据节点 | {_cell('、'.join(summary.trace.evidence_ids)) or '—'} |
| 内部标记 | {_cell('、'.join(summary.trace.internal_flags)) or '—'} |

## 九、恢复与校验

- 数据库中的记录与本文件使用同一校验和；任一被改动都会在校验时被拒绝。
- 文档重建数据库：`python -m memory.reindex --patient {summary.patient_ref}`（或调用 `EpisodeMemoryDocuments.hydrate`）。
- 删除请求：`python -m memory.forget --patient {summary.patient_ref}`。
"""

    def render_index(self, patient_ref: str, summaries: list[EpisodeSummary]) -> str:
        rows = "\n".join(
            "| {cycle} | {episode} | {ended} | {termination} | {scales} | {therapy} |".format(
                cycle=item.cycle_index,
                episode=f"[{item.episode_id}](episodes/{item.episode_id}.md)",
                ended=_cell(item.ended_at[:19].replace("T", " ")),
                termination=item.termination,
                scales=_cell(item.scale_line()) or "—",
                therapy=_cell(item.diagnosis.therapy_type if item.diagnosis else "") or "—",
            )
            for item in summaries
        )
        return f"""# 患者 `{patient_ref}` 的跨周期记忆索引

> 由系统自动生成。共 {len(summaries)} 期；最后更新：{utc_now()}

| 周期 | 记录 | 结束时间 | 结束原因 | 量表 | 疗法 |
|---|---|---|---|---|---|
{rows}

- 机器可读记录：[`episodes.jsonl`](episodes.jsonl)
- 每期 Prompt 输入：见各期记录的“下一期 Prompt 输入”一节
"""

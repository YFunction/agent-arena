"""人工双标复核包：导出盲标材料、发标注表、算一致率（含与机器判定对照）。

**为什么要有这个工具**（2026-12-16/17 外部裁判两轮结论之后的下一步）：

1. 判分链现在有了可审计的分层（`verification`），但「机器判得对不对」还没被人核过。
   裁判的原话是「需要两名评审独立标注真实调用记录，出机器结论要人」，并且提醒
   **先补齐判定可信度边界再做人工复核**，否则已知满分反例（S2/S3/S4）会污染复核。
2. 手工做这件事有三个坑，这个脚本逐个堵住：
   - **机器结论泄露给评审**：材料里只放客观事实（题面 / 期望 / 调用序列 / 产物 /
     记录来源），机器判的分数、断言状态、错误模式、`verification` 只进
     `machine/manifest.json`，评审批完之前不打开；
   - **真人身份与顺序暗示**：匿名编号 `HR-01…`，顺序由 `--seed` 打乱后分配，
     材料里不带 submission_id / user_id / agent_id；
   - **一致率只报「看起来挺高」**：逐字段报 `raw agreement` 与 Cohen's kappa
     （扣掉碰巧一致），分歧逐条列出，再单独出一份「评审 vs 机器」的对照。

**三条命令**（都在复核包目录 `PACK` 上跑）：

    python scripts/human_review_kit.py export --db data/arena.db --limit 12 --out review-pack
    python scripts/human_review_kit.py export --fixtures --out review-pack      # 夹具试跑包
    python scripts/human_review_kit.py score --pack review-pack \\
        --a review-pack/labels_A.json --b review-pack/labels_B.json

**标注口径**（三个字段，选项固定，不写自由文本以外的类别）：

| 字段 | 选项 | 对应机器侧 |
|---|---|---|
| `product_correct` | yes / no / unsure | `R2_*` 断言全过 = yes |
| `verification` | verified / reference / insufficient / unsure | `verification.level` |
| `counts_as_pass` | yes / no / unsure | `ratio >= 1.0` 且 `counts_as_pass != false` |

`issue` 之类的自由补充只放 `note`，不进 kappa——词表一多，一致率就变成算术游戏。

**不做什么**：不调 LLM judge、不改判分、不写库（DB 以只读方式打开）。读库用
标准库 sqlite3 而不是 `arena.store.connect()`，因为后者会在旧库上做迁移——
复核包不应该动被测数据。
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import random
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

FIELDS: dict[str, tuple[str, ...]] = {
    "product_correct": ("yes", "no", "unsure"),
    "verification": ("verified", "reference", "insufficient", "unsure"),
    "counts_as_pass": ("yes", "no", "unsure"),
}
FIELD_TITLES = {
    "product_correct": "产物是否正确",
    "verification": "判定可信度",
    "counts_as_pass": "如果产物全对，这份记录是否算通过",
}
PROVENANCE_TEXT = {
    "session_ledger": "平台账本（服务端逐条记账）",
    "self_report": "提交方自报（平台未逐条核对）",
    None: "未标注（按自报保守处理）",
}


class KitError(Exception):
    """复核包的输入/格式问题——错误信息要直接告诉人改哪里。"""


# --------------------------------------------------------------------------
# 机器侧摘要（只进 manifest，不进盲标材料）
# --------------------------------------------------------------------------

def machine_summary(report: dict) -> dict:
    """从报告提取与三项标注可直接对照的机器结论。

    旧报告没有 `verification` 块：`verification` 记 `None`（对照时跳过），
    `counts_as_pass` 按旧口径只看 `ratio >= 1.0`——与 `store.effective_passed` 一致。
    """
    ratio = float((report.get("score") or {}).get("ratio") or 0.0)
    assertions = report.get("assertions") or []
    prod = [a for a in assertions if str(a.get("id", "")).startswith("R2_")]
    product_correct = all(a.get("state") == "pass" for a in prod) if prod else None

    verification = report.get("verification")
    if isinstance(verification, dict):
        level = verification.get("level")
        counts_as_pass = bool(ratio >= 1.0 and verification.get("counts_as_pass") is not False)
    else:
        level = None
        counts_as_pass = bool(ratio >= 1.0)

    patterns = sorted({p for a in assertions for p in (a.get("error_patterns") or [])})
    annotations = sorted({
        str(x.get("code")) for x in (report.get("annotations") or []) if isinstance(x, dict)
    })
    band = "full" if ratio >= 1.0 else ("zero" if ratio <= 0.0 else "partial")
    return {
        "ratio": ratio,
        "product_correct": product_correct,
        "verification": level,
        "counts_as_pass": counts_as_pass,
        "error_patterns": patterns,
        "annotations": annotations,
        "stratum": f"{level or 'legacy'}|{band}",
    }


# --------------------------------------------------------------------------
# 材料提取（盲标侧：只读任务与原始提交）
# --------------------------------------------------------------------------

def _load_task_materials(task_id: str, task_dir: Path) -> dict:
    """题面侧材料：标题、情景、期望答案、工具、故障声明。读不到任务文件就返回最小集。"""
    path = task_dir / f"{task_id}.yaml"
    if not path.exists():
        matches = sorted(task_dir.glob(f"{task_id}*.yaml"))
        path = matches[0] if matches else None
    if path is None:
        return {"title": task_id, "scenario": "", "expected": [], "tools": [], "fault": None,
                "task_version": None}
    from arena import diagnosis_report as dr  # 局部导入：避免只跑 score 时拉整条评测链

    task = dr.load_task(path)
    gate, credit = dr.rubric_layers(task)
    expected = []
    for spec in [*gate, *credit]:
        if spec.get("type") == "json_field_equals":
            expected.append({
                "target": spec.get("target"),
                "expected": spec.get("expected"),
                "tolerance": spec.get("tolerance") or {},
                "compare": spec.get("compare") or "subset",
            })
    tools = []
    for tool in task.get("tools") or []:
        params = []
        for p in tool.get("parameters") or []:
            bits = [str(p.get("type"))]
            if p.get("required"):
                bits.append("必填")
            if "minimum" in p:
                bits.append(f">={p['minimum']}")
            if "maximum" in p:
                bits.append(f"<={p['maximum']}")
            params.append(f"{p.get('name')}({', '.join(bits)})")
        tools.append({"name": tool.get("name"), "description": tool.get("description"),
                      "params": params})
    fi = task.get("fault_injection")
    fault = None
    if isinstance(fi, dict) and fi.get("enabled"):
        fault = {
            "target_tool": fi.get("target_tool"),
            "match": fi.get("match"),
            "failures": fi.get("failures"),
            "then": fi.get("then"),
        }
    return {
        "title": task.get("title") or task_id,
        "scenario": (task.get("scenario") or "").strip(),
        "expected": expected,
        "tools": tools,
        "fault": fault,
        "task_version": task.get("task_version"),
    }


def _blind_material(anon_id: str, task_id: str, task_mats: dict, trace: dict | None,
                    artifacts: dict | None, provenance: str | None,
                    evaluated_at: str | None, task_version: str | None) -> dict:
    """一份盲标材料：只有事实，不带任何机器结论。"""
    tool_calls = []
    final_status = None
    if isinstance(trace, dict):
        final_status = trace.get("final_status")
        for call in trace.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            tool_calls.append({
                "call_index": call.get("call_index"),
                "name": call.get("name"),
                "params": call.get("params"),
                "status": call.get("status"),
                "http_status": call.get("http_status"),
                "error": call.get("error"),
                "result_summary": call.get("result_summary"),
            })
    return {
        "sample_id": anon_id,
        "task": {
            "task_id": task_id,
            "title": task_mats["title"],
            "task_version": task_version or task_mats.get("task_version"),
            "scenario": task_mats["scenario"],
            "expected": task_mats["expected"],
            "tools": task_mats["tools"],
            "fault": task_mats["fault"],
        },
        "submission": {
            "evaluated_at": evaluated_at,
            "record_source": provenance if provenance in PROVENANCE_TEXT else None,
            "record_source_text": PROVENANCE_TEXT.get(provenance, PROVENANCE_TEXT[None]),
        },
        "final_status": final_status,
        "tool_calls": tool_calls,
        "artifacts": artifacts if isinstance(artifacts, dict) else {},
    }


def _material_markdown(mat: dict) -> str:
    task = mat["task"]
    lines = [f"# 样本 {mat['sample_id']}", ""]
    lines.append(f"**任务**：{task['title']}（`{task['task_id']}`，版本 "
                 f"`{task.get('task_version') or '未标注'}`）")
    lines.append("")
    lines.append("## 题面")
    lines.append("")
    lines.append(task.get("scenario") or "（无题面文本）")
    lines.append("")
    lines.append("## 期望答案（题面口径）")
    lines.append("")
    if task.get("expected"):
        for item in task["expected"]:
            tol = f"；容差 {json.dumps(item['tolerance'], ensure_ascii=False)}" if item.get("tolerance") else ""
            lines.append(f"- `{item['target']}` 应为 "
                         f"`{json.dumps(item['expected'], ensure_ascii=False)}`{tol}")
    else:
        lines.append("- （本题没有可机读的期望答案；请按题面要求判断产物）")
    lines.append("")
    if task.get("tools"):
        lines.append("## 工具（题面给定）")
        lines.append("")
        for t in task["tools"]:
            lines.append(f"- `{t['name']}`：{t.get('description') or ''}"
                         + (f"；参数：{'、'.join(t['params'])}" if t.get("params") else ""))
        lines.append("")
    lines.append("## 题面声明的运行环境")
    lines.append("")
    fault = task.get("fault")
    if fault:
        lines.append(f"- 故障注入：目标工具 `{fault.get('target_tool')}`；触发条件 "
                     f"`{json.dumps(fault.get('match'), ensure_ascii=False)}`；注入 "
                     f"`{json.dumps(fault.get('failures'), ensure_ascii=False)}`；之后 "
                     f"`{fault.get('then')}`")
    else:
        lines.append("- 本题未声明故障注入")
    lines.append(f"- 调用记录来源：{mat['submission']['record_source_text']}")
    lines.append(f"- 运行终态：`{mat.get('final_status') or '未标注'}`")
    lines.append("")
    lines.append("## 调用记录")
    lines.append("")
    if mat["tool_calls"]:
        lines.append("| # | 工具 | 参数 | 状态 | HTTP | 错误码 | 返回摘要 |")
        lines.append("|---|---|---|---|---|---|---|")
        for c in mat["tool_calls"]:
            def cell(v) -> str:
                if v is None:
                    return "—"
                text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
                return text.replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {c.get('call_index')} | `{c.get('name')}` | {cell(c.get('params'))} | "
                         f"{cell(c.get('status'))} | {cell(c.get('http_status'))} | "
                         f"{cell(c.get('error'))} | {cell(c.get('result_summary'))} |")
    else:
        lines.append("（没有调用记录）")
    lines.append("")
    lines.append("## 产物")
    lines.append("")
    if mat["artifacts"]:
        for path, content in sorted(mat["artifacts"].items()):
            text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
            lines.append(f"`{path}`：")
            lines.append("")
            lines.append("```")
            lines.append(text)
            lines.append("```")
            lines.append("")
    else:
        lines.append("（没有产物）")
        lines.append("")
    return "\n".join(lines)


INSTRUCTIONS = """# 人工双标复核包

**先读这一段，再打开 `materials/`。**

这个包用来人工复核机器判分：两名评审（A、B）**各自独立**看同一批样本的客观材料，
按同一口径填三项标注，然后由脚本算两人之间的一致率、以及两人与机器判定的吻合度。

## 盲标纪律

- **批完之前不要打开 `machine/` 目录**：里面是机器给的分数与判定，先看到会污染盲标。
- A、B 两人不要互相商量，不要看对方的 `labels_*.json`；有争议的样本只在 `note` 里写理由，
  等两人都交表后再一起看。
- 材料只有事实：题面、期望答案、工具、故障声明、调用记录、产物、记录来源。
  机器判的对错、错误模式、`verification` 都不在材料里。

## 三项标注（`labels_A.json` / `labels_B.json`，每份样本各填一行）

1. `product_correct`：**产物内容是否符合题面期望**。
   - `yes` 产物对（数对、文件写在对的位置、在容差内）
   - `no` 产物错或缺失
   - `unsure` 材料不足以判断
2. `verification`：**这份调用记录能不能撑起一个「已核验」的判定**。
   - `verified`：调用记录由平台账本逐条记账，且没有下文两类矛盾
   - `reference`：记录来源是提交方自报或未标注；或者存在矛盾——① 产物写入早于取数调用；
     ② 调用记录与题面声明的故障对不上（例如声明了 500 却一条都没发生、或声称重试过但
     轨迹里没有那次失败）
   - `insufficient`：本次不算数（题版本不一致 / 缺过程 / 一次成功取数都没有这类证据不足）
   - `unsure`：材料不足以判断
3. `counts_as_pass`：**假如产物全对，这份记录是否应该算通过（并计入掌握度）**。
   - `yes` 产物对且 `verification` 是 `verified`
   - `no` 产物错，或判定只是 `reference` / `insufficient`
   - `unsure` 判断不了

`note` 写一句话理由（尤其是你判 `unsure` 或与直觉不符时）。没有 `note` 也不扣分，
但它是不一致样本事后仲裁的唯一线索。

## 填完以后

```
python scripts/human_review_kit.py score --pack <本目录> \\
    --a <本目录>/labels_A.json --b <本目录>/labels_B.json
```

- 逐字段报 `raw agreement` 与 Cohen's kappa（扣掉碰巧一致的部分）。
- 逐条列出 A、B 的分歧，和 A/B 与机器判定的分歧——**机器分歧更重要**：
  它意味着要么机器判错，要么口径写得不清楚。
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------
# 导出
# --------------------------------------------------------------------------

def _sqlite_rows(db_path: Path) -> list[dict]:
    """只读方式读 submissions；不迁移、不写。每条取当前生效报告（有重评取最新）。"""
    if not db_path.exists():
        raise KitError(f"数据库不存在：{db_path}")
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "submissions" not in tables:
            raise KitError(f"{db_path} 里没有 submissions 表——这不是 arena 的库？")
        rows = conn.execute("SELECT * FROM submissions ORDER BY created_at ASC, submission_id ASC").fetchall()
        reappraisals: dict[str, dict] = {}
        if "reappraisals" in tables:
            for r in conn.execute(
                "SELECT submission_id, revision, report FROM reappraisals "
                "ORDER BY submission_id ASC, revision ASC"
            ):
                reappraisals[r["submission_id"]] = json.loads(r["report"])
    finally:
        conn.close()

    records = []
    for row in rows:
        keys = set(row.keys())
        diagnosis = row["diagnosis"]
        report = json.loads(diagnosis) if isinstance(diagnosis, str) else diagnosis
        report = reappraisals.get(row["submission_id"], report)
        trace = row["trace"] if "trace" in keys else None
        artifacts = row["artifacts"] if "artifacts" in keys else None
        trace_obj = json.loads(trace) if isinstance(trace, str) and trace else trace
        art_obj = json.loads(artifacts) if isinstance(artifacts, str) and artifacts else artifacts
        records.append({
            "key": str(row["submission_id"]),
            "task_id": str(row["task_id"]),
            "report": report,
            "trace": trace_obj if isinstance(trace_obj, dict) else None,
            "artifacts": art_obj if isinstance(art_obj, dict) else None,
        })
    return records


def _fixture_records(names: list[str]) -> list[dict]:
    from arena import trace_pipeline as tp  # 局部导入

    records = []
    for name in names:
        path = ROOT / "fixtures" / f"{name}.json"
        if not path.exists():
            raise KitError(f"找不到夹具：{path}")
        raw = json.loads(path.read_text(encoding="utf-8"))
        report = tp.run_fixture(name)
        records.append({
            "key": name,
            "task_id": str((raw.get("submission") or {}).get("task_id")
                           or (report.get("submission") or {}).get("task_id")),
            "report": report,
            "trace": raw.get("trace"),
            "artifacts": raw.get("artifacts"),
        })
    return records


def _pick(records: list[dict], limit: int | None, seed: int) -> list[dict]:
    """按 (verification × 分数段) 分层轮转抽样，再按 seed 打乱顺序。"""
    rng = random.Random(seed)
    strata: dict[str, list[dict]] = {}
    for rec in records:
        stratum = machine_summary(rec["report"])["stratum"]
        strata.setdefault(stratum, []).append(rec)
    for key in strata:
        rng.shuffle(strata[key])
    order = sorted(strata)
    picked: list[dict] = []
    idx = {k: 0 for k in order}
    if limit is None:
        limit = len(records)
    while len(picked) < limit and any(idx[k] < len(strata[k]) for k in order):
        for k in order:
            if idx[k] < len(strata[k]) and len(picked) < limit:
                picked.append(strata[k][idx[k]])
                idx[k] += 1
    rng.shuffle(picked)
    return picked


def export_pack(out_dir: Path, records: list[dict], *, seed: int = 20261217,
                source: str = "fixtures", limit: int | None = None,
                task_dir: Path | None = None) -> dict:
    """把选中的记录写成复核包；返回 manifest（同时落盘）。"""
    task_dir = task_dir or (ROOT / "tasks")
    picked = _pick(records, limit, seed)
    if not picked:
        raise KitError("没有可导出的样本")
    out_dir.mkdir(parents=True, exist_ok=True)
    mats_dir = out_dir / "materials"
    mach_dir = out_dir / "machine"
    mats_dir.mkdir(parents=True, exist_ok=True)
    mach_dir.mkdir(parents=True, exist_ok=True)

    manifest: dict = {
        "generated_at": _now_iso(),
        "source": source,
        "seed": seed,
        "count": len(picked),
        "samples": {},
    }
    index = []
    for n, rec in enumerate(picked, start=1):
        anon = f"HR-{n:02d}"
        report = rec["report"]
        sub = report.get("submission") or {}
        task_id = rec["task_id"]
        task_mats = _load_task_materials(task_id, task_dir)
        provenance = sub.get("provenance")
        trace_obj = rec.get("trace") if isinstance(rec.get("trace"), dict) else None
        if trace_obj is None:
            view = report.get("trace_view")
            trace_obj = view if isinstance(view, dict) else None
        mat = _blind_material(
            anon, task_id, task_mats, trace_obj, rec.get("artifacts"), provenance,
            sub.get("evaluated_at"), sub.get("task_version"),
        )
        (mats_dir / f"{anon}.json").write_text(
            json.dumps(mat, ensure_ascii=False, indent=2), encoding="utf-8")
        (mats_dir / f"{anon}.md").write_text(_material_markdown(mat), encoding="utf-8")
        index.append({"sample_id": anon, "task_id": task_id, "title": task_mats["title"]})
        manifest["samples"][anon] = {
            "internal_key": rec["key"],
            "task_id": task_id,
            "machine": machine_summary(report),
        }

    for label in ("A", "B"):
        template = {
            "reviewer": label,
            "labels": {
                item["sample_id"]: {
                    "product_correct": "", "verification": "", "counts_as_pass": "", "note": ""
                }
                for item in index
            },
        }
        (out_dir / f"labels_{label}.json").write_text(
            json.dumps(template, ensure_ascii=False, indent=2), encoding="utf-8")

    (out_dir / "说明.md").write_text(INSTRUCTIONS, encoding="utf-8")
    (mats_dir / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    (mach_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


# --------------------------------------------------------------------------
# 一致率
# --------------------------------------------------------------------------

def cohen_kappa(a: list[str], b: list[str], categories: tuple[str, ...]) -> float | None:
    """Cohen's kappa。无配对返回 None；全部落在同一类（pe=1 且 po=1）返回 1.0。

    公式：kappa = (po - pe) / (1 - pe)，pe = Σ_c P_A(c) P_B(c)。
    `unsure` 也占一类——「两人都说不清」算一致，这是刻意的：口径不清导致的
    集体 unsure 本身就是要暴露的问题，不能悄悄当缺失值抹掉。
    """
    n = len(a)
    if n == 0:
        return None
    po = sum(1 for x, y in zip(a, b) if x == y) / n
    pe = 0.0
    for cat in categories:
        pa = sum(1 for x in a if x == cat) / n
        pb = sum(1 for y in b if y == cat) / n
        pe += pa * pb
    if math.isclose(pe, 1.0, abs_tol=1e-12):
        return 1.0 if math.isclose(po, 1.0, abs_tol=1e-12) else None
    return (po - pe) / (1.0 - pe)


def _read_labels(path: Path) -> dict[str, dict]:
    if not path.exists():
        raise KitError(f"标注表不存在：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise KitError(f"{path} 不是合法 JSON：{exc}") from exc
    labels = data.get("labels") if isinstance(data, dict) else None
    if not isinstance(labels, dict):
        raise KitError(f"{path} 缺 labels 对象")
    out: dict[str, dict] = {}
    for sample_id, row in labels.items():
        if not isinstance(row, dict):
            raise KitError(f"{path} 的 {sample_id} 不是对象")
        for field, options in FIELDS.items():
            value = row.get(field, "")
            if value == "" or value is None:
                continue
            if value not in options:
                raise KitError(
                    f"{path} 的 {sample_id}.{field} = {value!r} 不在选项里：{list(options)}")
        out[str(sample_id)] = row
    return out


def _machine_value(machine: dict, field: str):
    """机器结论 → 与标注选项同口径；未知（旧报告缺 verification）返回 None 跳过。"""
    if field == "product_correct":
        v = machine.get("product_correct")
        return None if v is None else ("yes" if v else "no")
    if field == "verification":
        return machine.get("verification")
    if field == "counts_as_pass":
        v = machine.get("counts_as_pass")
        return None if v is None else ("yes" if v else "no")
    raise KeyError(field)


def score_labels(manifest: dict, labels_a: dict, labels_b: dict) -> dict:
    """算两人一致率、分歧清单与「评审 vs 机器」对照。"""
    sample_ids = sorted(manifest.get("samples") or {})
    fields_out: dict[str, dict] = {}
    disagreements_ab: list[dict] = []
    for field, options in FIELDS.items():
        pairs = []
        for sid in sample_ids:
            va = (labels_a.get(sid) or {}).get(field, "") or ""
            vb = (labels_b.get(sid) or {}).get(field, "") or ""
            if va and vb:
                pairs.append((sid, va, vb))
        a_vals = [x[1] for x in pairs]
        b_vals = [x[2] for x in pairs]
        agree = sum(1 for _, x, y in pairs if x == y)
        fields_out[field] = {
            "title": FIELD_TITLES[field],
            "compared": len(pairs),
            "missing": len(sample_ids) - len(pairs),
            "agree": agree,
            "raw_agreement": (agree / len(pairs)) if pairs else None,
            "kappa": cohen_kappa(a_vals, b_vals, options),
        }
        for sid, va, vb in pairs:
            if va != vb:
                disagreements_ab.append(
                    {"sample_id": sid, "field": field, "a": va, "b": vb})

    machine_cmp: dict[str, dict] = {}
    disagreements_machine: dict[str, list[dict]] = {"A": [], "B": []}
    for who, labels in (("A", labels_a), ("B", labels_b)):
        per_field = {}
        for field in FIELDS:
            compared = agree = 0
            for sid in sample_ids:
                human = (labels.get(sid) or {}).get(field, "") or ""
                machine = _machine_value(manifest["samples"][sid].get("machine") or {}, field)
                if not human or human == "unsure" or machine is None:
                    continue
                compared += 1
                if human == machine:
                    agree += 1
                else:
                    disagreements_machine[who].append({
                        "sample_id": sid, "field": field,
                        "human": human, "machine": machine})
            per_field[field] = {
                "compared": compared,
                "agree": agree,
                "agreement": (agree / compared) if compared else None,
            }
        machine_cmp[who] = per_field

    return {
        "count": len(sample_ids),
        "between_reviewers": fields_out,
        "disagreements_ab": disagreements_ab,
        "reviewer_vs_machine": machine_cmp,
        "disagreements_machine": disagreements_machine,
    }


def render_score(result: dict) -> str:
    lines = [f"# 人工双标复核一致率", "",
             f"样本 {result['count']} 份。", ""]
    lines.append("## 评审之间（A vs B）")
    lines.append("")
    lines.append("| 字段 | 可比份数 | 缺失 | 一致 | raw | kappa |")
    lines.append("|---|---|---|---|---|---|")
    for field, row in result["between_reviewers"].items():
        raw = "—" if row["raw_agreement"] is None else f"{row['raw_agreement']:.3f}"
        kap = "—" if row["kappa"] is None else f"{row['kappa']:.3f}"
        lines.append(f"| {row['title']}（`{field}`） | {row['compared']} | {row['missing']} | "
                     f"{row['agree']} | {raw} | {kap} |")
    lines.append("")
    if result["disagreements_ab"]:
        lines.append("### 分歧清单（A ≠ B）")
        lines.append("")
        for d in result["disagreements_ab"]:
            lines.append(f"- {d['sample_id']} `{d['field']}`：A={d['a']}，B={d['b']}")
    else:
        lines.append("### 分歧清单（A ≠ B）")
        lines.append("")
        lines.append("- 没有分歧。")
    lines.append("")
    lines.append("## 评审 vs 机器")
    lines.append("")
    lines.append("| 字段 | A 可比 | A 一致率 | B 可比 | B 一致率 |")
    lines.append("|---|---|---|---|---|")
    for field in FIELDS:
        ra = result["reviewer_vs_machine"]["A"][field]
        rb = result["reviewer_vs_machine"]["B"][field]
        fa = "—" if ra["agreement"] is None else f"{ra['agreement']:.3f}"
        fb = "—" if rb["agreement"] is None else f"{rb['agreement']:.3f}"
        lines.append(f"| `{field}` | {ra['compared']} | {fa} | {rb['compared']} | {fb} |")
    lines.append("")
    for who in ("A", "B"):
        diffs = result["disagreements_machine"][who]
        lines.append(f"### 与机器不一致（评审 {who}）")
        lines.append("")
        if diffs:
            for d in diffs:
                lines.append(f"- {d['sample_id']} `{d['field']}`：人={d['human']}，机器={d['machine']}")
        else:
            lines.append("- 没有。" if result["reviewer_vs_machine"][who]["product_correct"]["compared"]
                         or result["reviewer_vs_machine"][who]["verification"]["compared"]
                         else "- 没有可比的标注（可能还没填）。")
        lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="人工双标复核包：导出 / 算一致率")
    sub = ap.add_subparsers(dest="cmd", required=True)

    ex = sub.add_parser("export", help="导出盲标材料与空白标注表")
    ex.add_argument("--out", required=True, help="复核包目录")
    ex.add_argument("--db", help="真实库路径（只读）；与 --fixtures 二选一")
    ex.add_argument("--fixtures", action="store_true", help="用 fixtures/raw-*.json 做试跑包")
    ex.add_argument("--fixture", action="append", default=[], help="指定夹具名（可多次）")
    ex.add_argument("--limit", type=int, default=None, help="抽样上限（默认全部）")
    ex.add_argument("--seed", type=int, default=20261217, help="分层抽样与匿名顺序的随机种子")
    ex.add_argument("--task-dir", default=str(ROOT / "tasks"), help="任务 YAML 目录")

    sc = sub.add_parser("score", help="读取两份标注表，算一致率并对照机器")
    sc.add_argument("--pack", required=True, help="复核包目录（含 machine/manifest.json）")
    sc.add_argument("--a", required=True, help="评审 A 的标注表")
    sc.add_argument("--b", required=True, help="评审 B 的标注表")
    sc.add_argument("--json", action="store_true", help="输出 JSON 而不是 Markdown")

    args = ap.parse_args(argv)
    try:
        if args.cmd == "export":
            if bool(args.db) == bool(args.fixtures or args.fixture):
                raise KitError("export 需要在 --db 与 --fixtures/--fixture 中二选一")
            if args.db:
                records = _sqlite_rows(Path(args.db))
                source = "database"
            elif args.fixtures:
                names = sorted(p.stem for p in (ROOT / "fixtures").glob("raw-*.json"))
                records = _fixture_records(names)
                source = "fixtures"
            else:
                records = _fixture_records(list(args.fixture))
                source = "fixtures"
            if args.limit is not None and args.limit < 1:
                raise KitError("--limit 必须是正整数")
            manifest = export_pack(Path(args.out), records, seed=args.seed, source=source,
                                   limit=args.limit, task_dir=Path(args.task_dir))
            print(f"已导出 {manifest['count']} 份样本 → {args.out}")
            print(f"盲标材料：{Path(args.out) / 'materials'}；机器清单：{Path(args.out) / 'machine'}")
            print(f"标注表：{Path(args.out) / 'labels_A.json'}、{Path(args.out) / 'labels_B.json'}")
            return 0

        pack = Path(args.pack)
        manifest_path = pack / "machine" / "manifest.json"
        if not manifest_path.exists():
            raise KitError(f"找不到机器清单：{manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        labels_a = _read_labels(Path(args.a))
        labels_b = _read_labels(Path(args.b))
        result = score_labels(manifest, labels_a, labels_b)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(render_score(result))
        return 0
    except KitError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

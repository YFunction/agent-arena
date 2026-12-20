"""人工双标复核包（scripts/human_review_kit.py）的回归测试。

这条链要守住三件事：
1. **盲**：`materials/` 只放事实，机器判分/verification/错误模式只进 `machine/manifest.json`；
2. **匿名且可复现**：样本编号 HR-01… 与内部 id 脱钩，同 seed 结果稳定；
3. **一致率算法正确**：raw agreement 与 Cohen's kappa 用算例钉住，缺失/`unsure` 不偷偷抹掉。
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import human_review_kit as kit  # noqa: E402
from arena import store  # noqa: E402
from arena import trace_pipeline as tp  # noqa: E402

TASK_PATH = ROOT / "tasks" / "dbg-001-order-report.yaml"

LEAK_MARKERS = (
    '"verification"', "counts_as_pass", '"ratio"', "error_patterns",
    "参考结果", "已核验", "reference", "verified", "insufficient",
    "raw-perfect", "raw-fake-retry", "sub-demo", "raw-empty", "raw-no-trace",
)


def _all_materials_text(pack: Path) -> str:
    return "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted((pack / "materials").iterdir())
        if p.suffix in (".json", ".md")
    )


def test_export_fixtures_is_blind_and_complete(tmp_path: Path):
    pack = tmp_path / "pack"
    manifest = kit.export_pack(pack, kit._fixture_records(
        ["raw-perfect", "raw-empty", "raw-fake-retry", "raw-no-file", "raw-no-trace"]),
        seed=7, source="fixtures")

    assert manifest["count"] == 5
    assert set(manifest["samples"]) == {f"HR-{i:02d}" for i in range(1, 6)}
    assert (pack / "说明.md").exists()
    assert (pack / "materials" / "index.json").exists()
    for label in ("A", "B"):
        table = json.loads((pack / f"labels_{label}.json").read_text(encoding="utf-8"))
        assert table["labels"].keys() == manifest["samples"].keys()
        assert all(row["product_correct"] == "" and row["verification"] == ""
                   and row["counts_as_pass"] == "" for row in table["labels"].values())

    # 盲标：材料里没有任何机器结论/内部 id
    blob = _all_materials_text(pack)
    for marker in LEAK_MARKERS:
        assert marker not in blob, f"盲标材料泄露了 {marker!r}"

    # 机器清单有对照所需字段
    machine = manifest["samples"]["HR-01"]["machine"]
    assert set(machine) >= {"ratio", "product_correct", "verification",
                            "counts_as_pass", "stratum"}
    # 至少一份材料有调用序列表与期望答案
    hr = (pack / "materials" / "HR-01.md").read_text(encoding="utf-8")
    assert "## 期望答案" in hr and "## 调用记录" in hr


def test_same_seed_is_reproducible(tmp_path: Path):
    names = ["raw-perfect", "raw-empty", "raw-fake-retry", "raw-no-file", "raw-no-trace"]
    a = kit.export_pack(tmp_path / "a", kit._fixture_records(names), seed=11)
    b = kit.export_pack(tmp_path / "b", kit._fixture_records(names), seed=11)
    assert {k: v["internal_key"] for k, v in a["samples"].items()} == \
           {k: v["internal_key"] for k, v in b["samples"].items()}


def test_limit_samples_every_stratum_round_robin(tmp_path: Path):
    names = ["raw-perfect", "raw-empty", "raw-fake-retry", "raw-no-file", "raw-no-trace"]
    manifest = kit.export_pack(tmp_path / "pack", kit._fixture_records(names),
                               seed=3, limit=3)
    assert manifest["count"] == 3
    strata = {v["machine"]["stratum"] for v in manifest["samples"].values()}
    assert len(strata) == 3, f"分层轮转应尽量覆盖不同层：{strata}"


def _seed_db(tmp_path: Path) -> Path:
    db = tmp_path / "arena.db"
    conn = store.connect(db)
    try:
        store.init_db(conn)
        store.register_skills(conn)
        store.register_patterns(conn)
        store.register_task(conn, TASK_PATH)
        store.ensure_user(conn, "u-human")
        store.ensure_user(conn, "u-anon")
        for name, user, provenance in (
            ("raw-perfect", "u-human", "session_ledger"),
            ("raw-fake-retry", "u-anon", None),
        ):
            report = copy.deepcopy(tp.run_fixture(name, provenance=provenance))
            report["submission"]["submission_id"] = f"sub-{name}"
            raw = json.loads((ROOT / "fixtures" / f"{name}.json").read_text(encoding="utf-8"))
            store.save_submission(
                conn, report, user_id=user, trace=raw.get("trace"),
                artifacts=raw.get("artifacts"), refresh_mastery=False)
    finally:
        conn.close()
    return db


def test_export_from_db_is_read_only_and_keeps_provenance_fact(tmp_path: Path):
    db = _seed_db(tmp_path)
    before = db.read_bytes()
    pack = tmp_path / "pack"
    records = kit._sqlite_rows(db)
    manifest = kit.export_pack(pack, records, seed=5, source="database")
    assert db.read_bytes() == before, "导出不应写库"

    assert manifest["count"] == 2
    levels = sorted(v["machine"]["verification"] for v in manifest["samples"].values())
    assert levels == ["reference", "verified"]
    blob = _all_materials_text(pack)
    # 来源是盲标材料里的客观事实（评审要据此判 verification），但内部 id 不出现
    assert "平台账本" in blob and "未标注" in blob
    for marker in ('"verification"', "counts_as_pass", '"ratio"',
                   "error_patterns", "sub-raw-perfect", "u-human", "u-anon"):
        assert marker not in blob, f"盲标材料泄露了 {marker!r}"


def test_machine_summary_maps_layers():
    perfect = tp.run_fixture("raw-perfect", provenance="session_ledger")
    m = kit.machine_summary(perfect)
    assert m["product_correct"] is True
    assert m["verification"] == "verified"
    assert m["counts_as_pass"] is True
    assert m["stratum"] == "verified|full"

    fake = tp.run_fixture("raw-fake-retry")
    m2 = kit.machine_summary(fake)
    assert m2["product_correct"] is False
    assert m2["verification"] == "reference"
    assert m2["counts_as_pass"] is False


def _manifest(n: int = 4) -> dict:
    return {"samples": {
        f"S{i}": {"internal_key": f"k{i}", "task_id": "t", "machine": {
            "product_correct": i % 2 == 0,
            "verification": "verified" if i < 2 else "reference",
            "counts_as_pass": i == 0,
            "ratio": 1.0 if i < 2 else 0.5,
            "stratum": "x",
        }} for i in range(1, n + 1)
    }}


def _labels(rows: dict[str, dict]) -> dict:
    return rows


def test_kappa_known_example():
    # A=[yes,yes,no,no], B=[yes,no,no,no]：po=.75, pe=.5 ⇒ kappa=.5
    a = ["yes", "yes", "no", "no"]
    b = ["yes", "no", "no", "no"]
    assert kit.cohen_kappa(a, b, ("yes", "no")) == pytest.approx(0.5)
    assert kit.cohen_kappa([], [], ("yes", "no")) is None
    assert kit.cohen_kappa(["yes", "yes"], ["yes", "yes"], ("yes", "no")) == 1.0
    assert kit.cohen_kappa(["yes", "yes"], ["no", "no"], ("yes", "no")) == 0.0


def test_score_reports_agreement_disagreements_and_machine_compare():
    manifest = _manifest(4)
    a = {
        "S1": {"product_correct": "yes", "verification": "verified", "counts_as_pass": "yes"},
        "S2": {"product_correct": "yes", "verification": "verified", "counts_as_pass": "no"},
        "S3": {"product_correct": "no", "verification": "verified", "counts_as_pass": "no"},
        "S4": {"product_correct": "no", "verification": "reference", "counts_as_pass": "no"},
    }
    b = {
        "S1": {"product_correct": "yes", "verification": "verified", "counts_as_pass": "yes"},
        "S2": {"product_correct": "no", "verification": "verified", "counts_as_pass": "no"},
        "S3": {"product_correct": "no", "verification": "reference", "counts_as_pass": "no"},
        # S4 留空：缺失不得被当成一致
    }
    result = kit.score_labels(manifest, a, b)
    pc = result["between_reviewers"]["product_correct"]
    assert (pc["compared"], pc["agree"], pc["missing"]) == (3, 2, 1)
    assert pc["raw_agreement"] == pytest.approx(2 / 3)
    assert pc["kappa"] is not None
    ver = result["between_reviewers"]["verification"]
    assert ver["compared"] == 3 and ver["agree"] == 2
    cap = result["between_reviewers"]["counts_as_pass"]
    assert cap["missing"] == 1
    ids = {(d["sample_id"], d["field"]) for d in result["disagreements_ab"]}
    assert ("S2", "product_correct") in ids and ("S3", "verification") in ids
    # A 与机器：S3 的 verification 人 verified vs 机器 reference
    assert ("S3", "verification") in {
        (d["sample_id"], d["field"]) for d in result["disagreements_machine"]["A"]}
    # S4 的 product_correct 机器 False、A 填 no、B 缺失 → A 一致，B 不计
    assert result["reviewer_vs_machine"]["A"]["product_correct"]["compared"] == 4
    assert result["reviewer_vs_machine"]["B"]["product_correct"]["compared"] == 3
    md = kit.render_score(result)
    assert "评审之间" in md and "评审 vs 机器" in md and "分歧清单" in md


def test_unsure_is_excluded_from_machine_compare_but_kept_in_reviewer_agreement():
    manifest = _manifest(2)
    a = {
        "S1": {"product_correct": "unsure", "verification": "verified", "counts_as_pass": "no"},
        "S2": {"product_correct": "yes", "verification": "reference", "counts_as_pass": "no"},
    }
    b = dict(a)
    result = kit.score_labels(manifest, a, b)
    assert result["between_reviewers"]["product_correct"]["compared"] == 2
    assert result["between_reviewers"]["product_correct"]["raw_agreement"] == 1.0
    # 两人都 unsure 不算「与机器一致/不一致」的样本
    assert result["reviewer_vs_machine"]["A"]["product_correct"]["compared"] == 1
    assert result["disagreements_machine"]["A"] == []


def test_read_labels_rejects_unknown_option_with_clear_error(tmp_path: Path):
    bad = tmp_path / "labels_A.json"
    bad.write_text(json.dumps({"reviewer": "A", "labels": {
        "S1": {"product_correct": "maybe", "verification": "", "counts_as_pass": ""}
    }}), encoding="utf-8")
    with pytest.raises(kit.KitError) as exc:
        kit._read_labels(bad)
    assert "product_correct" in str(exc.value) and "maybe" in str(exc.value)


def test_cli_export_then_score_end_to_end(tmp_path: Path, capsys):
    pack = tmp_path / "pack"
    rc = kit.main(["export", "--fixture", "raw-perfect", "--fixture", "raw-empty",
                   "--out", str(pack)])
    assert rc == 0
    manifest = json.loads((pack / "machine" / "manifest.json").read_text(encoding="utf-8"))
    labels = {"reviewer": "A", "labels": {}}
    for sid, row in manifest["samples"].items():
        m = row["machine"]
        labels["labels"][sid] = {
            "product_correct": "yes" if m["product_correct"] else "no",
            "verification": m["verification"],
            "counts_as_pass": "yes" if m["counts_as_pass"] else "no",
            "note": "照机器抄的对照用",
        }
    a = pack / "labels_A.json"
    b = pack / "labels_B.json"
    a.write_text(json.dumps(labels, ensure_ascii=False), encoding="utf-8")
    b.write_text(json.dumps(labels, ensure_ascii=False), encoding="utf-8")
    rc = kit.main(["score", "--pack", str(pack), "--a", str(a), "--b", str(b), "--json"])
    assert rc == 0
    printed = capsys.readouterr().out
    out = json.loads(printed[printed.index("{"):])
    assert out["count"] == 2
    assert all(v["kappa"] == 1.0 for v in out["between_reviewers"].values()
               if v["compared"])
    assert out["disagreements_ab"] == []

    rc = kit.main(["score", "--pack", str(pack), "--a", str(a), "--b", str(b)])
    assert rc == 0
    assert "评审之间" in capsys.readouterr().out

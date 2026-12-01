"""试用包（B-47）的约束测试：发出去的那一份里不能有答案，也不能跑不起来。

三条硬约束：

1. **不发答案** —— `rubric_gate` / `rubric_credit` / `scoring` / `derivation` /
   `test_inputs.expected` / `trace_requirements` 一律裁掉。整份发出去，好奇的同学
   翻一眼就知道该写什么、第几次调用会失败，这轮收到的就不是"他做题的过程"了。
2. **裁剪不改行为** —— `tools` 与 `fault_injection` 一个字不动，否则 mock 回放的数据
   和他看到的题面不一致，报告会指控他"取错了数"。
3. **解压就能跑** —— 谁也不想让同学先 `pip install -e .` 再读一段 README。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import make_trial_pack as pack  # noqa: E402
from arena import lab  # noqa: E402
import yaml  # noqa: E402


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("pack") / "trial.zip"
    return pack.build(out)


def test_pack_ships_no_judging_fields(built):
    with zipfile.ZipFile(built) as zf:
        raw = zf.read(f"{pack.PACK_DIR}/tasks/{pack.TRIAL_TASK}.yaml").decode("utf-8")
    task = yaml.safe_load(raw)
    for key in pack.DROP_TOP:
        assert key not in task, f"{key} 是判分口径，不能发给同学"
    assert "expected" not in (task.get("test_inputs") or {}), "期望值就是答案"


def test_pack_keeps_the_parts_the_mock_needs(built):
    """裁过头的判据：mock 服务只认三块，少一块就跑不出题。"""
    with zipfile.ZipFile(built) as zf:
        task = yaml.safe_load(
            zf.read(f"{pack.PACK_DIR}/tasks/{pack.TRIAL_TASK}.yaml").decode("utf-8")
        )
    assert task["tools"], "工具清单没了，学习者没有可调的东西"
    assert task["fault_injection"], "故障注入没了，这题就没有『失败重试』可判"
    assert (task.get("test_inputs") or {}).get("orders_fixture"), "数据夹具没了，取不到数"

    source = yaml.safe_load((ROOT / "tasks" / f"{pack.TRIAL_TASK}.yaml").read_text(encoding="utf-8"))
    for key in ("tools", "fault_injection"):
        assert task[key] == source[key], f"{key} 被裁剪改动了——回放的数据会和他看到的不一致"


def test_pack_readme_stops_before_the_maintainer_part(built):
    with zipfile.ZipFile(built) as zf:
        readme = zf.read(f"{pack.PACK_DIR}/README.md").decode("utf-8")
    assert "双击 `start.bat`" in readme, "同学第一眼要知道怎么开始"
    assert "维护者侧" not in readme
    assert "curl -X POST" not in readme, "维护者命令不该出现在同学那一页"


def test_pack_ships_content_but_no_caches_or_answers(built):
    with zipfile.ZipFile(built) as zf:
        names = zf.namelist()
        brief = zf.read(f"{pack.PACK_DIR}/题目.md").decode("utf-8")
    assert not [n for n in names if "__pycache__" in n or n.endswith(".pyc")]
    assert not [n for n in names if "/tests/" in n]
    assert f"{pack.PACK_DIR}/scripts/lab.py" in names
    assert f"{pack.PACK_DIR}/start.bat" in names
    assert f"{pack.PACK_DIR}/start.sh" in names

    # 题面那一页是给人整段贴给聊天 AI 的：要有题面，不能夹带期望值
    assert "fetch_orders" in brief and "write_report" in brief
    assert "1837.99" not in brief, "题面页夹带了期望的总金额——那是答案"


def test_pack_is_reproducible(built, tmp_path):
    """同样的内容打两次，sha 要一样——否则「这份包对应哪个提交」说不清。"""
    again = pack.build(tmp_path / "again.zip")
    assert again.read_bytes() == built.read_bytes()


def test_secret_scan_catches_a_real_key_but_not_the_word_task():
    ok = [("a.py", b'x = "task-id"; y = os.environ["API_KEY"]')]
    assert pack._forbidden_hits(ok) == [], "task- / API_KEY 是正常代码，不该拦"

    # 假 key 用拼的：写成一个完整字面量，连本仓的推送闸门都会拦（真踩过）
    fake = "sk-" + "a" * 20
    bad = [("b.py", f'KEY = "{fake}"'.encode())]
    hits = pack._forbidden_hits(bad)
    assert hits and "API key" in hits[0]

    path = [("c.py", ('p = "C:' + "\\\\Users\\\\" + 'someone\\\\Desktop"').encode())]
    assert pack._forbidden_hits(path), "本机绝对路径要拦"


def test_pack_runs_after_unzip(built):
    """真的解压、真的起服务、真的转提交。

    这是整件事唯一的验收点：发给同学的包，他双击之后必须能跑完整条链。
    """
    message = pack.verify(built)
    assert message.startswith("OK"), message


# ── 临时目录的清理（B-60）─────────────────────────────────────────────────
#
# 现场：2026-11-30 那次全量里这一条报 `PermissionError [WinError 32]`，
# 路径是 `%TEMP%/tmpXXXX/arena-trial/requirements.txt` —— 那是 `verify` 自己用
# `tempfile.TemporaryDirectory()` 建的目录，删除发生在它的 `__exit__` 里。
# 也就是说：**判分全过了，最后删临时目录时被占用，整条验收被判失败**。
# 修法是把清理的责任拿回来：重试、删不掉就留着并说出来，但绝不因此改验收结论。


def _make_locked_dir(root: Path) -> Path:
    victim = root / "arena-trial"
    (victim / "tasks").mkdir(parents=True)
    (victim / "requirements.txt").write_text("pyyaml\n", encoding="utf-8")
    return victim


def _winerror_32(path: Path) -> PermissionError:
    return PermissionError(32, "另一个程序正在使用此文件，进程无法访问。", str(path))


def test_cleanup_retries_a_transient_lock(tmp_path, monkeypatch):
    """占用是瞬时的：前两次删不掉、第三次删掉——这正是现场那个形状。"""
    victim = _make_locked_dir(tmp_path)
    real, calls = pack._remove_tree, []

    def flaky(path):
        calls.append(path)
        if len(calls) <= 2:
            raise _winerror_32(path)
        real(path)

    monkeypatch.setattr(pack, "_remove_tree", flaky)
    assert pack._cleanup_dir(victim, delay=0) is True
    assert not victim.exists()
    assert len(calls) == 3, f"重试次数不是 3 次而是 {len(calls)} 次"


def test_cleanup_gives_up_without_raising(tmp_path, monkeypatch):
    """一直删不掉：留着、返回 False、**不许抛**。抛出去就又变成一次验收失败。"""
    victim = _make_locked_dir(tmp_path)
    calls = []

    def always(path):
        calls.append(path)
        raise _winerror_32(path)

    monkeypatch.setattr(pack, "_remove_tree", always)
    assert pack._cleanup_dir(victim, attempts=3, delay=0) is False
    assert len(calls) == 3
    assert victim.exists(), "删不掉就该原样留着，别假装成功了"
    shutil.rmtree(victim, ignore_errors=True)


def test_cleanup_is_a_noop_when_the_dir_is_already_gone(tmp_path):
    """别人先删掉了不算失败：`rmtree` 会抛 `FileNotFoundError`，那是 OSError 的一种。"""
    assert pack._cleanup_dir(tmp_path / "never-existed") is True


def test_verify_passes_and_says_so_when_the_temp_dir_stays_locked(built, monkeypatch):
    """删不掉临时目录时，`verify` 的结论一个字不改，但**必须说出来**。

    静默留下一个目录，等于把「这台机器上有东西一直在占着文件」变成无人知道的事。
    """
    monkeypatch.setattr(pack, "CLEANUP_BASE_DELAY_S", 0)  # 别为此睡 2 秒

    def always(path):
        raise _winerror_32(path)

    monkeypatch.setattr(pack, "_remove_tree", always)

    message = pack.verify(built)
    assert message.startswith("OK："), "清理失败不许改验收结论"
    found = re.search(r"没删干净：(.+?)）", message)
    assert found, message
    leftover = Path(found.group(1))
    assert leftover.exists(), "消息说留下了，那就得真的留下"
    shutil.rmtree(leftover, ignore_errors=True)


def test_verify_cleans_up_after_itself(built):
    """正常一次验收：临时目录必须自己删干净，且不许谎报「没删干净」。"""
    temp_root = Path(tempfile.gettempdir())
    pattern = pack.TEMP_PREFIX + "*"
    before = set(temp_root.glob(pattern))

    message = pack.verify(built)

    leaked = set(temp_root.glob(pattern)) - before
    if leaked:
        # 这台机器真有东西一直占着（就是 B-60 的现场）。清理动作本身没问题，
        # 但结论仍须如实：**说了没删干净**。
        assert "没删干净" in message, f"泄漏了却不说：{sorted(leaked)}"
        for path in leaked:
            shutil.rmtree(path, ignore_errors=True)
        pytest.skip(f"这台机器占住了临时目录：{sorted(p.name for p in leaked)}")
    assert message == "OK：解压后起服务 → 3 次调用 → 转提交 → 出报告", message


def _run_try(root: Path, base: str, mode: str | None, work: Path) -> None:
    args = [sys.executable, str(root / "try.py"), base]
    if mode:
        args += ["--mode", mode]
    done = subprocess.run(args, capture_output=True, text=True, timeout=120, cwd=str(work))
    assert done.returncode == 0, f"try.py 退出 {done.returncode}：{done.stderr[-400:]}"


def test_try_script_stands_in_for_an_agent(built, tmp_path):
    """没有 Agent 的人也要能拿到一份**有内容的**报告。

    判据不是「脚本跑通了」，是两头都对：故意写错的那次必须被判出来（且不只一条），
    改对之后必须满分。少了任何一头，这个脚本就只是装饰。
    """
    import threading

    from arena import lab, store, submission_api as api

    with zipfile.ZipFile(built) as zf:
        zf.extractall(tmp_path)
    root = tmp_path / pack.PACK_DIR
    task = yaml.safe_load((ROOT / "tasks" / f"{pack.TRIAL_TASK}.yaml").read_text(encoding="utf-8"))
    registry = api.TaskRegistry(ROOT / "tasks")

    def one_round(mode: str | None) -> dict:
        work = tmp_path / f"round-{mode or 'naive'}"
        work.mkdir()
        log_path = work / "calls.jsonl"
        call_log = lab.CallLog(log_path)
        server, _ = lab.serve(task, port=0, on_call=call_log)
        base = "http://%s:%d" % server.server_address[:2]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            _run_try(root, base, mode, work)
        finally:
            server.shutdown()
            server.server_close()
            call_log.close()
        calls, artifacts = lab.read_call_log(log_path)
        payload = lab.build_submission(calls, artifacts, task, user_id="u-try")
        db = work / "try.db"

        def conn_factory():
            return store.connect(db)

        api.bootstrap(db, registry)
        return api.submit(payload, registry=registry, conn_factory=conn_factory)

    naive = one_round(None)
    goods = one_round("ok")

    assert naive["score"]["ratio"] < 1.0, "故意写错的脚本竟然满分——那报告里就没东西可看了"
    failed = [a["id"] for a in naive["assertions"] if a["state"] == "fail"]
    assert len(failed) >= 2, f"只判出一条问题（{failed}），演示效果太弱"
    assert goods["score"]["ratio"] == 1.0, [
        (a["id"], a["state"]) for a in goods["assertions"]
    ]


def test_start_scripts_check_python_before_doing_anything(built):
    """版本太旧时 Python 给的是 `SyntaxError: invalid syntax`，非技术同学只会看到一屏红字。

    所以两个启动脚本都必须先判断"有没有 Python"和"够不够新"，再谈装依赖。
    """
    with zipfile.ZipFile(built) as zf:
        bat = zf.read(f"{pack.PACK_DIR}/start.bat").decode("utf-8")
        sh = zf.read(f"{pack.PACK_DIR}/start.sh").decode("utf-8")
    for script, name in ((bat, "start.bat"), (sh, "start.sh")):
        assert "version_info" in script, f"{name} 没检查版本"
        assert "(3, 10)" in script, f"{name} 的门槛不是 3.10"
        assert "没找到 Python" in script, f"{name} 没说清「根本没装」这种情况"

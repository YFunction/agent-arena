"""B-85 的判据锁：上线自检**自己**不能悄悄退化成"打印一堆 ok"。

三类风险，各一条：

1. **走没走全**：自检的价值等于它走过的那几步。少走一步（比如报告页那步被注释掉），
   它照样打印"全部走通"——那是这套东西最容易变成安慰剂的方式。所以断言的是
   **具体哪几步在**，不是"没抛异常"。
2. **失败时说得清在哪**：自检是给人在最慌的时候用的（上线前十分钟）。挂在第 3 步却说
   "assert 200 == 403"，等于没帮上忙；要能看出前面走过哪些、死在哪一步。
3. **对着真实服务也成立**（`--base-url`）：这条路是"上线自检"真正要用的形态，
   自己起临时服务证明的是代码，不是那台机器。

这里不复刻判分逻辑（理由见 `arena/smoke.py` 文件头）：断言只看结构与状态码。
"""

from __future__ import annotations

import socket
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from arena import smoke  # noqa: E402
from arena import submission_api as api  # noqa: E402

ADMIN = "smoke-test-admin"


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    """一个真服务（真 socket，`port=0` 让系统分配）。自检跑一遍约一秒，模块内复用。"""
    db = tmp_path_factory.mktemp("smoke") / "arena.db"
    srv = api.make_server(db, port=0, quiet=True, admin_token=ADMIN)
    host, port = srv.server_address[:2]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield host, port
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_whole_path_from_link_to_report_is_walked(live):
    """17 步一个不少——少一步就等于少一块"上线前真的验过"的地方。"""
    host, port = live
    steps = smoke.run(host, port, ADMIN)
    titles = [step.title for step in steps]

    assert len(steps) == 17, f"自检步骤数变了（{len(steps)}）：{titles}"
    for must in (
        "服务探活 /healthz",
        "没口令开不了会话",
        "开一条做题链接",
        "绝对地址带完整 origin（含端口）",
        "做题页给出地址与工具清单",
        "没交卷时看报告给 409",
        "踩到故障：500 原样回放",
        "重试同一页：200",
        "交卷判分",
        "重复交卷不重判",
        "报告页四层结构",
        "掌握度与复习页",
        "回访时先给报告入口",
    ):
        assert must in titles, f"少走了这一步：{must}"
    # 每一步都要有话说：`detail` 是这个工具唯一的输出，全空就等于只报"过了"。
    assert all(step.detail for step in steps), "有步骤没写出它看到了什么"


def test_the_report_step_checks_the_four_layers_not_just_the_status(live):
    """报告页那一步要能拦住"页面还在、但 L2 掉回上下堆叠/整块消失"。

    造一份只有 `<h2>` 的假报告是不现实的（那要改渲染器）；这里直接把自检内部的
    那次调用换成一份缺 L2 的 HTML，确认它**报的就是缺 L2**——判据本身能拦住。
    """
    host, port = live
    real = smoke._Client.request
    calls = {"report": 0}

    def fake(self, method, path, body=None, headers=None):
        status, head, text = real(self, method, path, body, headers)
        if path.endswith("/report") and status == 200:
            calls["report"] += 1
            # 只剥 L2 那一块，其它原样——模拟"改版把对照表弄丢了"
            text = text.replace('class="diffs"', 'class="diffs-gone"')
            text = text.replace('class="cmp"', 'class="cmp-gone"')
        return status, head, text

    smoke._Client.request = fake
    try:
        with pytest.raises(smoke.SmokeFailed) as caught:
            smoke.run(host, port, ADMIN)
    finally:
        smoke._Client.request = real

    message = str(caught.value)
    assert "报告页四层结构" in message
    assert "L2" in message, f"应指出缺的是哪一层：{message}"
    assert calls["report"] >= 1


def test_a_wrong_admin_token_stops_at_the_session_step_and_says_why(live):
    """口令不对时：停在"开链接"那一步，且说人话（不是把 403 丢给人自己去猜）。"""
    host, port = live
    with pytest.raises(smoke.SmokeFailed) as caught:
        smoke.run(host, port, "wrong-token")

    exc = caught.value
    assert "开一条做题链接" in str(exc)
    assert "口令" in str(exc), f"要说清是口令不对：{exc}"
    # 前面两步（探活、无口令 403）是走过的，失败时也要交代——否则看不出进度。
    assert [step.title for step in exc.steps] == ["服务探活 /healthz", "没口令开不了会话"]


def test_cli_against_a_dead_port_exits_1_and_names_the_address(capsys):
    """`--base-url` 指向没人听的端口：退出码 1，且说"连不上这个地址"。"""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()                      # 关了但端口刚被用过：连接会被拒

    code = smoke.main(["--base-url", f"http://127.0.0.1:{port}", "--admin-token", ADMIN])
    out = capsys.readouterr().out

    assert code == 1
    # 地址必须出现在**"连不上"那一句里**：只说"连不上"的话，人在一堆地址里不知道该查哪个。
    # （"自检对象"那一行也有地址，所以这里断言的是同一句。）
    assert f"连不上 127.0.0.1:{port}" in out
    assert "自检没通过" in out


def test_full_origin_check_catches_missing_port():
    """反代剥掉端口（2026-12-20 外评）时，断言必须报出 origin 不一致。"""
    smoke._require_full_origin(
        "manifest", "http://124.70.66.219:8091/agent/manifest", "124.70.66.219", 8091)
    with pytest.raises(AssertionError, match="origin"):
        smoke._require_full_origin(
            "manifest", "http://124.70.66.219/agent/manifest", "124.70.66.219", 8091)
    with pytest.raises(AssertionError, match="origin"):
        smoke._require_full_origin(
            "manifest", "http://124.70.66.219:8090/agent/manifest", "124.70.66.219", 8091)

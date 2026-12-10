# -*- coding: utf-8 -*-
"""端到端验收：轮次账本防撕裂、红态/绿态快照、两种验收顺序。

运行前需让后端找得到 iverilog/vvp/yosys（通过环境变量指向用户态安装）。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

# 工具链：优先环境变量，回退到容器外用户态解包目录
_EDA = "/tmp/edatools/usr"
os.environ.setdefault("IVERILOG_BIN", f"{_EDA}/bin/iverilog")
os.environ.setdefault("VVP_BIN", f"{_EDA}/bin/vvp")
os.environ.setdefault("YOSYS_BIN", f"{_EDA}/bin/yosys")
os.environ.setdefault("IVL_LIBDIR", f"{_EDA}/lib/x86_64-linux-gnu/ivl")
os.environ.setdefault("VVP_LIBDIR", f"{_EDA}/lib/x86_64-linux-gnu/ivl")
os.environ.setdefault("EDA_LD_LIBRARY_PATH", f"{_EDA}/lib/x86_64-linux-gnu")
os.environ["仿真耗时上限毫秒"] = "15000"
os.environ["综合耗时上限毫秒"] = "30000"

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app, ws  # noqa: E402

client = TestClient(app)


@pytest.fixture(autouse=True)
def fresh_workspace(tmp_path):
    """每个用例独立轮次账本与落盘目录。"""
    ws.rounds_dir = tmp_path / "rounds"
    ws._rounds.clear()
    ws._current = None
    ws.stats.sim_count = 0
    ws.stats.synth_count = 0
    ws.stats.drill_count = 0
    ws.stats.process_faults = 0
    ws.stats.history.clear()
    yield


def test_tools_ready():
    st = client.get("/api/status").json()
    assert st["仿真器就绪"] is True
    assert st["综合器就绪"] is True


def test_gates_all_red_before_round_and_no_borrowing():
    """未开轮：五门全红；跑过一次仿真后，未开轮仍不得借结果。"""
    limits = client.get("/api/limits").json()
    assert limits["轮号"] is None
    assert all(g["通过"] is False for g in limits["门槛"].values())

    # 先开一轮跑出绿仿真，再收轮
    client.post("/api/round/open")
    sim = client.post("/api/sim/run").json()
    assert sim["仿真"]["通过"] is True
    client.post("/api/round/close")

    # 新轮未做任何事：仿真/综合四门必须仍红，不得借用上一轮；
    # 进程异常门在零异常时诚实为绿
    client.post("/api/round/open")
    limits2 = client.get("/api/limits").json()
    assert limits2["门槛"]["仿真对拍"]["通过"] is False
    assert limits2["门槛"]["锁存告警"]["通过"] is False
    assert limits2["门槛"]["仿真耗时"]["通过"] is False
    assert limits2["门槛"]["综合耗时"]["通过"] is False
    assert limits2["门槛"]["进程异常"]["通过"] is True
    cur = client.get("/api/round/current").json()
    assert cur["仿真"] is None and cur["综合"] is None


def test_red_state_synth_latch_summary_must_not_pass():
    """红态：墙绿（仿真/寄存墙有数据）但综合闸红，摘要整包不得通过。"""
    client.post("/api/round/open")
    sim = client.post("/api/sim/run").json()
    assert sim["仿真"]["通过"] is True
    assert sim["仿真"]["失败条数"] == 0
    # 寄存墙有数据
    regs = client.get("/api/regs").json()
    assert regs["身份"] == "A5"

    # 负例综合：命中锁存，锁存门红
    bait = client.post("/api/synth/run", json={"负例": True}).json()
    assert bait["综合"]["锁存告警"] >= 1
    assert bait["综合"]["负例"] is True
    assert bait["门槛"]["锁存告警"]["通过"] is False
    assert bait["轮次"]["五门齐绿"] is False

    summ = client.get("/api/export/summary").json()
    assert summ["整包通过"] is False
    assert "五门未齐绿" in summ["整包未过原因"]
    # 负例：锁存红却报整包通过即失败
    assert "整包通过：否" in summ["正文"]

    view = client.post("/api/round/close").json()
    assert view["整包通过"] is False
    # 红态快照落盘且可对时刻
    files = list(ws.rounds_dir.glob("round-*.txt"))
    assert files and "整包通过：否" in files[0].read_text(encoding="utf-8")


def test_green_state_full_round_all_five_gates():
    """绿态：仿真→墙→综合→摘要→试炼顺序，五门同轮齐绿，整包通过。"""
    before = client.get("/api/status").json()
    client.post("/api/round/open")

    # 1 仿真起手
    sim = client.post("/api/sim/run").json()["仿真"]
    assert sim["通过"] is True and sim["失败条数"] == 0
    assert 0 in sim["覆盖档"] and 1 in sim["覆盖档"]  # 零档写读与一档抽测同轮

    # 2 寄存墙
    regs = client.get("/api/regs").json()
    assert regs["身份"] == "A5" and regs["轮号"] == 1

    # 3 综合闸
    synth = client.post("/api/synth/run", json={"负例": False}).json()["综合"]
    assert synth["通过"] is True and synth["锁存告警"] == 0

    # 4 片况摘要
    summ = client.get("/api/export/summary").json()
    assert summ["五门齐绿"] is True

    # 5 试炼单：四项关键试炼本轮出结果
    batch = client.post("/api/drill/run-all").json()
    assert batch["未过条数"] == 0
    for code in ("B08", "B02", "B12", "B09"):
        hit = next(r for r in batch["明细"] if r["编号"] == code)
        assert hit["核对通过"] is True

    view = client.post("/api/round/close").json()
    assert view["整包通过"] is True
    assert view["整包未过原因"] == []
    assert all(g["通过"] for g in view["门槛"].values())

    after = client.get("/api/status").json()
    assert after["仿真次数"] > before["仿真次数"]
    assert after["综合次数"] > before["综合次数"]
    assert after["试炼次数"] > before["试炼次数"]
    assert after["进程异常"] == 0

    # 绿态快照与红态快照命名可区分、时刻可对
    snap = list(ws.rounds_dir.glob("round-*.txt"))
    assert snap and "整包通过：是" in snap[0].read_text(encoding="utf-8")


def test_acceptance_order_b_synth_first():
    """第二种验收顺序：综合闸起手→仿真→摘要→寄存墙→试炼，同轮可核。"""
    client.post("/api/round/open")
    synth = client.post("/api/synth/run").json()
    assert synth["综合"]["锁存告警"] == 0
    # 综合先跑时仿真门仍红（缺项），符合“不同拍不凑齐”
    assert synth["门槛"]["仿真对拍"]["通过"] is False

    sim = client.post("/api/sim/run").json()
    assert sim["仿真"]["通过"] is True

    summ = client.get("/api/export/summary").json()
    regs = client.get("/api/regs").json()
    assert summ["轮号"] == regs["轮号"] == 1

    batch = client.post("/api/drill/run-all").json()
    assert batch["未过条数"] == 0
    view = client.post("/api/round/close").json()
    assert view["整包通过"] is True


def test_page_and_export_same_round_consistency():
    """页面片况摘要与接口导出同一轮对拍，结论必须一致。"""
    client.post("/api/round/open")
    client.post("/api/sim/run")
    client.post("/api/synth/run")
    client.post("/api/drill/run-all")

    export = client.get("/api/export/summary").json()
    cur = client.get("/api/round/current").json()
    assert export["轮号"] == cur["轮号"]
    assert export["整包通过"] == cur["整包通过"]
    assert export["门槛"] == cur["门槛"]
    # 行式导出与正文同源
    assert "\n".join(r["内容"] for r in export["行"]) == export["正文"]


def test_neighbor_round_cannot_impersonate_after_switch():
    """切档/切轮后，邻轮负例综合不得覆盖本轮，也不得冒充本轮门闩。"""
    # 第一轮：负例红态收口
    client.post("/api/round/open")
    client.post("/api/sim/run")
    red = client.post("/api/synth/run", json={"负例": True}).json()
    assert red["门槛"]["锁存告警"]["通过"] is False
    client.post("/api/round/close")

    # 第二轮：只跑正例综合，仿真门必须因本轮缺仿真而红
    client.post("/api/round/open")
    g = client.post("/api/synth/run").json()
    assert g["综合"]["锁存告警"] == 0
    assert g["门槛"]["锁存告警"]["通过"] is True
    assert g["门槛"]["仿真对拍"]["通过"] is False
    assert g["轮次"]["轮号"] == 2
    assert g["轮次"]["综合为负例"] is False

    # 第二轮补齐仿真与试炼后可绿
    client.post("/api/sim/run")
    client.post("/api/drill/run-all")
    view = client.post("/api/round/close").json()
    assert view["整包通过"] is True


def test_counters_monotonic_and_advanced_within_round():
    """收口时运行灯三计数都比开轮前大，且全局单调。"""
    s0 = client.get("/api/status").json()
    client.post("/api/round/open")
    client.post("/api/sim/run")
    client.post("/api/synth/run")
    client.post("/api/drill/run", json={"编号": "B08"})
    view = client.post("/api/round/close").json()
    for name, chk in view["次数核对"].items():
        assert chk["前进"] is True, (name, chk)
    s1 = client.get("/api/status").json()
    assert s1["仿真次数"] >= s0["仿真次数"] + 1
    assert s1["综合次数"] >= s0["综合次数"] + 1
    assert s1["试炼次数"] >= s0["试炼次数"] + 1


def test_sim_latency_and_synth_latency_within_limits():
    client.post("/api/round/open")
    sim = client.post("/api/sim/run").json()["仿真"]
    synth = client.post("/api/synth/run").json()["综合"]
    assert sim["耗时毫秒"] <= 15000
    assert synth["耗时毫秒"] <= 30000
    cur = client.get("/api/round/current").json()
    assert cur["门槛"]["仿真耗时"]["通过"] is True
    assert cur["门槛"]["综合耗时"]["通过"] is True


def test_key_drills_have_results_in_same_round():
    """整包仿真收口、写数据读回、忙灯收口、计数前进四项同轮出结果。"""
    client.post("/api/round/open")
    client.post("/api/sim/run")
    client.post("/api/synth/run")
    for code in ("B08", "B02", "B12", "B09"):
        r = client.post("/api/drill/run", json={"编号": code}).json()["结果"]
        assert r["核对通过"] is True
    cur = client.get("/api/round/current").json()
    assert cur["关键试炼核对"]["通过"] is True
    view = client.post("/api/round/close").json()
    assert view["整包通过"] is True


def test_red_and_green_snapshots_two_moments():
    """红态与绿态两份快照都在，时刻（开轮/收口时间）可对上。"""
    # 红态轮
    client.post("/api/round/open")
    client.post("/api/sim/run")
    client.post("/api/synth/run", json={"负例": True})
    red_view = client.post("/api/round/close").json()
    assert red_view["整包通过"] is False

    time.sleep(1.05)

    # 绿态轮
    client.post("/api/round/open")
    client.post("/api/sim/run")
    client.post("/api/synth/run")
    client.post("/api/drill/run-all")
    green_view = client.post("/api/round/close").json()
    assert green_view["整包通过"] is True

    json_snaps = sorted(ws.rounds_dir.glob("round-*.json"))
    txt_snaps = sorted(ws.rounds_dir.glob("round-*.txt"))
    assert len(json_snaps) == 2 and len(txt_snaps) == 2
    import json
    red_on_disk = json.loads(json_snaps[0].read_text(encoding="utf-8"))
    green_on_disk = json.loads(json_snaps[1].read_text(encoding="utf-8"))
    assert red_on_disk["整包通过"] is False
    assert green_on_disk["整包通过"] is True
    assert red_on_disk["收口时间"] != green_on_disk["收口时间"]
    assert red_on_disk["轮号"] == 1 and green_on_disk["轮号"] == 2

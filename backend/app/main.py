# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .catalog import DRILLS, INSTANCES
from .workspace import SpiWorkspace

ROOT = Path(
    os.environ.get("片从目录")
    or os.environ.get("SPISLAVE_ROOT")
    or str(Path(__file__).resolve().parents[2])
)
SIM_MS_LIMIT = float(os.environ.get("仿真耗时上限毫秒") or 15000)
SYNTH_MS_LIMIT = float(os.environ.get("综合耗时上限毫秒") or 30000)

app = FastAPI(title="片从")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

ws = SpiWorkspace(ROOT)


class DrillBody(BaseModel):
    编号: str = Field(min_length=1)


def _gates(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    sim = (extra or {}).get("仿真") or ws._last_sim
    synth = (extra or {}).get("综合") or ws._last_synth
    if sim is None:
        sim = {"通过": False, "失败条数": 1, "耗时毫秒": ws.stats.last_sim_ms}
    if synth is None:
        synth = {"通过": False, "锁存告警": 1, "耗时毫秒": ws.stats.last_synth_ms}
    fail_n = int((extra or {}).get("未过条数", sim.get("失败条数") or 0))
    faults = int((extra or {}).get("进程异常合计", ws.stats.process_faults))
    sim_ms = float(sim.get("耗时毫秒") or 0)
    synth_ms = float(synth.get("耗时毫秒") or 0)
    latch = int(synth.get("锁存告警") or 0)
    return {
        "进程异常": {"通过": faults == 0, "实际": faults, "上限": 0, "说明": "仿真/综合不得异常退出"},
        "仿真对拍": {
            "通过": bool(sim.get("通过")) and fail_n == 0,
            "实际": fail_n,
            "上限": 0,
            "说明": "波形节拍与期望寄存器须一致",
        },
        "锁存告警": {
            "通过": latch == 0 and bool(synth.get("通过")),
            "实际": latch,
            "上限": 0,
            "说明": "综合不得推断锁存",
        },
        "仿真耗时": {
            "通过": sim_ms <= SIM_MS_LIMIT,
            "实际毫秒": round(sim_ms, 2),
            "上限毫秒": SIM_MS_LIMIT,
            "说明": "单次仿真耗时",
        },
        "综合耗时": {
            "通过": synth_ms <= SYNTH_MS_LIMIT,
            "实际毫秒": round(synth_ms, 2),
            "上限毫秒": SYNTH_MS_LIMIT,
            "说明": "单次综合耗时",
        },
    }


@app.get("/api/health")
def health():
    return {"状态": "正常", "服务": "片从"}


@app.get("/api/status")
def status():
    tools = ws.tool_status()
    return {
        "仿真次数": ws.stats.sim_count,
        "综合次数": ws.stats.synth_count,
        "试炼次数": ws.stats.drill_count,
        "进程异常": ws.stats.process_faults,
        "实例数": len(INSTANCES),
        "仿真器就绪": tools["仿真器"],
        "综合器就绪": tools["综合器"],
        "说明": "片从观测台运行中。片册、线态、寄存墙与综合闸均可查看。",
    }


@app.get("/api/catalog")
def catalog():
    return ws.catalog_view()


@app.get("/api/lines")
def lines():
    return ws.line_view()


@app.get("/api/regs")
def regs():
    return ws.regs_view()


@app.get("/api/wave")
def wave():
    return ws.wave_view()


@app.post("/api/sim/run")
def sim_run():
    sim = ws.run_sim()
    gates = _gates({"仿真": sim})
    return {"仿真": sim, "门槛": gates}


@app.post("/api/synth/run")
def synth_run():
    synth = ws.run_synth()
    gates = _gates({"综合": synth})
    return {"综合": synth, "门槛": gates}


@app.get("/api/limits")
def limits():
    return {"门槛": _gates({}), "工具": ws.tool_status()}


@app.get("/api/drills")
def drills():
    return {"试炼": DRILLS}


@app.post("/api/drill/run")
def drill_run(body: DrillBody):
    try:
        row = ws.run_drill(body.编号)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    gates = _gates({"未过条数": 0 if row["核对通过"] else 1})
    return {"结果": row, "门槛": gates}


@app.post("/api/drill/run-all")
def drill_all():
    batch = ws.run_all_drills()
    if ws._last_synth is None:
        ws.run_synth()
    gates = _gates(
        {
            "未过条数": batch["未过条数"],
            "进程异常合计": batch["进程异常合计"],
            "仿真": ws._last_sim,
            "综合": ws._last_synth,
        }
    )
    batch["门槛"] = gates
    batch["整批通过"] = all(g["通过"] for g in gates.values())
    return batch


@app.get("/api/export/summary")
def export_summary():
    if ws._last_sim is None:
        ws.run_sim()
    if ws._last_synth is None:
        ws.run_synth()
    gates = _gates({})
    sim = ws._last_sim or {}
    synth = ws._last_synth or {}
    lines = [
        "片从 · 片况摘要",
        f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"仿真：{'通过' if sim.get('通过') else '未过'} · 失败 {sim.get('失败条数')}",
        f"末态身份：{sim.get('末态身份')} · 数据：{sim.get('末态数据')} · 标志：{sim.get('末态标志')}",
        f"综合：{'通过' if synth.get('通过') else '未过'} · 锁存告警 {synth.get('锁存告警')}",
        "门闩：",
    ]
    for name, g in gates.items():
        lines.append(f"- {name}：{'过' if g['通过'] else '未过'} · {g['说明']}")
    lines.append("实例：")
    for inst in INSTANCES:
        lines.append(
            f"- 〔{inst['编号']}〕{inst['片名']} · {inst['时钟极性']}/{inst['采样相位']}"
        )
    text = "\n".join(lines)
    return {
        "标题": "片况摘要",
        "正文": text,
        "行": [{"内容": ln} for ln in lines],
        "整包通过": all(g["通过"] for g in gates.values()),
    }

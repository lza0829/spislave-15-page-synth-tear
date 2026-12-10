# -*- coding: utf-8 -*-
from __future__ import annotations

import os
from pathlib import Path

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


class SynthBody(BaseModel):
    负例: bool = False


@app.get("/api/health")
def health():
    return {"状态": "正常", "服务": "片从"}


@app.get("/api/status")
def status():
    tools = ws.tool_status()
    cur = ws.current_round_view()
    return {
        "仿真次数": ws.stats.sim_count,
        "综合次数": ws.stats.synth_count,
        "试炼次数": ws.stats.drill_count,
        "进程异常": ws.stats.process_faults,
        "实例数": len(INSTANCES),
        "仿真器就绪": tools["仿真器"],
        "综合器就绪": tools["综合器"],
        "当前轮号": cur["轮号"] if cur else None,
        "轮次状态": cur["状态"] if cur else "未开轮",
        "说明": "片从观测台运行中。五门只认当前轮，缺项即红。",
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


@app.get("/api/limits")
def limits():
    cur = ws.current_round_view()
    if cur is None:
        # 未开轮：五门全红，明确禁止拿旧结果冒充
        return {
            "轮号": None,
            "门槛": {
                name: {"通过": False, "实际": None, "上限": 0, "说明": "尚未开轮，无同轮门闩"}
                for name in ("进程异常", "仿真对拍", "锁存告警", "仿真耗时", "综合耗时")
            },
            "五门齐绿": False,
        }
    return {"轮号": cur["轮号"], "门槛": cur["门槛"], "五门齐绿": cur["五门齐绿"]}


@app.post("/api/round/open")
def round_open():
    return ws.open_round()


@app.post("/api/round/close")
def round_close():
    try:
        return ws.close_round()
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/round/current")
def round_current():
    cur = ws.current_round_view()
    if cur is None:
        raise HTTPException(400, "尚未开轮")
    return cur


@app.get("/api/rounds")
def rounds():
    return {"轮次": [ws.round_view(rd) for rd in ws._rounds]}


@app.post("/api/sim/run")
def sim_run():
    sim = ws.run_sim()
    cur = ws.current_round_view()
    return {"仿真": sim, "门槛": cur["门槛"], "轮次": cur}


@app.post("/api/synth/run")
def synth_run(body: SynthBody | None = None):
    negative = bool(body and body.负例)
    synth = ws.run_synth(negative=negative)
    cur = ws.current_round_view()
    return {"综合": synth, "门槛": cur["门槛"], "轮次": cur}


@app.get("/api/drills")
def drills():
    return {"试炼": DRILLS}


@app.post("/api/drill/run")
def drill_run(body: DrillBody):
    try:
        row = ws.run_drill(body.编号)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    cur = ws.current_round_view()
    return {"结果": row, "门槛": cur["门槛"], "轮次": cur}


@app.post("/api/drill/run-all")
def drill_all():
    batch = ws.run_all_drills()
    cur = ws.current_round_view()
    # 响应副本加门闩与轮次；落盘的 rd["整批"] 保持纯净，不得回引轮次形成环
    return {
        **batch,
        "门槛": cur["门槛"],
        "整批通过": all(r["核对通过"] for r in batch["明细"]),
        "轮次": cur,
    }


@app.get("/api/export/summary")
def export_summary():
    try:
        return ws.export_summary()
    except ValueError as e:
        raise HTTPException(400, str(e)) from e

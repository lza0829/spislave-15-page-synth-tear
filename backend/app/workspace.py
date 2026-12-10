# -*- coding: utf-8 -*-
"""跑 iverilog 仿真与 yosys 综合；解析节拍表与锁存告警。

轮次账本（防撕裂核心）：
- 每一轮自带仿真、综合、试炼槽位；五门只由本轮槽位计算，槽位缺项即红，
  绝不回翻邻轮旧结果。
- 开轮时快照运行灯三计数；收轮时核对三计数均已前进。
- 收轮落盘 data/rounds/，红态绿态各留一份可对时刻的快照。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .catalog import DRILLS, INSTANCES, REGISTERS

# 本轮必须出结果的四项试炼：整包仿真收口、写数据读回、忙灯收口、计数前进
KEY_DRILLS = ("B08", "B02", "B12", "B09")
# 零档写读与一档抽测须同轮可见
REQUIRED_MODES = (0, 1)


@dataclass
class RunStats:
    sim_count: int = 0
    synth_count: int = 0
    drill_count: int = 0
    process_faults: int = 0
    last_sim_ms: float = 0.0
    last_synth_ms: float = 0.0
    history: list[dict[str, Any]] = field(default_factory=list)


class SpiWorkspace:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.rtl = self.root / "rtl"
        self.tb = self.root / "tb"
        self.synth_dir = self.root / "synth"
        self.rounds_dir = self.root / "data" / "rounds"
        self.stats = RunStats()
        self._rounds: list[dict[str, Any]] = []
        self._current: dict[str, Any] | None = None
        # 工具：允许环境变量指定重定位后的二进制（容器外用户态安装场景）
        self._iverilog = os.environ.get("IVERILOG_BIN") or shutil.which("iverilog")
        self._vvp = os.environ.get("VVP_BIN") or shutil.which("vvp")
        self._yosys = os.environ.get("YOSYS_BIN") or shutil.which("yosys")
        self._ivl_libdir = os.environ.get("IVL_LIBDIR")
        self._vvp_libdir = os.environ.get("VVP_LIBDIR") or self._ivl_libdir
        # 用户态解包工具链的共享库目录（容器外无 root 安装场景）
        self._ld_path = os.environ.get("EDA_LD_LIBRARY_PATH")

    def _proc_env(self) -> dict[str, str] | None:
        if not self._ld_path:
            return None
        env = dict(os.environ)
        old = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = (
            f"{self._ld_path}:{old}" if old else self._ld_path
        )
        return env

    # ------------------------------------------------------------------ 轮次

    def _counter_snapshot(self) -> dict[str, int]:
        return {
            "仿真次数": self.stats.sim_count,
            "综合次数": self.stats.synth_count,
            "试炼次数": self.stats.drill_count,
            "进程异常": self.stats.process_faults,
        }

    def open_round(self) -> dict[str, Any]:
        """开新轮；若已有未收轮，先按原状收口（不得吞掉红态）。"""
        if self._current is not None:
            self.close_round(note="被新开轮次替收")
        rd: dict[str, Any] = {
            "轮号": len(self._rounds) + 1,
            "开启时间": time.strftime("%Y-%m-%d %H:%M:%S"),
            "收口时间": None,
            "开轮前次数": self._counter_snapshot(),
            "仿真": None,
            "综合": None,
            "综合为负例": False,
            "试炼": {},
            "整批": None,
            "备注": "",
        }
        self._rounds.append(rd)
        self._current = rd
        self.stats.history.append(
            {"时间": rd["开启时间"], "动作": "开轮", "结果": f"第 {rd['轮号']} 轮"}
        )
        return self.round_view(rd)

    def close_round(self, note: str = "") -> dict[str, Any]:
        rd = self._current
        if rd is None:
            raise ValueError("当前没有开着的轮次")
        rd["收口时间"] = time.strftime("%Y-%m-%d %H:%M:%S")
        if note:
            rd["备注"] = note
        view = self.round_view(rd)
        self._persist_round(rd, view)
        self._current = None
        self.stats.history.append(
            {
                "时间": rd["收口时间"],
                "动作": "收轮",
                "结果": f"第 {rd['轮号']} 轮 · 整包通过={view['整包通过']}",
            }
        )
        return view

    def _require_round(self) -> dict[str, Any]:
        if self._current is None:
            self.open_round()
        return self._current  # type: ignore[return-value]

    def _persist_round(self, rd: dict[str, Any], view: dict[str, Any]) -> None:
        self.rounds_dir.mkdir(parents=True, exist_ok=True)
        stem = f"round-{rd['轮号']:03d}"
        (self.rounds_dir / f"{stem}.json").write_text(
            json.dumps(view, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (self.rounds_dir / f"{stem}.txt").write_text(
            self.summary_text(rd, view), encoding="utf-8"
        )

    # ------------------------------------------------------------------ 门闩

    def gates_for_round(self, rd: dict[str, Any]) -> dict[str, Any]:
        """五门只认本轮槽位：缺项即红，不回翻旧轮。"""
        sim = rd.get("仿真")
        synth = rd.get("综合")
        base_faults = rd["开轮前次数"]["进程异常"]
        round_faults = self.stats.process_faults - base_faults

        if sim is None:
            sim_gate = {"通过": False, "实际": None, "上限": 0,
                        "说明": "本轮尚未跑仿真，不得借用邻轮结果"}
            sim_ms_gate = {"通过": False, "实际毫秒": None, "上限毫秒": self._sim_limit(),
                           "说明": "本轮无仿真耗时"}
        else:
            fail_n = int(sim.get("失败条数") or 0)
            sim_gate = {
                "通过": bool(sim.get("通过")) and fail_n == 0,
                "实际": fail_n,
                "上限": 0,
                "说明": "波形节拍与期望寄存器须一致",
            }
            sim_ms = float(sim.get("耗时毫秒") or 0)
            sim_ms_gate = {
                "通过": sim_ms <= self._sim_limit(),
                "实际毫秒": round(sim_ms, 2),
                "上限毫秒": self._sim_limit(),
                "说明": "单次仿真耗时",
            }

        if synth is None:
            latch_gate = {"通过": False, "实际": None, "上限": 0,
                          "说明": "本轮尚未跑综合，不得借用邻轮结果"}
            synth_ms_gate = {"通过": False, "实际毫秒": None, "上限毫秒": self._synth_limit(),
                             "说明": "本轮无综合耗时"}
        else:
            latch = int(synth.get("锁存告警") or 0)
            latch_gate = {
                "通过": latch == 0 and bool(synth.get("通过")),
                "实际": latch,
                "上限": 0,
                "说明": "综合不得推断锁存" + ("（负例夹具试炼）" if rd.get("综合为负例") else ""),
            }
            synth_ms = float(synth.get("耗时毫秒") or 0)
            synth_ms_gate = {
                "通过": synth_ms <= self._synth_limit(),
                "实际毫秒": round(synth_ms, 2),
                "上限毫秒": self._synth_limit(),
                "说明": "单次综合耗时",
            }

        return {
            "进程异常": {"通过": round_faults == 0, "实际": round_faults, "上限": 0,
                        "说明": "本轮仿真/综合不得异常退出"},
            "仿真对拍": sim_gate,
            "锁存告警": latch_gate,
            "仿真耗时": sim_ms_gate,
            "综合耗时": synth_ms_gate,
        }

    @staticmethod
    def _sim_limit() -> float:
        return float(os.environ.get("仿真耗时上限毫秒") or 15000)

    @staticmethod
    def _synth_limit() -> float:
        return float(os.environ.get("综合耗时上限毫秒") or 30000)

    def round_view(self, rd: dict[str, Any]) -> dict[str, Any]:
        gates = self.gates_for_round(rd)
        now_counts = self._counter_snapshot()
        base = rd["开轮前次数"]
        次数核对 = {
            "仿真次数": {"开轮前": base["仿真次数"], "当前": now_counts["仿真次数"],
                       "前进": now_counts["仿真次数"] > base["仿真次数"]},
            "综合次数": {"开轮前": base["综合次数"], "当前": now_counts["综合次数"],
                       "前进": now_counts["综合次数"] > base["综合次数"]},
            "试炼次数": {"开轮前": base["试炼次数"], "当前": now_counts["试炼次数"],
                       "前进": now_counts["试炼次数"] > base["试炼次数"]},
        }
        sim = rd.get("仿真")
        覆盖档 = sorted(set(sim.get("覆盖档") or [])) if sim else []
        档覆盖核对 = {
            "覆盖档": 覆盖档,
            "须含档": list(REQUIRED_MODES),
            "通过": all(m in 覆盖档 for m in REQUIRED_MODES),
        }
        drill_rows = rd.get("试炼") or {}
        key_drill = {
            code: {
                "有结果": code in drill_rows,
                "通过": bool(drill_rows.get(code, {}).get("核对通过")),
            }
            for code in KEY_DRILLS
        }
        试炼核对 = {
            "四项": key_drill,
            "通过": all(v["有结果"] and v["通过"] for v in key_drill.values()),
        }
        five_green = all(g["通过"] for g in gates.values())
        counters_advanced = all(v["前进"] for v in 次数核对.values())
        whole = bool(
            five_green
            and counters_advanced
            and 档覆盖核对["通过"]
            and 试炼核对["通过"]
            and rd.get("收口时间") is not None
        )
        return {
            "轮号": rd["轮号"],
            "开启时间": rd["开启时间"],
            "收口时间": rd.get("收口时间"),
            "状态": "已收口" if rd.get("收口时间") else "进行中",
            "仿真": rd.get("仿真"),
            "综合": rd.get("综合"),
            "综合为负例": rd.get("综合为负例", False),
            "试炼明细": list(drill_rows.values()),
            "整批试炼": rd.get("整批"),
            "门槛": gates,
            "五门齐绿": five_green,
            "次数核对": 次数核对,
            "档覆盖核对": 档覆盖核对,
            "关键试炼核对": 试炼核对,
            "整包通过": whole,
            "整包未过原因": self._blockers(
                five_green, 次数核对, 档覆盖核对, 试炼核对, rd
            ),
            "备注": rd.get("备注", ""),
        }

    @staticmethod
    def _blockers(five_green, counters, modes, drills, rd) -> list[str]:
        out: list[str] = []
        if rd.get("仿真") is None:
            out.append("本轮缺仿真")
        if rd.get("综合") is None:
            out.append("本轮缺综合")
        if not five_green:
            out.append("五门未齐绿")
        if not all(v["前进"] for v in counters.values()):
            out.append("运行灯三计数未全部前进")
        if not modes["通过"]:
            out.append("档覆盖不足（须零档与一档同轮）")
        if not drills["通过"]:
            out.append("四项关键试炼未全部通过")
        if rd.get("收口时间") is None:
            out.append("轮次尚未收口")
        return out

    def current_round_view(self) -> dict[str, Any] | None:
        if self._current is None:
            return None
        return self.round_view(self._current)

    # ------------------------------------------------------------------ 仿真

    def _parse_rows(self, log: str) -> list[dict[str, Any]]:
        rows = []
        pat = re.compile(
            r"ROW\s+(\d+)\s+mode=(\d+)\s+cs=(\d+)\s+sclk=(\d+)\s+mosi=(\d+)\s+miso=(\d+)\s+busy=(\d+)\s+"
            r"id=([0-9a-fA-F]+)\s+st=([0-9a-fA-F]+)\s+ct=([0-9a-fA-F]+)\s+da=([0-9a-fA-F]+)\s+"
            r"cn=([0-9a-fA-F]+)\s+fl=([0-9a-fA-F]+)\s+sh=([0-9a-fA-F]+)\s+ve=([0-9a-fA-F]+)"
        )
        for m in pat.finditer(log):
            rows.append(
                {
                    "节拍": int(m.group(1)),
                    "时序档": int(m.group(2)),
                    "片选": "释放" if m.group(3) == "1" else "选中",
                    "时钟": m.group(4),
                    "串入": m.group(5),
                    "串出": m.group(6),
                    "忙": "是" if m.group(7) == "1" else "否",
                    "身份": m.group(8).upper(),
                    "状态": m.group(9).upper(),
                    "控制": m.group(10).upper(),
                    "数据": m.group(11).upper(),
                    "计数": m.group(12).upper(),
                    "标志": m.group(13).upper(),
                    "影子": m.group(14).upper(),
                    "版本": m.group(15).upper(),
                }
            )
        return rows

    def run_sim(self) -> dict[str, Any]:
        rd = self._require_round()
        t0 = time.perf_counter()
        if not (self._iverilog and self._vvp):
            self.stats.process_faults += 1
            self.stats.sim_count += 1
            ms = (time.perf_counter() - t0) * 1000
            self.stats.last_sim_ms = ms
            out = {
                "通过": False, "失败条数": 1, "耗时毫秒": round(ms, 2),
                "节拍": [], "日志摘要": "未找到仿真器，无法跑波形对拍",
                "末态数据": None, "末态身份": None, "末态标志": None, "末态忙": None,
                "覆盖档": [], "末态档": None,
            }
            rd["仿真"] = out
            return out

        with tempfile.TemporaryDirectory(prefix="spislave-sim-") as td:
            out_vvp = Path(td) / "tb.vvp"
            cmd_c = [self._iverilog]
            if self._ivl_libdir:
                cmd_c += ["-B", self._ivl_libdir]
            cmd_c += [
                "-g2012", "-o", str(out_vvp),
                str(self.rtl / "spi_slave.v"),
                str(self.rtl / "spi_slave_top.v"),
                str(self.tb / "tb_spi_slave.v"),
            ]
            try:
                c = subprocess.run(cmd_c, capture_output=True, text=True, timeout=120,
                                   env=self._proc_env())
                if c.returncode != 0:
                    raise RuntimeError((c.stdout or "") + (c.stderr or ""))
                cmd_r = [self._vvp]
                if self._vvp_libdir:
                    cmd_r += ["-M", self._vvp_libdir]
                cmd_r.append(str(out_vvp))
                r = subprocess.run(cmd_r, capture_output=True, text=True, timeout=120,
                                   env=self._proc_env())
                log = (r.stdout or "") + (r.stderr or "")
            except Exception as ex:  # noqa: BLE001
                self.stats.process_faults += 1
                ms = (time.perf_counter() - t0) * 1000
                self.stats.last_sim_ms = ms
                self.stats.sim_count += 1
                out = {
                    "通过": False, "失败条数": 1, "耗时毫秒": round(ms, 2),
                    "节拍": [], "日志摘要": f"仿真异常: {ex}",
                    "末态数据": None, "末态身份": None, "末态标志": None, "末态忙": None,
                    "覆盖档": [], "末态档": None,
                }
                rd["仿真"] = out
                return out

        rows = self._parse_rows(log)
        fail_n = 0
        mfail = re.search(r"FAIL\s+count=(\d+)", log)
        if mfail:
            fail_n = int(mfail.group(1))
        elif "PASS all" not in log:
            fail_n = max(1, len(re.findall(r"^FAIL", log, re.M)))
        last = rows[-1] if rows else None
        ms = (time.perf_counter() - t0) * 1000
        self.stats.last_sim_ms = ms
        self.stats.sim_count += 1
        out = {
            "通过": fail_n == 0 and bool(rows),
            "失败条数": fail_n,
            "耗时毫秒": round(ms, 2),
            "节拍行数": len(rows),
            "节拍": rows,
            "日志摘要": "仿真通过" if fail_n == 0 else f"仿真未过，失败 {fail_n} 条",
            "末态数据": last["数据"] if last else None,
            "末态身份": last["身份"] if last else None,
            "末态标志": last["标志"] if last else None,
            "末态忙": last["忙"] if last else None,
            "末态控制": last["控制"] if last else None,
            "末态计数": last["计数"] if last else None,
            "末态影子": last["影子"] if last else None,
            "末态版本": last["版本"] if last else None,
            "末态档": last["时序档"] if last else None,
            "覆盖档": sorted({r["时序档"] for r in rows}),
        }
        rd["仿真"] = out
        self.stats.history.append(
            {
                "时间": time.strftime("%Y-%m-%d %H:%M:%S"),
                "动作": "仿真", "轮号": rd["轮号"],
                "耗时毫秒": round(ms, 2),
                "结果": "通过" if out["通过"] else "未过",
            }
        )
        return out

    # ------------------------------------------------------------------ 综合

    def run_synth(self, negative: bool = False) -> dict[str, Any]:
        rd = self._require_round()
        t0 = time.perf_counter()
        if not self._yosys:
            self.stats.process_faults += 1
            self.stats.synth_count += 1
            ms = (time.perf_counter() - t0) * 1000
            self.stats.last_synth_ms = ms
            out = {
                "通过": False, "锁存告警": 1, "耗时毫秒": round(ms, 2),
                "说明": "未找到综合器，无法检查锁存", "负例": negative,
            }
            rd["综合"] = out
            rd["综合为负例"] = negative
            return out

        script_file = "check_latches_bait.ys" if negative else "check_latches.ys"
        try:
            # 不用 -Q：该开关会把 memory 替换等 warning 变成非零退出码，
            # 造成“零锁存却判红”的假红。退出码之外再查日志中的真实 ERROR。
            r = subprocess.run(
                [self._yosys, "-s", script_file],
                capture_output=True, text=True, timeout=180,
                cwd=str(self.synth_dir),
                env=self._proc_env(),
            )
            log = (r.stdout or "") + (r.stderr or "")
        except Exception as ex:  # noqa: BLE001
            self.stats.process_faults += 1
            ms = (time.perf_counter() - t0) * 1000
            self.stats.last_synth_ms = ms
            self.stats.synth_count += 1
            out = {"通过": False, "锁存告警": 1, "耗时毫秒": round(ms, 2),
                   "说明": f"综合异常: {ex}", "负例": negative}
            rd["综合"] = out
            rd["综合为负例"] = negative
            return out

        # yosys 文案为 “Latch inferred for signal ...”（词序与常见写法相反），
        # 故两个方向都匹配；再叠加最终网表里的 $_DLATCH 单元计数，双保险。
        latch_hits = len(re.findall(r"inferred latch", log, re.I))
        latch_hits += len(re.findall(r"latch inferred", log, re.I))
        latch_hits += len(re.findall(r"\$_DLATCH", log))
        has_error = r.returncode != 0 or bool(re.search(r"^ERROR:", log, re.M))
        ms = (time.perf_counter() - t0) * 1000
        self.stats.last_synth_ms = ms
        self.stats.synth_count += 1
        if negative:
            # 负例夹具：出现锁存且工具链本身没报错，才算试炼达成；门闩仍按红记
            ok = (not has_error) and latch_hits > 0
        else:
            ok = (not has_error) and latch_hits == 0
        out = {
            "通过": ok,
            "锁存告警": latch_hits,
            "耗时毫秒": round(ms, 2),
            "负例": negative,
            "说明": (
                f"负例夹具命中锁存 {latch_hits} 处，综合闸按红记"
                if negative else
                ("综合无锁存告警" if ok
                 else f"综合未过或出现锁存告警 {latch_hits}")
            ),
        }
        # 门闩只认真实无锁存：负例槽位在 gates_for_round 里天然为红
        rd["综合"] = out
        rd["综合为负例"] = negative
        self.stats.history.append(
            {
                "时间": time.strftime("%Y-%m-%d %H:%M:%S"),
                "动作": "综合（负例）" if negative else "综合", "轮号": rd["轮号"],
                "耗时毫秒": round(ms, 2),
                "结果": "命中锁存" if negative else ("通过" if ok else "未过"),
            }
        )
        return out

    # ------------------------------------------------------------------ 视图

    def catalog_view(self) -> dict[str, Any]:
        return {
            "实例": INSTANCES,
            "寄存器": REGISTERS,
            "说明": "四套时序档与八格寄存器册可供试炼。",
        }

    def tool_status(self) -> dict[str, Any]:
        return {
            "仿真器": bool(self._iverilog and self._vvp),
            "综合器": bool(self._yosys),
            "说明": "缺工具时门闩记为未过，须在容器内安装工具链。",
        }

    def _round_sim(self) -> dict[str, Any] | None:
        if self._current is None:
            return None
        return self._current.get("仿真")

    def line_view(self) -> dict[str, Any]:
        sim = self._round_sim()
        rows = (sim or {}).get("节拍") or []
        last = rows[-1] if rows else {}
        return {
            "轮号": self._current["轮号"] if self._current else None,
            "片选": last.get("片选"),
            "时钟": last.get("时钟"),
            "串入": last.get("串入"),
            "串出": last.get("串出"),
            "忙": (sim or {}).get("末态忙") or last.get("忙"),
            "说明": "取本轮仿真末态线电平；本轮未跑仿真则为空，不借邻轮。",
            "仿真通过": (sim or {}).get("通过"),
            "末态档": (sim or {}).get("末态档"),
        }

    def regs_view(self) -> dict[str, Any]:
        sim = self._round_sim()
        rows = (sim or {}).get("节拍") or []
        last = rows[-1] if rows else {}
        return {
            "轮号": self._current["轮号"] if self._current else None,
            "身份": (sim or {}).get("末态身份"),
            "状态": last.get("状态"),
            "数据": (sim or {}).get("末态数据"),
            "控制": (sim or {}).get("末态控制"),
            "计数": (sim or {}).get("末态计数"),
            "标志": (sim or {}).get("末态标志"),
            "影子": (sim or {}).get("末态影子"),
            "版本": (sim or {}).get("末态版本"),
            "覆盖档": (sim or {}).get("覆盖档") or [],
            "末态档": (sim or {}).get("末态档"),
            "册": REGISTERS,
            "仿真通过": (sim or {}).get("通过"),
            "说明": "取本轮仿真末态寄存器；本轮未跑仿真则为空，不借邻轮。",
        }

    def wave_view(self) -> dict[str, Any]:
        sim = self._round_sim()
        return {
            "轮号": self._current["轮号"] if self._current else None,
            "节拍": (sim or {}).get("节拍") or [],
            "摘要": (sim or {}).get("日志摘要"),
            "通过": (sim or {}).get("通过"),
            "覆盖档": (sim or {}).get("覆盖档") or [],
        }

    # ------------------------------------------------------------------ 试炼

    def run_drill(self, code: str) -> dict[str, Any]:
        meta = next((d for d in DRILLS if d["编号"] == code), None)
        if not meta:
            raise ValueError(f"未知试炼 {code}")
        rd = self._require_round()
        sim = self.run_sim()
        self.stats.drill_count += 1
        rows = sim.get("节拍") or []
        ok = False
        detail = ""
        if code == "B08":
            ok = bool(sim.get("通过"))
            detail = sim.get("日志摘要") or ""
        elif code == "B01":
            ok = any(r["身份"] == "A5" for r in rows)
            detail = "身份可见" if ok else "未见身份"
        elif code == "B02":
            ok = any(r["数据"] == "5C" for r in rows) or any(r["数据"] == "A0" for r in rows)
            detail = "写读数据可见" if ok else "未见数据写读"
        elif code == "B03":
            ok = any(r["数据"] == r["影子"] and r["数据"] not in ("00", None) for r in rows)
            detail = "影子跟随可见" if ok else "未见影子跟随"
        elif code == "B04":
            ok = any((int(r["标志"], 16) & 0x02) != 0 for r in rows if r.get("标志"))
            detail = "禁写标志可见" if ok else "未见禁写标志"
        elif code == "B05":
            ok = any((int(r["标志"], 16) & 0x01) != 0 for r in rows if r.get("标志"))
            detail = "半截标志可见" if ok else "未见半截标志"
        elif code == "B06":
            ok = any(r["数据"] == "00" and r["身份"] == "A5" for r in rows)
            detail = "复位清零可见" if ok else "未见复位清零"
        elif code == "B07":
            ok = any(r["控制"] in ("11", "22") for r in rows)
            detail = "控制写通可见" if ok else "未见控制写通"
        elif code == "B09":
            ok = any(int(r["计数"], 16) > 0 for r in rows if r.get("计数"))
            detail = "计数前进可见" if ok else "计数未前进"
        elif code == "B10":
            ok = any(r["版本"] == "31" for r in rows)
            detail = "版本可见" if ok else "未见版本"
        elif code == "B11":
            ok = any(r["控制"] == "22" for r in rows) and any(r["数据"] == "33" for r in rows)
            detail = "连续两笔可见" if ok else "未见连续两笔"
        elif code == "B12":
            ok = any(r["片选"] == "释放" and r["忙"] == "否" for r in rows)
            detail = "忙灯收口可见" if ok else "忙灯未收口"
        else:
            ok = bool(sim.get("通过"))
            detail = "整包仿真口径"
        passed = bool(ok) and int(sim.get("失败条数") or 0) == 0
        row = {
            "轮号": rd["轮号"],
            "编号": code,
            "标题": meta["标题"],
            "核对通过": passed,
            "说明": detail,
            "耗时毫秒": sim.get("耗时毫秒"),
            "进程异常": 0,
        }
        rd["试炼"][code] = row
        return row

    def run_all_drills(self) -> dict[str, Any]:
        rd = self._require_round()
        t0 = time.perf_counter()
        rows = [self.run_drill(d["编号"]) for d in DRILLS]
        ms = (time.perf_counter() - t0) * 1000
        fails = sum(1 for r in rows if not r["核对通过"])
        batch = {
            "轮号": rd["轮号"],
            "明细": rows,
            "未过条数": fails,
            "耗时毫秒": round(ms, 2),
            "进程异常合计": self.stats.process_faults - rd["开轮前次数"]["进程异常"],
            "整批通过": fails == 0,
        }
        rd["整批"] = batch
        return batch

    # ------------------------------------------------------------------ 摘要

    def summary_text(self, rd: dict[str, Any], view: dict[str, Any]) -> str:
        sim = rd.get("仿真") or {}
        synth = rd.get("综合") or {}
        lines = [
            "片从 · 片况摘要",
            f"轮号：第 {rd['轮号']} 轮 · 状态：{view['状态']}",
            f"开轮：{rd['开启时间']} · 收口：{rd.get('收口时间') or '未收口'}",
            f"仿真：{'通过' if sim.get('通过') else '未过'} · 失败 {sim.get('失败条数', '—')}"
            f" · 覆盖档 {sim.get('覆盖档') or '—'} · 末态档 {sim.get('末态档', '—')}",
            f"末态身份：{sim.get('末态身份', '—')} · 数据：{sim.get('末态数据', '—')} · "
            f"标志：{sim.get('末态标志', '—')}",
            f"综合：{'通过' if synth.get('通过') and not rd.get('综合为负例') else '未过'}"
            f" · 锁存告警 {synth.get('锁存告警', '—')}"
            f"{' · 负例夹具' if rd.get('综合为负例') else ''}",
            "门闩（只认本轮）：",
        ]
        for name, g in view["门槛"].items():
            actual = g.get("实际毫秒", g.get("实际"))
            lines.append(
                f"- {name}：{'过' if g['通过'] else '未过'} · {g['说明']}"
                + (f" · 实际 {actual}" if actual is not None else "")
            )
        lines.append("运行灯次数核对：")
        for name, c in view["次数核对"].items():
            lines.append(f"- {name}：{c['开轮前']} → {c['当前']} · {'已前进' if c['前进'] else '未前进'}")
        lines.append(
            "关键试炼："
            + " · ".join(
                f"{code}={'过' if v['通过'] else '未过' if v['有结果'] else '缺'}"
                for code, v in view["关键试炼核对"]["四项"].items()
            )
        )
        lines.append(f"整包通过：{'是' if view['整包通过'] else '否'}")
        if not view["整包通过"]:
            lines.append("未过原因：" + "；".join(view["整包未过原因"]))
        lines.append("实例：")
        for inst in INSTANCES:
            lines.append(
                f"- 〔{inst['编号']}〕{inst['片名']} · {inst['时钟极性']}/{inst['采样相位']}"
            )
        return "\n".join(lines)

    def export_summary(self) -> dict[str, Any]:
        if self._current is None:
            raise ValueError("尚未开轮，无同轮摘要可导出；请先开轮并跑仿真/综合")
        rd = self._current
        view = self.round_view(rd)
        text = self.summary_text(rd, view)
        return {
            "标题": "片况摘要",
            "轮号": rd["轮号"],
            "正文": text,
            "行": [{"内容": ln} for ln in text.splitlines()],
            "门槛": view["门槛"],
            "五门齐绿": view["五门齐绿"],
            "整包通过": view["整包通过"],
            "整包未过原因": view["整包未过原因"],
        }

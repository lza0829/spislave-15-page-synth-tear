# -*- coding: utf-8 -*-
"""跑 iverilog 仿真与 yosys 综合；解析节拍表与锁存告警。"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .catalog import DRILLS, INSTANCES, REGISTERS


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
        self.stats = RunStats()
        self._last_sim: dict[str, Any] | None = None
        self._last_synth: dict[str, Any] | None = None
        self._iverilog = shutil.which("iverilog")
        self._vvp = shutil.which("vvp")
        self._yosys = shutil.which("yosys")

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
        t0 = time.perf_counter()
        if not (self._iverilog and self._vvp):
            self.stats.process_faults += 1
            self.stats.sim_count += 1
            ms = (time.perf_counter() - t0) * 1000
            self.stats.last_sim_ms = ms
            out = {
                "通过": False,
                "失败条数": 1,
                "耗时毫秒": round(ms, 2),
                "节拍": [],
                "日志摘要": "未找到仿真器，无法跑波形对拍",
                "末态数据": None,
                "末态身份": None,
                "末态标志": None,
                "末态忙": None,
            }
            self._last_sim = out
            self.stats.history.append({"时间": time.strftime("%Y-%m-%d %H:%M:%S"), "动作": "仿真", "结果": "未过"})
            return out

        with tempfile.TemporaryDirectory(prefix="spislave-sim-") as td:
            out_vvp = Path(td) / "tb.vvp"
            cmd_c = [
                self._iverilog,
                "-g2012",
                "-o",
                str(out_vvp),
                str(self.rtl / "spi_slave.v"),
                str(self.rtl / "spi_slave_top.v"),
                str(self.tb / "tb_spi_slave.v"),
            ]
            try:
                c = subprocess.run(cmd_c, capture_output=True, text=True, timeout=120)
                if c.returncode != 0:
                    raise RuntimeError((c.stdout or "") + (c.stderr or ""))
                r = subprocess.run([self._vvp, str(out_vvp)], capture_output=True, text=True, timeout=120)
                log = (r.stdout or "") + (r.stderr or "")
            except Exception as ex:  # noqa: BLE001
                self.stats.process_faults += 1
                ms = (time.perf_counter() - t0) * 1000
                self.stats.last_sim_ms = ms
                self.stats.sim_count += 1
                out = {
                    "通过": False,
                    "失败条数": 1,
                    "耗时毫秒": round(ms, 2),
                    "节拍": [],
                    "日志摘要": f"仿真异常: {ex}",
                    "末态数据": None,
                    "末态身份": None,
                    "末态标志": None,
                    "末态忙": None,
                }
                self._last_sim = out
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
        }
        self._last_sim = out
        self.stats.history.append(
            {
                "时间": time.strftime("%Y-%m-%d %H:%M:%S"),
                "动作": "仿真",
                "耗时毫秒": round(ms, 2),
                "结果": "通过" if out["通过"] else "未过",
            }
        )
        return out

    def run_synth(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        if not self._yosys:
            self.stats.process_faults += 1
            self.stats.synth_count += 1
            ms = (time.perf_counter() - t0) * 1000
            self.stats.last_synth_ms = ms
            out = {
                "通过": False,
                "锁存告警": 1,
                "耗时毫秒": round(ms, 2),
                "说明": "未找到综合器，无法检查锁存",
            }
            self._last_synth = out
            return out

        script = f"""
read_verilog {self.rtl / 'spi_slave.v'} {self.rtl / 'spi_slave_top.v'}
hierarchy -check -top spi_slave_top
proc; opt
synth -top spi_slave_top
stat
"""
        try:
            r = subprocess.run(
                [self._yosys, "-Q", "-p", script],
                capture_output=True,
                text=True,
                timeout=180,
                cwd=str(self.root),
            )
            log = (r.stdout or "") + (r.stderr or "")
        except Exception as ex:  # noqa: BLE001
            self.stats.process_faults += 1
            ms = (time.perf_counter() - t0) * 1000
            self.stats.last_synth_ms = ms
            self.stats.synth_count += 1
            out = {"通过": False, "锁存告警": 1, "耗时毫秒": round(ms, 2), "说明": f"综合异常: {ex}"}
            self._last_synth = out
            return out

        latch_hits = len(re.findall(r"inferred latch", log, re.I))
        latch_hits += len(re.findall(r"\$_DLATCH", log))
        ms = (time.perf_counter() - t0) * 1000
        self.stats.last_synth_ms = ms
        self.stats.synth_count += 1
        ok = r.returncode == 0 and latch_hits == 0
        out = {
            "通过": ok,
            "锁存告警": latch_hits,
            "耗时毫秒": round(ms, 2),
            "说明": "综合无锁存告警" if ok else f"综合未过或出现锁存告警 {latch_hits}",
        }
        self._last_synth = out
        self.stats.history.append(
            {
                "时间": time.strftime("%Y-%m-%d %H:%M:%S"),
                "动作": "综合",
                "耗时毫秒": round(ms, 2),
                "结果": "通过" if ok else "未过",
            }
        )
        return out

    def line_view(self) -> dict[str, Any]:
        sim = self._last_sim or self.run_sim()
        last_rows = sim.get("节拍") or []
        last = last_rows[-1] if last_rows else {}
        return {
            "片选": last.get("片选"),
            "时钟": last.get("时钟"),
            "串入": last.get("串入"),
            "串出": last.get("串出"),
            "忙": sim.get("末态忙") or last.get("忙"),
            "说明": "取最近一次仿真末态线电平；未跑过则先自动仿真。",
            "仿真通过": sim.get("通过"),
        }

    def regs_view(self) -> dict[str, Any]:
        sim = self._last_sim or self.run_sim()
        last_rows = sim.get("节拍") or []
        last = last_rows[-1] if last_rows else {}
        return {
            "身份": sim.get("末态身份"),
            "状态": last.get("状态"),
            "数据": sim.get("末态数据"),
            "控制": sim.get("末态控制"),
            "计数": sim.get("末态计数"),
            "标志": sim.get("末态标志"),
            "影子": sim.get("末态影子"),
            "版本": sim.get("末态版本"),
            "册": REGISTERS,
            "仿真通过": sim.get("通过"),
            "说明": "取最近一次仿真末态寄存器。",
        }

    def wave_view(self) -> dict[str, Any]:
        sim = self._last_sim or self.run_sim()
        return {"节拍": sim.get("节拍") or [], "摘要": sim.get("日志摘要"), "通过": sim.get("通过")}

    def run_drill(self, code: str) -> dict[str, Any]:
        meta = next((d for d in DRILLS if d["编号"] == code), None)
        if not meta:
            raise ValueError(f"未知试炼 {code}")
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
            # 复位后曾出现数据零且身份 A5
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
        return {
            "编号": code,
            "标题": meta["标题"],
            "核对通过": passed,
            "说明": detail,
            "耗时毫秒": sim.get("耗时毫秒"),
            "进程异常": 0,
        }

    def run_all_drills(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        rows = [self.run_drill(d["编号"]) for d in DRILLS]
        ms = (time.perf_counter() - t0) * 1000
        fails = sum(1 for r in rows if not r["核对通过"])
        return {
            "明细": rows,
            "未过条数": fails,
            "耗时毫秒": round(ms, 2),
            "进程异常合计": self.stats.process_faults,
            "整批通过": fails == 0,
        }

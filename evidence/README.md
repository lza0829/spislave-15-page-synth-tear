# 轮次证据（红态 / 绿态两份时刻可对）

本目录留存同一次验收中两个可对时刻的片况摘要快照（与 `data/rounds/` 落盘内容同源，
`data/` 在 `.gitignore` 内，故把人读快照复制到此处入库）：

- `red-round-001-latch.txt`：**红态**。仿真对拍通过、寄存墙有数据，但综合跑的是负例夹具
  `synth/latch_bait.v`，命中 2 处锁存告警，综合闸红；摘要如实写 `整包通过：否`。
- `green-round-002-all-gates.txt`：**绿态**。五门（进程异常、仿真对拍、锁存告警、
  仿真耗时、综合耗时）同轮齐绿，运行灯三计数较开轮前全部前进，四项关键试炼
  （B08 整包仿真收口、B02 写数据读回、B12 忙灯收口、B09 计数前进）同轮通过，
  摘要写 `整包通过：是`。

两份文件头部的 `开轮/收口` 时间戳互不相同、先后可对。

## 复现方式

容器内（apt 版 iverilog/yosys 在标准路径，无需额外环境变量）：

```bash
pytest backend/tests/test_acceptance.py -v
```

容器外用户态工具链（解包 deb 到某前缀 `$EDA`）：

```bash
IVERILOG_BIN=$EDA/bin/iverilog VVP_BIN=$EDA/bin/vvp YOSYS_BIN=$EDA/bin/yosys \
IVL_LIBDIR=$EDA/lib/x86_64-linux-gnu/ivl VVP_LIBDIR=$EDA/lib/x86_64-linux-gnu/ivl \
EDA_LD_LIBRARY_PATH=$EDA/lib/x86_64-linux-gnu \
  pytest backend/tests/test_acceptance.py -v
```

真实 HTTP 链路（先起 uvicorn，再跑）：`python /tmp/smoke/http_smoke.py`（脚本按本机路径放置）。

## 防撕裂约定

- 五门只由**当前轮**槽位计算：本轮没跑仿真/综合，对应门直接红，不回翻邻轮旧结果。
- 负例综合只允许占据它自己那一轮；新开轮后门闩全部回到缺项红态。
- 页面片况摘要与 `GET /api/export/summary` 读同一份轮次视图，结论不可能相反。

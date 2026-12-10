import { useCallback, useEffect, useState } from 'react'

const tabs = ['片册厅', '线态板', '寄存墙', '对谈席', '节拍卷', '综合闸', '试炼单', '片况摘要', '运行灯']

async function api(path, opts) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!res.ok) {
    const t = await res.text()
    throw new Error(t || res.statusText)
  }
  return res.json()
}

function Badge({ ok, text }) {
  return <span className={`badge ${ok ? 'ok' : 'bad'}`}>{text}</span>
}

function RoundTag({ round }) {
  if (!round) return <span className="muted">未开轮</span>
  return (
    <span className={`chip ${round.状态 === '已收口' ? 'on' : ''}`}>
      第 {round.轮号} 轮 · {round.状态}
      {round.五门齐绿 ? ' · 五门齐绿' : ''}
    </span>
  )
}

export default function App() {
  const [tab, setTab] = useState('片册厅')
  const [busy, setBusy] = useState(false)
  const [flash, setFlash] = useState('')
  const [status, setStatus] = useState(null)
  const [catalog, setCatalog] = useState(null)
  const [lines, setLines] = useState(null)
  const [regs, setRegs] = useState(null)
  const [wave, setWave] = useState(null)
  const [limits, setLimits] = useState(null)
  const [round, setRound] = useState(null)
  const [drills, setDrills] = useState([])
  const [drillRows, setDrillRows] = useState([])
  const [exportData, setExportData] = useState(null)

  const refreshStatus = useCallback(async () => {
    setStatus(await api('/api/status'))
  }, [])

  const refreshRound = useCallback(async () => {
    try {
      setRound(await api('/api/round/current'))
    } catch {
      setRound(null)
    }
  }, [])

  const loadTab = useCallback(
    async (name) => {
      setBusy(true)
      setFlash('')
      try {
        await refreshRound()
        if (name === '运行灯' || name === '片册厅') await refreshStatus()
        if (name === '片册厅') setCatalog(await api('/api/catalog'))
        if (name === '线态板' || name === '对谈席') {
          setLines(await api('/api/lines'))
          setWave(await api('/api/wave'))
        }
        if (name === '寄存墙') setRegs(await api('/api/regs'))
        if (name === '节拍卷') setWave(await api('/api/wave'))
        if (name === '综合闸') {
          const r = await api('/api/limits')
          setLimits(r.门槛)
        }
        if (name === '试炼单') {
          const d = await api('/api/drills')
          setDrills(d.试炼 || [])
        }
        if (name === '片况摘要') {
          try {
            setExportData(await api('/api/export/summary'))
          } catch (e) {
            setExportData(null)
            setFlash(String(e.message || e))
          }
        }
      } catch (e) {
        setFlash(String(e.message || e))
      } finally {
        setBusy(false)
      }
    },
    [refreshRound, refreshStatus],
  )

  useEffect(() => {
    loadTab(tab)
  }, [tab, loadTab])

  useEffect(() => {
    refreshStatus().catch(() => {})
    refreshRound().catch(() => {})
  }, [refreshStatus, refreshRound])

  async function openRound() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/round/open', { method: 'POST' })
      setRound(r)
      setDrillRows([])
      setExportData(null)
      setFlash(`第 ${r.轮号} 轮已开，五门只认本轮`)
      await refreshStatus()
      await loadTab(tab)
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function closeRound() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/round/close', { method: 'POST' })
      setRound(r)
      setFlash(
        r.整包通过
          ? `第 ${r.轮号} 轮收口 · 整包通过，快照已落盘`
          : `第 ${r.轮号} 轮收口 · 整包未过：${r.整包未过原因.join('；')}`,
      )
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function runSim() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/sim/run', { method: 'POST' })
      setRound(r.轮次)
      setWave({ 节拍: r.仿真?.节拍 || [], 摘要: r.仿真?.日志摘要, 通过: r.仿真?.通过 })
      setLimits(r.门槛)
      setFlash(`${r.仿真?.日志摘要}（第 ${r.轮次.轮号} 轮，覆盖档 ${r.仿真?.覆盖档?.join(',')}）`)
      await refreshStatus()
      if (tab === '线态板' || tab === '对谈席') setLines(await api('/api/lines'))
      if (tab === '寄存墙') setRegs(await api('/api/regs'))
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function runSynth(negative) {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/synth/run', {
        method: 'POST',
        body: JSON.stringify({ 负例: negative }),
      })
      setRound(r.轮次)
      setLimits(r.门槛)
      setFlash(`${r.综合?.说明}（第 ${r.轮次.轮号} 轮）`)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function runDrill(code) {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/drill/run', {
        method: 'POST',
        body: JSON.stringify({ 编号: code }),
      })
      setRound(r.轮次)
      const row = r.结果
      setDrillRows((prev) => {
        const rest = prev.filter((x) => x.编号 !== row.编号)
        return [...rest, row]
      })
      setFlash(`${row.标题} · ${row.核对通过 ? '通过' : '未过'} · ${row.说明}`)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function runAllDrills() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/drill/run-all', { method: 'POST' })
      setRound(r.轮次)
      setDrillRows(r.明细 || [])
      setLimits(r.门槛)
      setFlash(`整批试炼 · 未过 ${r.未过条数} · 耗时 ${r.耗时毫秒} ms（第 ${r.轮次.轮号} 轮）`)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function exportSummary() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/export/summary')
      setExportData(r)
      setFlash(
        r.整包通过
          ? `片况摘要已导出 · 第 ${r.轮号} 轮门闩齐绿`
          : `片况摘要已导出 · 第 ${r.轮号} 轮仍有门闩未过，整包不写通过`,
      )
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  const gateAllGreen = round?.五门齐绿

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand-mark">
          <h1>片从</h1>
          <span>串行从片观测台 · 装帧与寄存器门闩</span>
        </div>
        <div className="live-chips">
          <span className={`chip ${status?.仿真器就绪 ? 'on' : 'off'}`}>
            仿真器 {status?.仿真器就绪 ? '就绪' : '未就绪'}
          </span>
          <span className={`chip ${status?.综合器就绪 ? 'on' : 'off'}`}>
            综合器 {status?.综合器就绪 ? '就绪' : '未就绪'}
          </span>
          <span className="chip">仿真 {status?.仿真次数 ?? 0}</span>
          <span className="chip">综合 {status?.综合次数 ?? 0}</span>
          <span className="chip">试炼 {status?.试炼次数 ?? 0}</span>
          <RoundTag round={round} />
        </div>
      </header>

      <nav className="nav-rail">
        {tabs.map((name) => (
          <button key={name} className={tab === name ? 'active' : ''} onClick={() => setTab(name)}>
            {name}
          </button>
        ))}
        <span style={{ flex: 1 }} />
        <button className="action" style={{ padding: '0.4rem 0.8rem' }} disabled={busy} onClick={openRound}>
          开轮
        </button>
        <button className="action secondary" style={{ padding: '0.4rem 0.8rem' }} disabled={busy} onClick={closeRound}>
          收轮
        </button>
      </nav>

      <main className="main">
        {flash && <div className="flash">{flash}</div>}

        {tab === '片册厅' && (
          <section className="panel">
            <h2>片册厅 <RoundTag round={round} /></h2>
            <p className="lead">四套时序档从片实例。页面只展示表格与摘要，不堆原始数据块。</p>
            <div className="toolbar">
              <button className="action secondary" disabled={busy} onClick={() => loadTab('片册厅')}>
                刷新片册
              </button>
              <button className="action" disabled={busy} onClick={runSim}>
                跑仿真
              </button>
              <button className="action" disabled={busy} onClick={exportSummary}>
                导出片况摘要
              </button>
            </div>
            <div className="scroll">
              <table>
                <thead>
                  <tr>
                    <th>编号</th>
                    <th>片名</th>
                    <th>时钟极性</th>
                    <th>采样相位</th>
                    <th>位宽</th>
                    <th>寄存器格</th>
                    <th>说明</th>
                  </tr>
                </thead>
                <tbody>
                  {(catalog?.实例 || []).map((p) => (
                    <tr key={p.编号}>
                      <td>{p.编号}</td>
                      <td>{p.片名}</td>
                      <td>{p.时钟极性}</td>
                      <td>{p.采样相位}</td>
                      <td>{p.位宽}</td>
                      <td>{p.寄存器格}</td>
                      <td>{p.说明}</td>
                    </tr>
                  ))}
                  {!catalog?.实例?.length && (
                    <tr>
                      <td colSpan={7} className="muted">
                        暂无实例。
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            {exportData && <pre className="export-box">{exportData.正文}</pre>}
          </section>
        )}

        {tab === '线态板' && (
          <section className="panel">
            <h2>线态板 <RoundTag round={round} /></h2>
            <p className="lead">片选、时钟、串入串出与忙灯末态（只取本轮仿真）。</p>
            <div className="toolbar">
              <button className="action" disabled={busy} onClick={runSim}>
                跑仿真
              </button>
              <button className="action secondary" disabled={busy} onClick={() => loadTab('线态板')}>
                刷新线态
              </button>
            </div>
            <div className="wire-board">
              <div className="wire">
                <div className="name">片选</div>
                <div className="val">{lines?.片选 ?? '-'}</div>
              </div>
              <div className="wire">
                <div className="name">时钟</div>
                <div className="val">{lines?.时钟 ?? '-'}</div>
              </div>
              <div className="wire">
                <div className="name">串入</div>
                <div className="val">{lines?.串入 ?? '-'}</div>
              </div>
              <div className="wire">
                <div className="name">串出</div>
                <div className="val">{lines?.串出 ?? '-'}</div>
              </div>
              <div className="wire">
                <div className="name">忙灯</div>
                <div className="val">{lines?.忙 ?? '-'}</div>
              </div>
            </div>
            <p className="lead" style={{ marginTop: '1rem' }}>
              仿真 {lines?.仿真通过 ? <Badge ok text="通过" /> : <Badge ok={false} text="未过或未跑" />}
              {lines?.末态档 != null && ` · 末态档 ${lines.末态档}`}
            </p>
          </section>
        )}

        {tab === '寄存墙' && (
          <section className="panel">
            <h2>寄存墙 <RoundTag round={round} /></h2>
            <p className="lead">
              八格寄存器末值（只取本轮仿真）。身份与版本只读。
              覆盖档：{regs?.覆盖档?.length ? regs.覆盖档.join('、') : '—'} · 末态档：{regs?.末态档 ?? '—'}
            </p>
            <div className="toolbar">
              <button className="action" disabled={busy} onClick={runSim}>
                跑仿真
              </button>
              <button className="action secondary" disabled={busy} onClick={() => loadTab('寄存墙')}>
                刷新寄存
              </button>
            </div>
            <div className="kv">
              {[
                ['身份', regs?.身份],
                ['状态', regs?.状态],
                ['控制', regs?.控制],
                ['数据', regs?.数据],
                ['计数', regs?.计数],
                ['标志', regs?.标志],
                ['影子', regs?.影子],
                ['版本', regs?.版本],
              ].map(([k, v]) => (
                <div className="card" key={k}>
                  <div className="k">{k}</div>
                  <div className="v">{v ?? '-'}</div>
                </div>
              ))}
            </div>
            <div className="scroll" style={{ marginTop: '1rem' }}>
              <table>
                <thead>
                  <tr>
                    <th>址</th>
                    <th>名</th>
                    <th>可写</th>
                    <th>说明</th>
                  </tr>
                </thead>
                <tbody>
                  {(regs?.册 || catalog?.寄存器 || []).map((r) => (
                    <tr key={r.址}>
                      <td>{r.址}</td>
                      <td>{r.名}</td>
                      <td>{r.可写}</td>
                      <td>{r.说明}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {tab === '对谈席' && (
          <section className="panel">
            <h2>对谈席 <RoundTag round={round} /></h2>
            <p className="lead">主端激励后的读写结果摘要。只看表格，不贴原始数据块。</p>
            <div className="toolbar">
              <button className="action" disabled={busy} onClick={runSim}>
                跑仿真
              </button>
            </div>
            <div className="kv">
              <div className="card">
                <div className="k">节拍行数</div>
                <div className="v">{(wave?.节拍 || []).length}</div>
              </div>
              <div className="card">
                <div className="k">仿真</div>
                <div className="v">{wave?.通过 ? '通过' : '未过'}</div>
              </div>
              <div className="card">
                <div className="k">覆盖档</div>
                <div className="v">{(wave?.覆盖档 || []).join('、') || '—'}</div>
              </div>
              <div className="card">
                <div className="k">摘要</div>
                <div className="v" style={{ fontSize: '0.95rem' }}>
                  {wave?.摘要 || '-'}
                </div>
              </div>
            </div>
          </section>
        )}

        {tab === '节拍卷' && (
          <section className="panel">
            <h2>节拍卷 <RoundTag round={round} /></h2>
            <p className="lead">仿真节拍表。可纵览片选与寄存器随拍变化，档号随拍可见。</p>
            <div className="toolbar">
              <button className="action" disabled={busy} onClick={runSim}>
                跑仿真
              </button>
              <button className="action secondary" disabled={busy} onClick={() => loadTab('节拍卷')}>
                刷新节拍
              </button>
            </div>
            <div className="scroll">
              <table>
                <thead>
                  <tr>
                    <th>节拍</th>
                    <th>时序档</th>
                    <th>片选</th>
                    <th>时钟</th>
                    <th>串入</th>
                    <th>串出</th>
                    <th>忙</th>
                    <th>身份</th>
                    <th>数据</th>
                    <th>标志</th>
                    <th>计数</th>
                  </tr>
                </thead>
                <tbody>
                  {(wave?.节拍 || []).slice(-80).map((r) => (
                    <tr key={r.节拍}>
                      <td>{r.节拍}</td>
                      <td>{r.时序档}</td>
                      <td>{r.片选}</td>
                      <td>{r.时钟}</td>
                      <td>{r.串入}</td>
                      <td>{r.串出}</td>
                      <td>{r.忙}</td>
                      <td>{r.身份}</td>
                      <td>{r.数据}</td>
                      <td>{r.标志}</td>
                      <td>{r.计数}</td>
                    </tr>
                  ))}
                  {!wave?.节拍?.length && (
                    <tr>
                      <td colSpan={11} className="muted">
                        本轮尚无节拍，先开轮再跑仿真。
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {tab === '综合闸' && (
          <section className="panel">
            <h2>综合闸 <RoundTag round={round} /></h2>
            <p className="lead">综合锁存检查与耗时门闩。五门须同轮同拍可齐；缺项即红，不借邻轮。</p>
            <div className="toolbar">
              <button className="action" disabled={busy} onClick={() => runSynth(false)}>
                跑综合
              </button>
              <button className="action secondary" disabled={busy} onClick={() => runSynth(true)}>
                跑负例综合（锁存红态试炼）
              </button>
              <button className="action" disabled={busy} onClick={runSim}>
                跑仿真
              </button>
              <button className="action secondary" disabled={busy} onClick={() => loadTab('综合闸')}>
                刷新门闩
              </button>
            </div>
            <p className="lead">
              五门齐绿：{gateAllGreen ? <Badge ok text="是" /> : <Badge ok={false} text="否" />}
              {round?.综合为负例 && ' · 当前综合槽位为负例，锁存门按红记'}
            </p>
            <div className="kv">
              {Object.entries(limits || {}).map(([name, g]) => (
                <div className="card" key={name}>
                  <div className="k">
                    {name} {g.通过 ? <Badge ok text="过" /> : <Badge ok={false} text="未过" />}
                  </div>
                  <div className="v" style={{ fontSize: '0.92rem', fontWeight: 500 }}>
                    {g.说明}
                    {g.实际毫秒 != null ? ` · ${g.实际毫秒} ms` : ''}
                    {g.实际 != null && g.实际毫秒 == null ? ` · 实际 ${g.实际}` : ''}
                  </div>
                </div>
              ))}
              {!limits && <p className="muted">尚未拉取门闩。</p>}
            </div>
          </section>
        )}

        {tab === '试炼单' && (
          <section className="panel">
            <h2>试炼单 <RoundTag round={round} /></h2>
            <p className="lead">内置装帧、读写、释放与标志类试炼，结果只记本轮。</p>
            <div className="toolbar">
              <button className="action" disabled={busy} onClick={runAllDrills}>
                跑全部试炼
              </button>
              <button className="action secondary" disabled={busy} onClick={() => loadTab('试炼单')}>
                刷新列表
              </button>
            </div>
            <div className="scroll">
              <table>
                <thead>
                  <tr>
                    <th>编号</th>
                    <th>标题</th>
                    <th>说明</th>
                    <th>期望</th>
                    <th>结果</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {drills.map((d) => {
                    const hit = drillRows.find((x) => x.编号 === d.编号)
                    return (
                      <tr key={d.编号}>
                        <td>{d.编号}</td>
                        <td>{d.标题}</td>
                        <td>{d.说明}</td>
                        <td>{d.期望}</td>
                        <td>
                          {hit ? (
                            <Badge ok={hit.核对通过} text={hit.核对通过 ? '通过' : '未过'} />
                          ) : (
                            <span className="muted">未跑</span>
                          )}
                        </td>
                        <td>
                          <button className="action secondary" disabled={busy} onClick={() => runDrill(d.编号)}>
                            跑试炼
                          </button>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {tab === '片况摘要' && (
          <section className="panel">
            <h2>片况摘要 <RoundTag round={round} /></h2>
            <p className="lead">
              页面摘要与 /api/export/summary 同源同轮；任一门红，整包不得写通过。
            </p>
            <div className="toolbar">
              <button className="action" disabled={busy} onClick={exportSummary}>
                拉取本轮片况摘要
              </button>
            </div>
            {exportData && (
              <>
                <p className="lead">
                  整包通过：
                  {exportData.整包通过 ? <Badge ok text="是" /> : <Badge ok={false} text="否" />}
                  {!exportData.整包通过 && (
                    <span className="muted"> · 原因：{exportData.整包未过原因.join('；')}</span>
                  )}
                </p>
                <pre className="export-box">{exportData.正文}</pre>
              </>
            )}
            {!exportData && <p className="muted">本轮尚无摘要。开轮并跑仿真/综合后再拉取。</p>}
          </section>
        )}

        {tab === '运行灯' && (
          <section className="panel">
            <h2>运行灯 <RoundTag round={round} /></h2>
            <p className="lead">{status?.说明 || '服务计数与工具就绪。'}</p>
            <div className="toolbar">
              <button className="action" disabled={busy} onClick={openRound}>
                开轮
              </button>
              <button className="action secondary" disabled={busy} onClick={closeRound}>
                收轮
              </button>
              <button className="action secondary" disabled={busy} onClick={() => loadTab('运行灯')}>
                刷新运行灯
              </button>
              <button className="action" disabled={busy} onClick={exportSummary}>
                导出片况摘要
              </button>
            </div>
            <div className="kv">
              <div className="card">
                <div className="k">仿真次数</div>
                <div className="v">{status?.仿真次数 ?? 0}</div>
              </div>
              <div className="card">
                <div className="k">综合次数</div>
                <div className="v">{status?.综合次数 ?? 0}</div>
              </div>
              <div className="card">
                <div className="k">试炼次数</div>
                <div className="v">{status?.试炼次数 ?? 0}</div>
              </div>
              <div className="card">
                <div className="k">进程异常</div>
                <div className="v">{status?.进程异常 ?? 0}</div>
              </div>
              <div className="card">
                <div className="k">实例数</div>
                <div className="v">{status?.实例数 ?? 0}</div>
              </div>
            </div>
            {round && (
              <div style={{ marginTop: '1rem' }}>
                <h3 style={{ fontSize: '1rem' }}>本轮次数核对（开轮前 → 当前）</h3>
                <table>
                  <thead>
                    <tr>
                      <th>计数器</th>
                      <th>开轮前</th>
                      <th>当前</th>
                      <th>前进</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(round.次数核对 || {}).map(([k, v]) => (
                      <tr key={k}>
                        <td>{k}</td>
                        <td>{v.开轮前}</td>
                        <td>{v.当前}</td>
                        <td>{v.前进 ? <Badge ok text="是" /> : <Badge ok={false} text="否" />}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {exportData && <pre className="export-box">{exportData.正文}</pre>}
          </section>
        )}
      </main>
    </div>
  )
}

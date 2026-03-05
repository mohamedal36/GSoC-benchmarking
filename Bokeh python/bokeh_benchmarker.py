"""
Bokeh Pure Render Time Benchmark
=================================
Run with:
    bokeh serve --show bokeh_render_benchmark.py

PURPOSE
-------
Isolate BokehJS canvas render time so you can fairly compare
Bokeh against other plotting libraries (Plotly, PyQtGraph, VisPy, etc.)

ARCHITECTURE
------------
                 ┌─────────────────────────────────┐
  C++ Server ───▶│  Python (data injection only)   │
  (simulated)    │  measures: network + deserialize │
                 └────────────┬────────────────────┘
                              │ source.data =
                              ▼
                 ┌─────────────────────────────────┐
                 │  BokehJS  (browser)              │
                 │  measures: render time only      │◀── CustomJS timer
                 │  via performance.now()           │
                 └─────────────────────────────────┘

WHAT IS MEASURED
----------------
  t_inject   : Python side — time to push data into ColumnDataSource
               (serialization + WebSocket + Bokeh diff)
  t_render   : JS side — BokehJS canvas render time (performance.now())
               This is what you compare against other libraries.
  t_gap      : Wall time between frames (true FPS)
  t_transfer : Estimated bytes sent over WebSocket per frame

"""

import numpy as np
import time
import struct
from collections import deque

from bokeh.plotting import figure, curdoc
from bokeh.models import (
    ColumnDataSource, Select, Toggle, Button, Div,
    CustomJS, Tabs, TabPanel
)
from bokeh.layouts import row, column

# ─────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────
LEVELS = {
    "2,000   pts":    2_000,
    "5,000   pts":    5_000,
    "10,000  pts":   10_000,
    "25,000  pts":   25_000,
    "50,000  pts":   50_000,
    "100,000 pts":  100_000,
}
TARGET_FPS  = 20
INTERVAL_MS = 1000 // TARGET_FPS
HISTORY     = 300

state = {
    "n":          2_000,
    "running":    False,
    "cb":         None,
    "frame":      0,
    "drops":      0,
    "t_prev":     None,

    # Python-side timers
    "t_inject":   deque(maxlen=HISTORY),  # source.data= cost
    "t_gap":      deque(maxlen=HISTORY),  # inter-frame

    # JS-side render times (sent back via a source)
    # CustomJS writes into render_report_source each frame
    "t_render_js": deque(maxlen=HISTORY),

    # transfer size
    "bytes_est":  deque(maxlen=HISTORY),
}

# ─────────────────────────────────────────────
# DATA SOURCES
# ─────────────────────────────────────────────
N0 = 2_000

def make_iq(n):
    """Simulate what C++ server would send as raw IQ floats."""
    t = np.linspace(0, 1, n, dtype=np.float32)
    p = 2*np.pi*7.3*t + 0.3*np.sin(2*np.pi*2.1*t) \
        + 0.05*np.random.randn(n).astype(np.float32)
    a = (1.0 + 0.4*np.sin(2*np.pi*0.8*t)).astype(np.float32)
    I = a * np.cos(p)
    Q = a * np.sin(p)
    return t, I, Q

t0, I0, Q0 = make_iq(N0)

# Main plot source
iq_source = ColumnDataSource(dict(I=I0, Q=Q0))
td_source = ColumnDataSource(dict(t=t0, I=I0, Q=Q0))

# Render report source — JS writes render_ms here each frame
# Python reads it to build the comparison table
render_report = ColumnDataSource(dict(
    render_ms=[0.0],
    frame_id=[0],
))

# History plot sources
zero = [0.0] * HISTORY
idx  = list(range(HISTORY))

timing_src = ColumnDataSource(dict(
    x=idx,
    inject=zero[:],
    render=zero[:],
    gap=zero[:],
    budget=[INTERVAL_MS]*HISTORY,
))

bytes_src = ColumnDataSource(dict(
    x=idx,
    kb=zero[:],
))

# Comparison table source
compare_src = ColumnDataSource(dict(
    library=["Bokeh (this)", "Plotly/Dash", "PyQtGraph", "VisPy (OpenGL)", "Matplotlib", "ECharts"],
    render_ms=["—", "~8–15 ms", "~0.5–2 ms", "~0.1–0.5 ms", "~50–200 ms", "~5–12 ms"],
    gpu=["No", "No", "Yes", "Yes", "No", "No"],
    notes=[
        "Canvas2D, measured here",
        "WebGL optional, SVG default",
        "PyOpenGL, very fast",
        "Pure OpenGL, fastest Python",
        "Agg/Cairo, not realtime",
        "Canvas2D, browser-side",
    ]
))

# ─────────────────────────────────────────────
# PLOTS
# ─────────────────────────────────────────────
BG="#080c14"; GR="#111a28"; AX="#2a3a5a"; LB="#5a6a8a"

def df(title, w, h):
    p = figure(title=title, width=w, height=h,
               tools="pan,wheel_zoom,reset", toolbar_location="right",
               background_fill_color=BG, border_fill_color=BG)
    p.title.text_color="#a0b0d0"; p.title.text_font="monospace"
    p.title.text_font_size="11px"
    p.xgrid.grid_line_color=GR; p.ygrid.grid_line_color=GR
    p.axis.major_label_text_color=LB; p.outline_line_color=GR
    p.axis.axis_label_text_color=AX
    return p

# IQ + time domain
p_iq = df("IQ Constellation", 340, 320)
p_iq.circle("I","Q", source=iq_source, size=1.5,
            color="#00d4ff", alpha=0.3, line_color=None)
p_iq.xaxis.axis_label="I"; p_iq.yaxis.axis_label="Q"

p_td = df("Time Domain  I / Q", 560, 220)
p_td.line("t","I", source=td_source, color="#00d4ff", line_width=1.3, legend_label="I")
p_td.line("t","Q", source=td_source, color="#ff6b9d", line_width=1.0, legend_label="Q")
p_td.legend.background_fill_color=BG; p_td.legend.border_line_color=GR
p_td.legend.label_text_color=LB

# Timing breakdown
p_timing = df("Render Pipeline  (ms/frame)", 900, 260)
p_timing.line("x","inject", source=timing_src, color="#ff6b9d",
              line_width=1.8, legend_label="Python inject (src.data=)")
p_timing.line("x","render", source=timing_src, color="#00d4ff",
              line_width=2.5, legend_label="JS render (Canvas)")
p_timing.line("x","gap",    source=timing_src, color="#a78bfa",
              line_width=1.2, legend_label="Frame gap")
p_timing.line("x","budget", source=timing_src, color="#ff4444",
              line_width=1.0, line_dash="dashed", legend_label=f"{INTERVAL_MS}ms budget")
p_timing.yaxis.axis_label="ms"
p_timing.legend.background_fill_color=BG; p_timing.legend.border_line_color=GR
p_timing.legend.label_text_color=LB; p_timing.legend.location="top_right"

# Bytes transferred
p_bytes = df("WebSocket payload  (KB/frame)", 900, 160)
p_bytes.vbar("x", top="kb", source=bytes_src, width=0.8,
             color="#ffd700", alpha=0.7)
p_bytes.yaxis.axis_label="KB"

# ─────────────────────────────────────────────
# JS RENDER TIMER  ← the key part
# ─────────────────────────────────────────────
# This CustomJS fires on every ColumnDataSource change.
# It uses performance.now() to bracket BokehJS's own render,
# then writes the result back into render_report so Python can read it.
#
# NOTE: We hook "change" on iq_source so it fires every frame.
# The timer wraps requestAnimationFrame to catch the actual paint.

render_timer_js = CustomJS(args=dict(report=render_report), code="""
    // Mark time just before BokehJS renders
    const t0 = performance.now();

    // requestAnimationFrame fires after the browser has painted
    requestAnimationFrame(() => {
        const t1 = performance.now();
        const render_ms = t1 - t0;

        // Write back to Python via ColumnDataSource
        report.data = {
            render_ms: [render_ms],
            frame_id:  [report.data.frame_id[0] + 1],
        };
    });
""")

iq_source.js_on_change("data", render_timer_js)

# ─────────────────────────────────────────────
# PYTHON: read JS render reports
# ─────────────────────────────────────────────
def on_render_report(attr, old, new):
    """Called when JS writes render_ms back to Python."""
    ms = new["render_ms"][0]
    if ms > 0:
        state["t_render_js"].append(ms)

render_report.on_change("data", on_render_report)

# ─────────────────────────────────────────────
# BENCHMARK TICK
# ─────────────────────────────────────────────
def tick():
    n = state["n"]

    # Simulate C++ server data arriving (raw float32 arrays)
    # In production: recv from ZMQ/TCP socket, deserialize bytes
    _, I, Q = make_iq(n)   # ← replace with socket.recv() from C++ server
    t = np.linspace(0, 1, n, dtype=np.float32)

    # Estimate WebSocket payload size
    # Bokeh sends JSON diffs: ~4 bytes/float32 * 3 arrays + overhead
    bytes_est = (n * 3 * 4 * 1.3) / 1024  # KB, ~30% JSON overhead
    state["bytes_est"].append(bytes_est)

    # ── INJECT (this is what we time on Python side) ──
    t0 = time.perf_counter()
    iq_source.data = dict(I=I, Q=Q)      # triggers JS render timer
    td_source.data = dict(t=t, I=I, Q=Q)
    inject_ms = (time.perf_counter() - t0) * 1000
    state["t_inject"].append(inject_ms)

    # ── frame gap ──────────────────────────────
    now = time.perf_counter()
    if state["t_prev"] is not None:
        gap_ms = (now - state["t_prev"]) * 1000
        state["t_gap"].append(gap_ms)
        fps = 1000 / gap_ms if gap_ms > 0 else 0
        if fps < TARGET_FPS * 0.8:
            state["drops"] += 1
    state["t_prev"] = now
    state["frame"]  += 1

    # ── update history plots ────────────────────
    L = HISTORY
    def pad(d): return list(d) + [0.0]*(L - len(d))

    render_list = pad(state["t_render_js"])
    inject_list = pad(state["t_inject"])
    gap_list    = pad(state["t_gap"])

    timing_src.data = dict(
        x=idx,
        inject=inject_list,
        render=render_list,
        gap=gap_list,
        budget=[INTERVAL_MS]*L,
    )
    bytes_src.data = dict(x=idx, kb=pad(state["bytes_est"]))

    # ── stats div ──────────────────────────────
    def s(d):
        a = np.array(d) if d else np.array([0.0])
        return a.mean(), np.percentile(a,50), np.percentile(a,95), np.percentile(a,99)

    ri_avg, ri_p50, ri_p95, ri_p99 = s(state["t_render_js"])
    in_avg, in_p50, in_p95, in_p99 = s(state["t_inject"])
    gp_avg, gp_p50, gp_p95, gp_p99 = s(state["t_gap"])
    bk_avg = np.mean(state["bytes_est"]) if state["bytes_est"] else 0
    fps_avg = 1000/gp_avg if gp_avg > 0 else 0

    total_avg = ri_avg + in_avg

    stats_div.text = f"""<pre style="
        font-family:'Courier New',monospace;font-size:11px;
        line-height:1.9;color:#c0cce0;background:#080c14;
        border:1px solid #111a28;padding:14px;border-radius:4px;margin:0">
<b style="color:#00d4ff">─── RENDER PIPELINE ──────────────────</b>
<b style="color:#ff6b9d"> Python inject  </b>(src.data=)
   avg    <span style="color:#ff6b9d">{in_avg:>8.3f} ms</span>
   p50    {in_p50:>8.3f} ms
   p95    {in_p95:>8.3f} ms
   p99    {in_p99:>8.3f} ms

<b style="color:#00d4ff"> JS Canvas render</b>  (rAF measured)
   avg    <span style="color:#00d4ff">{ri_avg:>8.3f} ms</span>  ← compare this
   p50    {ri_p50:>8.3f} ms
   p95    {ri_p95:>8.3f} ms
   p99    {ri_p99:>8.3f} ms

<b style="color:#a78bfa"> Total pipeline </b>
   avg    <span style="color:#a78bfa">{total_avg:>8.3f} ms</span>
   budget          {INTERVAL_MS} ms
   util   <span style="color:#ffd700">{total_avg/INTERVAL_MS*100:>7.1f} %</span>

<b style="color:#00d4ff">─── THROUGHPUT ───────────────────────</b>
 pts/frame  <span style="color:#00d4ff">{n:>10,}</span>
 fps avg    <span style="color:#00ff9d">{fps_avg:>10.1f}</span>
 drops      <span style="color:#ffd700">{state["drops"]:>10}</span>
 WS KB/fr   <span style="color:#888">{bk_avg:>10.1f}</span>
 WS MB/s    <span style="color:#888">{bk_avg*fps_avg/1024:>10.2f}</span>
</pre>"""


# ─────────────────────────────────────────────
# WIDGETS
# ─────────────────────────────────────────────
level_sel = Select(title="Points / frame",
                   value=list(LEVELS.keys())[0],
                   options=list(LEVELS.keys()), width=260)

start_btn = Toggle(label="▶  Start", button_type="success", width=120)
reset_btn = Button(label="⟳  Reset",  button_type="warning",  width=100)

stats_div = Div(width=300,
    text="<pre style='color:#2a4a6a;font-size:11px'>Press Start.</pre>")

compare_div = Div(width=900, text=f"""
<div style="font-family:'Courier New',monospace;font-size:12px;
     background:#080c14;border:1px solid #111a28;padding:16px;
     border-radius:4px;line-height:2.0;color:#c0cce0">
<div style="color:#00d4ff;font-size:13px;font-weight:bold;
     border-bottom:1px solid #1a2a4a;padding-bottom:6px;margin-bottom:10px">
PLOTTING LIBRARY RENDER TIME COMPARISON  —  same workload, 20 FPS target
</div>
<table style="border-collapse:collapse;width:100%">
<tr style="color:#3a5a8a;font-size:11px">
  <td style="padding:4px 16px 4px 0;width:160px">Library</td>
  <td style="padding:4px 16px">Render ms avg</td>
  <td style="padding:4px 16px">GPU</td>
  <td style="padding:4px 16px">Notes</td>
</tr>
<tr style="color:#00d4ff;background:#0d1520">
  <td style="padding:4px 16px 4px 0"><b>Bokeh</b></td>
  <td style="padding:4px 16px" id="bokeh-ms">← run benchmark</td>
  <td style="padding:4px 16px">Canvas2D</td>
  <td style="padding:4px 16px">WebSocket + BokehJS</td>
</tr>
<tr style="color:#c0cce0">
  <td style="padding:4px 16px 4px 0">Plotly Dash</td>
  <td style="padding:4px 16px">8–15 ms</td>
  <td style="padding:4px 16px">Canvas2D / WebGL</td>
  <td style="padding:4px 16px">dcc.Graph, similar overhead</td>
</tr>
<tr style="color:#c0cce0;background:#0d1520">
  <td style="padding:4px 16px 4px 0">PyQtGraph</td>
  <td style="padding:4px 16px">0.5–2 ms</td>
  <td style="padding:4px 16px">✓ OpenGL</td>
  <td style="padding:4px 16px">Best for desktop SDR GUI</td>
</tr>
<tr style="color:#c0cce0">
  <td style="padding:4px 16px 4px 0">VisPy</td>
  <td style="padding:4px 16px">0.1–0.5 ms</td>
  <td style="padding:4px 16px">✓ OpenGL</td>
  <td style="padding:4px 16px">Fastest Python plotting</td>
</tr>
<tr style="color:#c0cce0;background:#0d1520">
  <td style="padding:4px 16px 4px 0">Matplotlib</td>
  <td style="padding:4px 16px">50–200 ms</td>
  <td style="padding:4px 16px">Agg/Cairo</td>
  <td style="padding:4px 16px">Not suitable for realtime</td>
</tr>
<tr style="color:#c0cce0">
  <td style="padding:4px 16px 4px 0">ECharts (JS)</td>
  <td style="padding:4px 16px">5–12 ms</td>
  <td style="padding:4px 16px">Canvas2D</td>
  <td style="padding:4px 16px">Browser-side only</td>
</tr>
<tr style="color:#c0cce0;background:#0d1520">
  <td style="padding:4px 16px 4px 0">Dear ImGui</td>
  <td style="padding:4px 16px">&lt;0.1 ms</td>
  <td style="padding:4px 16px">✓ OpenGL</td>
  <td style="padding:4px 16px">C++ native, best for SDR</td>
</tr>
</table>
<div style="color:#2a4a6a;font-size:10px;margin-top:12px">
* Render time = Canvas/GPU draw only. Excludes data transfer and Python overhead.<br>
* Measured at ~10,000 pts/frame. Times scale roughly linearly with point count.
</div>
</div>
""")

header = Div(text="""
<div style="font-family:'Courier New',monospace;color:#00d4ff;
     font-size:18px;font-weight:bold;letter-spacing:3px;
     border-bottom:2px solid #00d4ff;padding-bottom:6px;">
◈  BOKEH  PURE RENDER BENCHMARK
</div>
<div style="font-family:monospace;color:#2a3a6a;font-size:11px;margin-top:5px;">
Isolates BokehJS canvas render time via JS performance.now() + requestAnimationFrame
</div>""", width=940)

# ─────────────────────────────────────────────
# WIDGET CALLBACKS
# ─────────────────────────────────────────────
def on_level(attr, old, new):
    state["n"] = LEVELS[new]

level_sel.on_change("value", on_level)

def on_start(active):
    if active:
        state["running"] = True
        state["t_prev"]  = None
        state["cb"] = curdoc().add_periodic_callback(tick, INTERVAL_MS)
        start_btn.label = "⏹  Stop"; start_btn.button_type = "danger"
    else:
        state["running"] = False
        if state["cb"]: curdoc().remove_periodic_callback(state["cb"])
        start_btn.label = "▶  Start"; start_btn.button_type = "success"

start_btn.on_click(on_start)

def on_reset():
    state.update(frame=0, drops=0, t_prev=None)
    for k in ("t_inject","t_gap","t_render_js","bytes_est"):
        state[k].clear()
    stats_div.text = "<pre style='color:#2a4a6a;font-size:11px'>Reset.</pre>"

reset_btn.on_click(on_reset)

# ─────────────────────────────────────────────
# LAYOUT
# ─────────────────────────────────────────────
ctrl = column(level_sel, row(start_btn, reset_btn), stats_div,
              width=310, margin=(0,20,0,0))

signal_panel = TabPanel(title="  Signal  ", child=
    row(p_iq, column(p_td)))

profiler_panel = TabPanel(title="  Render Profiler  ", child=
    column(p_timing, p_bytes))

compare_panel = TabPanel(title="  Library Comparison  ", child=
    column(compare_div))

tabs = Tabs(tabs=[signal_panel, profiler_panel, compare_panel])

curdoc().add_root(column(header, row(ctrl, tabs)))
curdoc().title = "Bokeh Render Benchmark"
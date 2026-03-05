# Bokeh Render Benchmark — Results & Run Guide

This repository contains a benchmark that isolates BokehJS canvas render time. The benchmark pushes simulated IQ data from Python to a `ColumnDataSource` and measures the JavaScript-side render time using `performance.now()` + `requestAnimationFrame`.

## What this measures
- JS canvas render time (BokehJS) — measured in the browser using `performance.now()` across rAF (render-only). This is the primary number for library comparisons.
- Python inject time: time to assign `source.data` (serialization + WebSocket + Bokeh diff) measured on the Python side — useful for end-to-end pipeline comparisons but excluded from the pure-render comparison.
- Frame gap (true wall-clock FPS), and an estimated WebSocket payload size in KB/frame.

This benchmark does NOT measure:
- WebSocket network latency or external network variability
- JSON serialization/deserialization overhead beyond what the Bokeh client does
- Other Python application overhead (unless it influences `source.data=` timing)

The benchmark script is `bokeh_benchmarker.py` (in this folder). It exposes a UI and a stats panel that shows the summary metrics.

## How to run the Bokeh benchmark
1. From this folder, start the Bokeh server pointing at the script:

```bash
bokeh serve --show "bokeh_benchmarker.py"
```

## Results images

![](/Bokeh%20python/imgs/1.png)
![](/Bokeh%20python/imgs/2.png)
![](/Bokeh%20python/imgs/3.png)
![](/Bokeh%20python/imgs/4.png)



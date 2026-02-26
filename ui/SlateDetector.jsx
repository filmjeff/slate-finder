import { useState, useRef, useEffect, useCallback } from "react";

const API_BASE = "http://127.0.0.1:5050";

const STAGES = [
  { id: "decode", label: "DECODE", sub: "Parse FCPXML" },
  { id: "detect", label: "DETECT", sub: "Clap Onset" },
  { id: "smooth", label: "SMOOTH", sub: "Segment Merge" },
  { id: "audio", label: "AUDIO", sub: "Transient Align" },
  { id: "emit", label: "EMIT", sub: "In-Place Markers" },
];

function parseMarkersFromFCPXML(fcpxmlText) {
  const markers = [];
  const markerRe = /<marker\s[^>]*\/?>/g;
  let m;
  let i = 0;
  while ((m = markerRe.exec(fcpxmlText)) !== null) {
    const tag = m[0];
    const startMatch = tag.match(/start="([^"]+)"/);
    const valueMatch = tag.match(/value="([^"]+)"/);
    if (!startMatch) continue;
    i++;
    const startStr = startMatch[1];
    const value = valueMatch ? valueMatch[1] : `Slate ${i}`;
    let seconds = 0;
    const match = startStr.match(/(\d+)\/(\d+)s?/);
    if (match) seconds = parseInt(match[1], 10) / parseInt(match[2], 10);
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    const frames = Math.round((seconds % 1) * 24);
    markers.push({
      frame: Math.round(seconds * 24),
      seconds,
      timecode: `00:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}:${String(frames).padStart(2, "0")}`,
      confidence: 1,
      segment: value.replace(/^Slate\s+/, "") || i,
    });
  }
  return markers;
}

function ConfBar({ value }) {
  const pct = Math.round(value * 100);
  const color = pct > 90 ? "#f59e0b" : pct > 80 ? "#d97706" : "#92400e";
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
      <div style={{
        flex: 1, height: 6, background: "#1a1a1a", borderRadius: 3, overflow: "hidden"
      }}>
        <div style={{
          width: `${pct}%`, height: "100%", background: color,
          boxShadow: `0 0 6px ${color}`,
          transition: "width 1.2s cubic-bezier(0.4,0,0.2,1)"
        }} />
      </div>
      <span style={{ fontFamily: "monospace", fontSize: 11, color, minWidth: 36 }}>{pct}%</span>
    </div>
  );
}

function ScanlineOverlay() {
  return (
    <div style={{
      position: "fixed", inset: 0, pointerEvents: "none", zIndex: 1000,
      backgroundImage: "repeating-linear-gradient(0deg, transparent, transparent 2px, rgba(0,0,0,0.08) 2px, rgba(0,0,0,0.08) 4px)",
    }} />
  );
}

function PipelineNode({ stage, state, index }) {
  const stateStyles = {
    idle: { border: "1px solid #2a2a2a", color: "#444", bg: "#111" },
    running: { border: "1px solid #f59e0b", color: "#f59e0b", bg: "#1a1200" },
    done: { border: "1px solid #22c55e", color: "#22c55e", bg: "#001a0a" },
    error: { border: "1px solid #ef4444", color: "#ef4444", bg: "#1a0000" },
  };
  const s = stateStyles[state] || stateStyles.idle;

  return (
    <div style={{
      display: "flex", flexDirection: "column", alignItems: "center", flex: 1
    }}>
      {index > 0 && (
        <div style={{
          position: "absolute", left: `calc(${(index - 0.5) * 20}% )`,
          top: 28, width: "20%", height: 1,
          background: state === "done" ? "#22c55e44" : "#222",
          transition: "background 0.4s"
        }} />
      )}
      <div style={{
        width: 56, height: 56, borderRadius: 4,
        display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center",
        background: s.bg, border: s.border, transition: "all 0.4s",
        boxShadow: state === "running" ? `0 0 18px ${s.color}55` : state === "done" ? `0 0 8px ${s.color}33` : "none",
        position: "relative",
      }}>
        {state === "running" && (
          <div style={{
            position: "absolute", inset: -1, borderRadius: 4,
            border: "1px solid transparent",
            borderTopColor: "#f59e0b",
            animation: "spin 1s linear infinite",
          }} />
        )}
        <div style={{ fontSize: 9, fontFamily: "monospace", fontWeight: 700, color: s.color, letterSpacing: 1 }}>
          {stage.label}
        </div>
        <div style={{ fontSize: 7, fontFamily: "monospace", color: s.color + "88", marginTop: 2, textAlign: "center", padding: "0 4px" }}>
          {stage.sub}
        </div>
      </div>
    </div>
  );
}

function WaveformDisplay({ active }) {
  const bars = Array.from({ length: 40 }, (_, i) => ({
    h: active ? (Math.sin(i * 0.7) * 0.5 + 0.5) * 0.7 + 0.1 : 0.05,
    peak: i === 8 || i === 22 || i === 35,
  }));

  return (
    <div style={{
      display: "flex", alignItems: "center", gap: 2, height: 48, padding: "0 8px"
    }}>
      {bars.map((b, i) => (
        <div key={i} style={{
          flex: 1, height: `${(b.peak && active ? 1 : b.h) * 100}%`,
          background: b.peak && active ? "#f59e0b" : "#333",
          boxShadow: b.peak && active ? "0 0 8px #f59e0b" : "none",
          borderRadius: 1, transition: "height 0.6s ease, background 0.3s",
          transitionDelay: `${i * 0.02}s`
        }} />
      ))}
    </div>
  );
}

function FrameGrid({ detections, visible }) {
  if (!visible) return null;
  return (
    <div style={{ display: "flex", gap: 8, flexWrap: "wrap", padding: "8px 0" }}>
      {detections.map((d, i) => (
        <div key={i} style={{
          width: 80, height: 52, background: "#0d0d0d", border: "1px solid #2a2a2a",
          borderRadius: 2, display: "flex", flexDirection: "column",
          alignItems: "center", justifyContent: "center", position: "relative",
          animation: `fadeIn 0.4s ease both`,
          animationDelay: `${i * 0.1}s`
        }}>
          {/* Fake slate icon */}
          <div style={{ width: 40, height: 28, background: "#1a1a1a", border: "1px solid #f59e0b44", borderRadius: 1, position: "relative", overflow: "hidden" }}>
            <div style={{ height: 8, background: "#111", borderBottom: "1px solid #333", display: "flex", gap: 2, padding: "2px 3px" }}>
              {[0,1,2,3,4].map(j => (
                <div key={j} style={{ flex: 1, background: j % 2 === 0 ? "#f59e0b" : "#111", borderRadius: 1 }} />
              ))}
            </div>
            <div style={{ padding: "2px 3px" }}>
              <div style={{ height: 2, background: "#333", borderRadius: 1, marginBottom: 2 }} />
              <div style={{ height: 2, background: "#2a2a2a", borderRadius: 1 }} />
            </div>
          </div>
          <div style={{ fontSize: 8, fontFamily: "monospace", color: "#f59e0b", marginTop: 4 }}>
            {d.timecode}
          </div>
          <div style={{
            position: "absolute", top: 3, right: 3, width: 5, height: 5,
            borderRadius: "50%", background: "#22c55e", boxShadow: "0 0 4px #22c55e"
          }} />
        </div>
      ))}
    </div>
  );
}

export default function SlateDetector() {
  const [file, setFile] = useState(null);
  const [dragging, setDragging] = useState(false);
  const [stageStates, setStageStates] = useState(STAGES.map(() => "idle"));
  const [running, setRunning] = useState(false);
  const [done, setDone] = useState(false);
  const [detections, setDetections] = useState([]);
  const [log, setLog] = useState([]);
  const [activeTab, setTab] = useState("markers");
  const [headSeconds, setHeadSeconds] = useState(15);
  const [tailSeconds, setTailSeconds] = useState(0);
  const [thresholdStd, setThresholdStd] = useState(3.0);
  const [method, setMethod] = useState("both");
  const [readMetadata, setReadMetadata] = useState(true);
  const [outputFcpxml, setOutputFcpxml] = useState("");
  const [outputFilename, setOutputFilename] = useState("");
  const [selectedRows, setSelectedRows] = useState(new Set());
  const logRef = useRef(null);
  const fileRef = useRef(null);

  const addLog = useCallback((msg, type = "info") => {
    const ts = new Date().toISOString().slice(11, 23);
    setLog(prev => [...prev.slice(-80), { ts, msg, type }]);
  }, []);

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [log]);

  const runPipeline = useCallback(async () => {
    if (running || !file) return;
    setRunning(true);
    setDone(false);
    setDetections([]);
    setLog([]);
    setOutputFcpxml("");
    setOutputFilename("");
    setSelectedRows(new Set());
    setStageStates(STAGES.map(() => "running"));

    addLog(`[PARSE] Uploading ${file.name}...`, "info");
    const form = new FormData();
    form.append("fcpxml", file);
    form.append("method", method);
    form.append("head_seconds", String(headSeconds));
    form.append("tail_seconds", String(tailSeconds));
    form.append("threshold_std", String(thresholdStd));
    form.append("read_metadata", String(readMetadata));

    try {
      const res = await fetch(`${API_BASE}/process`, { method: "POST", body: form });
      const data = await res.json();
      if (!res.ok) {
        (data.logs || []).forEach((l) => addLog(l, "info"));
        addLog(`[ERROR] ${data.error || "Request failed"}`, "error");
        setStageStates(prev => { const n = [...prev]; n[4] = "error"; return n; });
        return;
      }
      (data.logs || []).forEach((l) => addLog(l, l.includes("✓") || l.includes("Done") ? "success" : "info"));
      setOutputFcpxml(data.fcpxml || "");
      setOutputFilename(data.filename || "output_slatemarkers.fcpxml");
      setDetections(parseMarkersFromFCPXML(data.fcpxml || ""));
      setStageStates(STAGES.map(() => "done"));
      addLog(`[DONE] ${data.markers_count ?? 0} markers added — import ${data.filename} into FCP`, "success");
      const blob = new Blob([data.fcpxml], { type: "application/xml" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = data.filename || "output_slatemarkers.fcpxml";
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (err) {
      addLog(`[ERROR] ${err.message} — Start server: cd slate-finder && python run_server.py`, "error");
      setStageStates(prev => { const n = [...prev]; n[0] = "error"; return n; });
    } finally {
      setRunning(false);
    }
  }, [running, file, method, headSeconds, tailSeconds, thresholdStd, readMetadata, addLog]);

  const handleDrop = useCallback((e) => {
    e.preventDefault();
    setDragging(false);
    const f = e.dataTransfer.files[0];
    if (f) { setFile(f); setDone(false); setStageStates(STAGES.map(() => "idle")); setLog([]); }
  }, []);

  const fcpxml = outputFcpxml || `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE fcpxml>
<fcpxml version="1.10">
  <resources/>
  <library/>
</fcpxml>`;

  const csv = `frame,seconds,timecode,confidence,segment\n` +
    detections.map(d => `${d.frame},${d.seconds},${d.timecode},${d.confidence},${d.segment}`).join("\n");

  const toggleRow = (i) => {
    setSelectedRows(prev => {
      const n = new Set(prev);
      n.has(i) ? n.delete(i) : n.add(i);
      return n;
    });
  };

  const logColor = (type) => type === "success" ? "#22c55e" : type === "error" ? "#ef4444" : "#6b7280";

  return (
    <div style={{
      minHeight: "100vh",
      background: "#0a0a0a",
      color: "#d1d5db",
      fontFamily: "'Courier New', Courier, monospace",
      position: "relative",
      overflow: "hidden",
    }}>
      <ScanlineOverlay />

      {/* Noise texture overlay */}
      <div style={{
        position: "fixed", inset: 0, pointerEvents: "none", zIndex: 999, opacity: 0.03,
        backgroundImage: `url("data:image/svg+xml,%3Csvg viewBox='0 0 256 256' xmlns='http://www.w3.org/2000/svg'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='4' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)'/%3E%3C/svg%3E")`,
      }} />

      <style>{`
        @keyframes spin { to { transform: rotate(360deg); } }
        @keyframes pulse { 0%,100% { opacity:1; } 50% { opacity:0.4; } }
        @keyframes fadeIn { from { opacity:0; transform: translateY(6px); } to { opacity:1; transform: translateY(0); } }
        @keyframes blink { 0%,100% { opacity:1; } 50% { opacity:0; } }
        ::-webkit-scrollbar { width: 4px; height: 4px; }
        ::-webkit-scrollbar-track { background: #111; }
        ::-webkit-scrollbar-thumb { background: #333; border-radius: 2px; }
        .tab-btn { cursor: pointer; padding: 6px 14px; font-family: 'Courier New', monospace; font-size: 11px; letter-spacing: 1px; border: none; background: transparent; transition: all 0.2s; }
        .row-hover:hover { background: #1a1a1a !important; cursor: pointer; }
        input[type=range] { -webkit-appearance: none; height: 3px; background: #2a2a2a; border-radius: 2px; outline: none; cursor: pointer; }
        input[type=range]::-webkit-slider-thumb { -webkit-appearance: none; width: 12px; height: 12px; background: #f59e0b; border-radius: 2px; }
        input[type=checkbox] { accent-color: #f59e0b; }
      `}</style>

      <div style={{ maxWidth: 960, margin: "0 auto", padding: "24px 16px" }}>

        {/* Header */}
        <div style={{ marginBottom: 28, borderBottom: "1px solid #1a1a1a", paddingBottom: 16 }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
            <div>
              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                <div style={{
                  width: 8, height: 8, borderRadius: "50%",
                  background: running ? "#f59e0b" : done ? "#22c55e" : "#333",
                  boxShadow: running ? "0 0 12px #f59e0b" : done ? "0 0 8px #22c55e" : "none",
                  animation: running ? "pulse 1s infinite" : "none",
                }} />
                <h1 style={{ margin: 0, fontSize: 18, fontWeight: 700, letterSpacing: 3, color: "#e5e7eb" }}>
                  SLATE<span style={{ color: "#f59e0b" }}>FINDER</span>
                </h1>
                <span style={{ fontSize: 9, color: "#444", letterSpacing: 2, marginTop: 2 }}>v0.1.0</span>
              </div>
              <div style={{ fontSize: 10, color: "#4b5563", letterSpacing: 1, marginTop: 2 }}>
                CLAPPER / SLATE AUTO-DETECTION → FCPXML MARKER PIPELINE
              </div>
            </div>
            <div style={{ fontSize: 9, color: "#374151", textAlign: "right", lineHeight: 1.6 }}>
              <div>YOLO v8 · OPENCV · FCPXML 1.10</div>
              <div style={{ color: "#1d4ed8" }}>◆ FINAL CUT PRO</div>
            </div>
          </div>
        </div>

        {/* Pipeline stages */}
        <div style={{ position: "relative", display: "flex", gap: 0, marginBottom: 28 }}>
          {/* connector lines */}
          <div style={{ position: "absolute", top: 28, left: "10%", right: "10%", height: 1, background: "#1a1a1a", zIndex: 0 }} />
          {STAGES.map((stage, i) => (
            <PipelineNode key={stage.id} stage={stage} state={stageStates[i]} index={i} />
          ))}
        </div>

        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 12 }}>

          {/* Left col: upload + config */}
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>

            {/* Drop zone */}
            <div
              onDragOver={e => { e.preventDefault(); setDragging(true); }}
              onDragLeave={() => setDragging(false)}
              onDrop={handleDrop}
              onClick={() => fileRef.current?.click()}
              style={{
                border: `1px dashed ${dragging ? "#f59e0b" : file ? "#22c55e44" : "#2a2a2a"}`,
                borderRadius: 4, padding: "20px 16px", cursor: "pointer",
                background: dragging ? "#1a120088" : "#0d0d0d",
                display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center",
                transition: "all 0.2s", minHeight: 100,
                boxShadow: dragging ? "0 0 20px #f59e0b22 inset" : "none",
              }}
            >
              <input ref={fileRef} type="file" accept=".fcpxml,.xml,application/xml" hidden
                onChange={e => { if (e.target.files[0]) { setFile(e.target.files[0]); setDone(false); setStageStates(STAGES.map(() => "idle")); setLog([]); }}} />
              <div style={{ fontSize: 22, marginBottom: 8 }}>▶</div>
              {file ? (
                <>
                  <div style={{ fontSize: 11, color: "#22c55e", letterSpacing: 1 }}>{file.name}</div>
                  <div style={{ fontSize: 9, color: "#4b5563", marginTop: 4 }}>
                    {(file.size / 1024).toFixed(1)} KB · FCPXML
                  </div>
                </>
              ) : (
                <>
                  <div style={{ fontSize: 11, color: "#4b5563", letterSpacing: 1 }}>DROP FCPXML</div>
                  <div style={{ fontSize: 9, color: "#374151", marginTop: 4 }}>Export from FCP → File → Export XML</div>
                </>
              )}
            </div>

            {/* Config */}
            <div style={{ border: "1px solid #1a1a1a", borderRadius: 4, padding: 14, background: "#0d0d0d" }}>
              <div style={{ fontSize: 9, letterSpacing: 2, color: "#6b7280", marginBottom: 12 }}>PIPELINE CONFIG</div>

              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 4 }}>
                <div style={{ fontSize: 10, color: "#9ca3af", letterSpacing: 1 }}>DETECTION METHOD</div>
                <select value={method} onChange={e => setMethod(e.target.value)}
                  style={{ fontSize: 10, background: "#1a1a1a", color: "#f59e0b", border: "1px solid #333", borderRadius: 4, padding: "2px 6px" }}>
                  <option value="both">Both</option>
                  <option value="audio">Audio</option>
                  <option value="visual">Visual</option>
                </select>
              </div>
              <div style={{ fontSize: 9, color: "#6b7280", marginBottom: 12 }}>
                {method === "both"
                  ? "Audio + visual together for best accuracy. Catches slates in close-ups and wide shots."
                  : method === "audio"
                    ? "Listens for the sharp clap sound of the clapperboard closing."
                    : "Analyzes video frames to detect the visual change of the sticks closing."}
              </div>

              <div style={{ marginBottom: 4 }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 10, color: "#9ca3af", marginBottom: 6 }}>
                  <span>HEAD SLATE WINDOW</span>
                  <span style={{ color: "#f59e0b" }}>{headSeconds}s</span>
                </div>
                <input type="range" min={5} max={30} step={1} value={headSeconds} onChange={e => setHeadSeconds(+e.target.value)}
                  style={{ width: "100%" }} />
              </div>
              <div style={{ fontSize: 9, color: "#6b7280", marginBottom: 12 }}>Seconds from clip start to search. Most slates are in the first 5-10s.</div>

              <div style={{ marginBottom: 4 }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 10, color: "#9ca3af", marginBottom: 6 }}>
                  <span>TAIL SLATE WINDOW</span>
                  <span style={{ color: "#f59e0b" }}>{tailSeconds}s</span>
                </div>
                <input type="range" min={0} max={20} step={1} value={tailSeconds} onChange={e => setTailSeconds(+e.target.value)}
                  style={{ width: "100%" }} />
              </div>
              <div style={{ fontSize: 9, color: "#6b7280", marginBottom: 12 }}>Seconds from clip end to search for a tail slate. Set to 0 to disable.</div>

              <div style={{ marginBottom: 4 }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: 10, color: "#9ca3af", marginBottom: 6 }}>
                  <span>DETECTION THRESHOLD</span>
                  <span style={{ color: "#f59e0b" }}>{thresholdStd}</span>
                </div>
                <input type="range" min={1.5} max={6} step={0.5} value={thresholdStd} onChange={e => setThresholdStd(+e.target.value)}
                  style={{ width: "100%" }} />
              </div>
              <div style={{ fontSize: 9, color: "#6b7280", marginBottom: 12 }}>Higher = fewer false positives but may miss soft claps. Lower = more sensitive.</div>

              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 4 }}>
                <div style={{ fontSize: 10, color: "#9ca3af", letterSpacing: 1 }}>READ SCENE/TAKE (OCR)</div>
                <input type="checkbox" checked={readMetadata} onChange={e => setReadMetadata(e.target.checked)} />
              </div>
              <div style={{ fontSize: 9, color: "#6b7280", marginBottom: 12 }}>
                OCR reads scene & take numbers from the clapperboard. Requires easyocr (pip3 install easyocr).
              </div>
            </div>

            {/* Audio waveform */}
            <div style={{ border: "1px solid #1a1a1a", borderRadius: 4, background: "#0d0d0d", padding: "8px 0" }}>
              <div style={{ fontSize: 9, letterSpacing: 2, color: "#6b7280", padding: "0 14px 6px" }}>AUDIO ONSET</div>
              <WaveformDisplay active={method !== "visual" && (running || done)} />
            </div>

            {/* Run button */}
            <button
              onClick={runPipeline}
              disabled={running}
              style={{
                padding: "12px 0", border: `1px solid ${running ? "#2a2a2a" : "#f59e0b"}`,
                background: running ? "#111" : "#1a1200",
                color: running ? "#444" : "#f59e0b",
                fontFamily: "inherit", fontSize: 11, letterSpacing: 3, cursor: running ? "not-allowed" : "pointer",
                borderRadius: 4, transition: "all 0.2s",
                boxShadow: running ? "none" : "0 0 14px #f59e0b22",
              }}
            >
              {running ? "▶ PROCESSING..." : done ? "▶ RE-RUN PIPELINE" : "▶ RUN PIPELINE"}
            </button>
          </div>

          {/* Right col: log */}
          <div style={{
            border: "1px solid #1a1a1a", borderRadius: 4, background: "#0a0a0a",
            display: "flex", flexDirection: "column", minHeight: 360,
          }}>
            <div style={{ padding: "10px 14px", borderBottom: "1px solid #1a1a1a", fontSize: 9, letterSpacing: 2, color: "#6b7280", display: "flex", justifyContent: "space-between" }}>
              <span>PIPELINE LOG</span>
              {running && <span style={{ color: "#f59e0b", animation: "blink 1s infinite" }}>● LIVE</span>}
            </div>
            <div ref={logRef} style={{ flex: 1, overflowY: "auto", padding: 12 }}>
              {log.length === 0 && (
                <div style={{ color: "#2a2a2a", fontSize: 10, marginTop: 8 }}>
                  {"// awaiting input..."}
                </div>
              )}
              {log.map((l, i) => (
                <div key={i} style={{ display: "flex", gap: 8, marginBottom: 3, animation: "fadeIn 0.2s ease" }}>
                  <span style={{ color: "#374151", fontSize: 9, flexShrink: 0, marginTop: 1 }}>{l.ts}</span>
                  <span style={{ color: logColor(l.type), fontSize: 10, lineHeight: 1.5 }}>{l.msg}</span>
                </div>
              ))}
              {running && (
                <div style={{ color: "#f59e0b", fontSize: 10, animation: "blink 1s infinite" }}>█</div>
              )}
            </div>
          </div>
        </div>

        {/* Results */}
        {done && detections.length > 0 && (
          <div style={{ border: "1px solid #1a1a1a", borderRadius: 4, background: "#0d0d0d", animation: "fadeIn 0.4s ease" }}>

            {/* Tabs */}
            <div style={{ display: "flex", borderBottom: "1px solid #1a1a1a" }}>
              {[
                { id: "markers", label: "MARKERS" },
                { id: "frames", label: "FRAME PREVIEW" },
                { id: "fcpxml", label: "FCPXML" },
                { id: "csv", label: "CSV" },
              ].map(t => (
                <button key={t.id} className="tab-btn"
                  onClick={() => setTab(t.id)}
                  style={{
                    color: activeTab === t.id ? "#f59e0b" : "#4b5563",
                    borderBottom: activeTab === t.id ? "1px solid #f59e0b" : "1px solid transparent",
                    marginBottom: -1,
                  }}>
                  {t.label}
                </button>
              ))}
              <div style={{ flex: 1 }} />
              <div style={{ fontSize: 9, color: "#22c55e", display: "flex", alignItems: "center", padding: "0 14px", letterSpacing: 1 }}>
                ✓ {detections.length} MARKERS READY
              </div>
            </div>

            <div style={{ padding: 14 }}>
              {activeTab === "markers" && (
                <table style={{ width: "100%", borderCollapse: "collapse" }}>
                  <thead>
                    <tr style={{ borderBottom: "1px solid #1a1a1a" }}>
                      {["", "#", "TIMECODE", "FRAME", "SECONDS", "CONFIDENCE"].map(h => (
                        <th key={h} style={{ textAlign: "left", fontSize: 9, color: "#4b5563", letterSpacing: 1, padding: "4px 8px", fontWeight: 400 }}>{h}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {detections.map((d, i) => (
                      <tr key={i} className="row-hover"
                        onClick={() => toggleRow(i)}
                        style={{
                          borderBottom: "1px solid #111",
                          background: selectedRows.has(i) ? "#1a1200" : "transparent",
                          transition: "background 0.15s",
                        }}>
                        <td style={{ padding: "6px 8px" }}>
                          <div style={{
                            width: 10, height: 10, border: `1px solid ${selectedRows.has(i) ? "#f59e0b" : "#333"}`,
                            background: selectedRows.has(i) ? "#f59e0b" : "transparent", borderRadius: 1
                          }} />
                        </td>
                        <td style={{ padding: "6px 8px", fontSize: 10, color: "#6b7280" }}>{d.segment}</td>
                        <td style={{ padding: "6px 8px", fontSize: 11, color: "#f59e0b", letterSpacing: 1 }}>{d.timecode}</td>
                        <td style={{ padding: "6px 8px", fontSize: 10, color: "#9ca3af" }}>{d.frame}</td>
                        <td style={{ padding: "6px 8px", fontSize: 10, color: "#9ca3af" }}>{d.seconds.toFixed(3)}s</td>
                        <td style={{ padding: "6px 8px", minWidth: 120 }}><ConfBar value={d.confidence} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}

              {activeTab === "frames" && (
                <FrameGrid detections={detections} visible={true} />
              )}

              {(activeTab === "fcpxml" || activeTab === "csv") && (
                <pre style={{
                  margin: 0, fontSize: 10, color: "#6b7280", lineHeight: 1.7,
                  overflowX: "auto", maxHeight: 260, background: "#0a0a0a",
                  padding: 12, borderRadius: 3, border: "1px solid #1a1a1a",
                }}>
                  {activeTab === "fcpxml" ? fcpxml : csv}
                </pre>
              )}

              {/* Export row */}
              <div style={{ display: "flex", gap: 8, marginTop: 12, paddingTop: 12, borderTop: "1px solid #1a1a1a" }}>
                {[
                  { label: "↓ FCPXML", data: fcpxml, filename: outputFilename || "output_slatemarkers.fcpxml", mime: "text/xml" },
                  { label: "↓ CSV", data: csv, filename: "markers.csv", mime: "text/csv" },
                ].map(({ label, data, filename, mime }) => (
                  <a key={label}
                    href={URL.createObjectURL(new Blob([data], { type: mime }))}
                    download={filename}
                    style={{
                      padding: "7px 16px", border: "1px solid #2a2a2a",
                      background: "#111", color: "#9ca3af",
                      fontSize: 10, letterSpacing: 1, textDecoration: "none",
                      borderRadius: 3, transition: "all 0.2s",
                    }}
                    onMouseEnter={e => { e.target.style.borderColor = "#f59e0b"; e.target.style.color = "#f59e0b"; }}
                    onMouseLeave={e => { e.target.style.borderColor = "#2a2a2a"; e.target.style.color = "#9ca3af"; }}
                  >
                    {label}
                  </a>
                ))}
                <div style={{ flex: 1 }} />
                <div style={{ fontSize: 9, color: "#374151", display: "flex", alignItems: "center" }}>
                  FCPXML 1.10 · 24000/1001
                </div>
              </div>
            </div>
          </div>
        )}

        {/* Footer */}
        <div style={{ marginTop: 24, paddingTop: 12, borderTop: "1px solid #111", display: "flex", justifyContent: "space-between", fontSize: 8, color: "#2a2a2a", letterSpacing: 1 }}>
          <span>SLATEFINDER — PYTHON/OPENCV PIPELINE FRONTEND</span>
          <span>DETECT · SMOOTH · ALIGN · EMIT</span>
        </div>
      </div>
    </div>
  );
}

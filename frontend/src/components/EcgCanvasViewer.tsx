import React, { useCallback, useEffect, useRef, useState } from "react";
import type { EcgLeadData, EcgSignalResponse } from "../api/ecg";
import type { EcgWaveformResponse } from "../api/pdfManifest";

export type LayoutMode = "3x4_rhythm" | "12_stacked" | "single_lead";
export type TraceMode = "raw" | "preprocessed" | "overlay";
export type ThemeMode = "paper" | "dark";

interface CaliperPoint {
  x: number;
  y: number;
  xVal: number;
  yVal: number;
}

interface EcgCanvasViewerProps {
  data?: EcgSignalResponse;
  extractedWaveform?: EcgWaveformResponse;
  selectedLead?: string;
  onSelectLead?: (leadName: string) => void;
  compact?: boolean;
}

export default function EcgCanvasViewer({
  data,
  extractedWaveform,
  selectedLead = "II",
  onSelectLead,
  compact = false,
}: EcgCanvasViewerProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const isExtracted = Boolean(extractedWaveform);
  const isCalibrated = extractedWaveform ? extractedWaveform.is_calibrated : true;

  // Viewer state
  const [layoutMode, setLayoutMode] = useState<LayoutMode>(isExtracted ? "single_lead" : "3x4_rhythm");
  const [traceMode, setTraceMode] = useState<TraceMode>("raw");
  const [themeMode, setThemeMode] = useState<ThemeMode>("paper");
  const [paperSpeed, setPaperSpeed] = useState<number>(
    extractedWaveform?.paper_speed_mm_s ?? data?.paper_speed_mm_s ?? 25
  );
  const [gain, setGain] = useState<number>(
    extractedWaveform?.voltage_gain_mm_mv ?? data?.gain_mm_per_mv ?? 10
  );
  const [zoom, setZoom] = useState<number>(1.0);
  const [panX, setPanX] = useState<number>(0);
  const [panY, setPanY] = useState<number>(0);
  const [isDragging, setIsDragging] = useState<boolean>(false);
  const [dragMoved, setDragMoved] = useState<boolean>(false);
  const [dragStart, setDragStart] = useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const [measureActive, setMeasureActive] = useState<boolean>(false);
  const [caliperPoints, setCaliperPoints] = useState<CaliperPoint[]>([]);
  const [hoverCursor, setHoverCursor] = useState<{
    x: number;
    y: number;
    xVal?: number;
    yVal?: number;
  } | null>(null);

  useEffect(() => {
    if (extractedWaveform) {
      setLayoutMode("single_lead");
      setTraceMode("raw");
      if (extractedWaveform.paper_speed_mm_s) {
        setPaperSpeed(extractedWaveform.paper_speed_mm_s);
      }
      if (extractedWaveform.voltage_gain_mm_mv) {
        setGain(extractedWaveform.voltage_gain_mm_mv);
      }
      setCaliperPoints([]);
    }
  }, [extractedWaveform]);

  // Reset pan and zoom
  const handleResetView = () => {
    setZoom(1.0);
    setPanX(0);
    setPanY(0);
  };

  // Toggle fullscreen
  const handleToggleFullscreen = () => {
    if (!containerRef.current) return;
    if (!document.fullscreenElement) {
      containerRef.current.requestFullscreen().catch(() => {});
    } else {
      document.exitFullscreen().catch(() => {});
    }
  };

  // Find lead by name helper
  const getLead = useCallback(
    (name: string): EcgLeadData | undefined => {
      return data?.leads.find((l) => l.lead_name === name);
    },
    [data]
  );

  // Render loop
  const drawViewer = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const width = canvas.width;
    const height = canvas.height;
    ctx.clearRect(0, 0, width, height);

    // Color definitions
    const isDark = themeMode === "dark";
    const bgColor = isDark ? "#090d16" : "#fdf8f7";
    const minorGridColor = isDark ? "rgba(30, 58, 82, 0.45)" : "rgba(240, 190, 185, 0.75)";
    const majorGridColor = isDark ? "rgba(56, 96, 134, 0.75)" : "rgba(224, 134, 126, 0.95)";
    const rawTraceColor = isDark ? "#22d3ee" : "#111827"; // Cyan in dark mode, near-black on paper
    const normTraceColor = isDark ? "#f59e0b" : "#4f46e5"; // Amber in dark mode, Indigo on paper
    const textColor = isDark ? "#94a3b8" : "#374151";
    const headerTextColor = isDark ? "#38bdf8" : "#991b1b";

    // 1. Draw Background
    ctx.fillStyle = bgColor;
    ctx.fillRect(0, 0, width, height);

    // 2. Base Grid Geometry: 1mm = pxPerMm
    const basePxPerMm = 3.78; // ~96 DPI screen (1mm ~ 3.78px)
    const pxPerMm = basePxPerMm * zoom;
    const smallSquarePx = pxPerMm; // 1mm
    const bigSquarePx = pxPerMm * 5; // 5mm

    // Draw Minor Grid (1mm)
    ctx.lineWidth = 0.5;
    ctx.strokeStyle = minorGridColor;
    ctx.beginPath();
    const startX = (panX % smallSquarePx) - smallSquarePx;
    for (let x = startX; x < width + smallSquarePx; x += smallSquarePx) {
      ctx.moveTo(Math.floor(x) + 0.5, 0);
      ctx.lineTo(Math.floor(x) + 0.5, height);
    }
    const startY = (panY % smallSquarePx) - smallSquarePx;
    for (let y = startY; y < height + smallSquarePx; y += smallSquarePx) {
      ctx.moveTo(0, Math.floor(y) + 0.5);
      ctx.lineTo(width, Math.floor(y) + 0.5);
    }
    ctx.stroke();

    // Draw Major Grid (5mm)
    ctx.lineWidth = 1.0;
    ctx.strokeStyle = majorGridColor;
    ctx.beginPath();
    const startMajorX = (panX % bigSquarePx) - bigSquarePx;
    for (let x = startMajorX; x < width + bigSquarePx; x += bigSquarePx) {
      ctx.moveTo(Math.floor(x) + 0.5, 0);
      ctx.lineTo(Math.floor(x) + 0.5, height);
    }
    const startMajorY = (panY % bigSquarePx) - bigSquarePx;
    for (let y = startMajorY; y < height + bigSquarePx; y += bigSquarePx) {
      ctx.moveTo(0, Math.floor(y) + 0.5);
      ctx.lineTo(width, Math.floor(y) + 0.5);
    }
    ctx.stroke();

    // 3. Watermark
    ctx.save();
    ctx.font = "bold 13px Inter, system-ui, sans-serif";
    ctx.fillStyle = isDark ? "rgba(148, 163, 184, 0.25)" : "rgba(153, 27, 27, 0.20)";
    ctx.textAlign = "center";
    ctx.fillText(
      extractedWaveform
        ? `EXTRACTED ECG TRACE · PAGE ${extractedWaveform.page_number} — CLINICIAN VERIFICATION REQUIRED`
        : "SYNTHETIC RESEARCH DATA — NOT CLINICAL EVIDENCE",
      width / 2,
      height - 12
    );
    ctx.restore();

    // 4. Calibration scale factors
    // Paper speed: mm / second
    // Gain: mm / millivolt
    const pxPerSecond = paperSpeed * pxPerMm;
    const pxPerMv = gain * pxPerMm;

    // Helper: Draw standard 1 mV calibration pulse
    const drawCalibrationPulse = (bx: number, by: number) => {
      ctx.save();
      ctx.lineWidth = 1.4;
      ctx.strokeStyle = rawTraceColor;
      ctx.beginPath();
      // 0.2s duration = 5mm, 1mV height = gain * pxPerMm
      const pulseWidth = 0.2 * pxPerSecond;
      const pulseHeight = 1.0 * pxPerMv;
      ctx.moveTo(bx, by);
      ctx.lineTo(bx + pulseWidth * 0.2, by);
      ctx.lineTo(bx + pulseWidth * 0.2, by - pulseHeight);
      ctx.lineTo(bx + pulseWidth * 0.8, by - pulseHeight);
      ctx.lineTo(bx + pulseWidth * 0.8, by);
      ctx.lineTo(bx + pulseWidth, by);
      ctx.stroke();
      ctx.restore();
    };

    // Helper: Draw single lead waveform into a bounding box
    const renderWaveform = (
      lead: EcgLeadData,
      boxX: number,
      boxY: number,
      boxW: number,
      boxH: number,
      startTimeS: number,
      durationS: number,
      labelName: string
    ) => {
      ctx.save();
      // Clip to box
      ctx.beginPath();
      ctx.rect(boxX, boxY, boxW, boxH);
      ctx.clip();

      const centerY = boxY + boxH / 2 + panY;
      const samplingRate = lead.sampling_rate_hz || 500;
      const startIdx = Math.max(0, Math.floor(startTimeS * samplingRate));
      const endIdx = Math.min(
        lead.samples_mv.length,
        Math.floor((startTimeS + durationS) * samplingRate)
      );

      // Draw Lead Label
      ctx.font = "bold 14px monospace";
      ctx.fillStyle = headerTextColor;
      ctx.fillText(labelName, boxX + 16, boxY + 22);

      // Draw Cal pulse at origin
      drawCalibrationPulse(boxX + 14, centerY);

      const offsetX = boxX + 14 + 0.2 * pxPerSecond + 8 + panX;

      // Render Raw trace
      if (traceMode === "raw" || traceMode === "overlay") {
        ctx.beginPath();
        ctx.lineWidth = 1.5;
        ctx.strokeStyle = rawTraceColor;
        ctx.lineJoin = "round";

        let started = false;
        for (let i = startIdx; i < endIdx; i++) {
          const tOffsetS = (i - startIdx) / samplingRate;
          const x = offsetX + tOffsetS * pxPerSecond;
          const mv = lead.samples_mv[i];
          const y = centerY - mv * pxPerMv;

          if (!started) {
            ctx.moveTo(x, y);
            started = true;
          } else {
            ctx.lineTo(x, y);
          }
        }
        ctx.stroke();
      }

      // Render Preprocessed trace
      if ((traceMode === "preprocessed" || traceMode === "overlay") && lead.samples_preprocessed) {
        ctx.beginPath();
        ctx.lineWidth = traceMode === "overlay" ? 1.2 : 1.5;
        ctx.strokeStyle = normTraceColor;
        if (traceMode === "overlay") {
          ctx.setLineDash([4, 2]);
        }
        ctx.lineJoin = "round";

        let started = false;
        for (let i = startIdx; i < endIdx; i++) {
          const tOffsetS = (i - startIdx) / samplingRate;
          const x = offsetX + tOffsetS * pxPerSecond;
          // Preprocessed normalized Z-score: scaled for visual comparability
          const zScore = lead.samples_preprocessed[i];
          // Scale Z-score: 1 SD ~ 0.3 mV equivalent visually
          const y = centerY - zScore * 0.35 * pxPerMv;

          if (!started) {
            ctx.moveTo(x, y);
            started = true;
          } else {
            ctx.lineTo(x, y);
          }
        }
        ctx.stroke();
        ctx.setLineDash([]);
      }

      ctx.restore();
    };

    // 5. Layout Rendering Branches
    if (extractedWaveform) {
      const boxX = 12;
      const boxY = 12;
      const boxW = width - 24;
      const boxH = height - 24;

      ctx.save();
      ctx.beginPath();
      ctx.rect(boxX, boxY, boxW, boxH);
      ctx.clip();

      ctx.font = "bold 14px monospace";
      ctx.fillStyle = headerTextColor;
      ctx.fillText(
        `${extractedWaveform.lead_name} (Page ${extractedWaveform.page_number} · ${
          extractedWaveform.is_calibrated ? "Calibrated" : "Uncalibrated px"
        })`,
        boxX + 12,
        boxY + 22
      );

      const xVals = extractedWaveform.x_values;
      const yVals = extractedWaveform.y_values;
      const finiteYs = yVals.filter((y): y is number => y !== null && Number.isFinite(y));

      if (xVals.length > 0 && finiteYs.length > 0) {
        if (extractedWaveform.is_calibrated) {
          const centerY = boxY + boxH / 2 + panY;
          drawCalibrationPulse(boxX + 14, centerY);
          const x0 = xVals[0];
          const offsetX = boxX + 14 + 0.2 * pxPerSecond + 8 + panX;

          ctx.beginPath();
          ctx.lineWidth = 1.6;
          ctx.strokeStyle = rawTraceColor;
          ctx.lineJoin = "round";

          let started = false;
          for (let i = 0; i < xVals.length; i += 1) {
            const yVal = yVals[i];
            if (yVal === null || !Number.isFinite(yVal) || !Number.isFinite(xVals[i])) {
              started = false;
              continue;
            }
            const sx = offsetX + (xVals[i] - x0) * pxPerSecond;
            const sy = centerY - yVal * pxPerMv;
            if (!started) {
              ctx.moveTo(sx, sy);
              started = true;
            } else {
              ctx.lineTo(sx, sy);
            }
          }
          ctx.stroke();
        } else {
          // Raw uncalibrated pixel trace: preserve pixel coordinates without inventing s/mV
          let xMin = xVals[0];
          let xMax = xVals[xVals.length - 1];
          for (const x of xVals) {
            if (x < xMin) xMin = x;
            if (x > xMax) xMax = x;
          }
          if (xMax === xMin) xMax = xMin + 1;

          let yMin = finiteYs[0];
          let yMax = finiteYs[0];
          for (const y of finiteYs) {
            if (y < yMin) yMin = y;
            if (y > yMax) yMax = y;
          }
          if (yMax === yMin) {
            yMin -= 1;
            yMax += 1;
          }

          const padX = 16;
          const padY = 34;
          const plotW = Math.max(40, boxW - padX * 2) * zoom;
          const plotH = Math.max(40, boxH - padY * 2) * zoom;

          ctx.beginPath();
          ctx.lineWidth = 1.6;
          ctx.strokeStyle = rawTraceColor;
          ctx.lineJoin = "round";

          let started = false;
          for (let i = 0; i < xVals.length; i += 1) {
            const yVal = yVals[i];
            if (yVal === null || !Number.isFinite(yVal) || !Number.isFinite(xVals[i])) {
              started = false;
              continue;
            }
            const sx = boxX + padX + panX + ((xVals[i] - xMin) / (xMax - xMin)) * plotW;
            const sy = boxY + padY + panY + (1 - (yVal - yMin) / (yMax - yMin)) * plotH;
            if (!started) {
              ctx.moveTo(sx, sy);
              started = true;
            } else {
              ctx.lineTo(sx, sy);
            }
          }
          ctx.stroke();
        }
      }
      ctx.restore();
    } else if (data && layoutMode === "3x4_rhythm") {
      // 3x4 standard layout + continuous 10s Lead II rhythm strip at bottom
      const margin = 10;
      const availableW = width - margin * 2;
      const rhythmHeight = Math.max(90, Math.floor((height - margin * 2) * 0.25));
      const grid3x4Height = height - margin * 2 - rhythmHeight;

      const colW = availableW / 4;
      const rowH = grid3x4Height / 3;

      // Columns 1-4 standard assignments
      const columns = [
        { leads: ["I", "II", "III"], timeOffset: 0.0 },
        { leads: ["aVR", "aVL", "aVF"], timeOffset: 2.5 },
        { leads: ["V1", "V2", "V3"], timeOffset: 5.0 },
        { leads: ["V4", "V5", "V6"], timeOffset: 7.5 },
      ];

      columns.forEach((col, cIdx) => {
        col.leads.forEach((lName, rIdx) => {
          const lData = getLead(lName);
          if (lData) {
            renderWaveform(
              lData,
              margin + cIdx * colW,
              margin + rIdx * rowH,
              colW,
              rowH,
              col.timeOffset,
              2.5,
              lName
            );
          }
        });
      });

      // Bottom Rhythm Strip: Lead II continuous 10 seconds
      const lead2Data = getLead("II");
      if (lead2Data) {
        renderWaveform(
          lead2Data,
          margin,
          margin + grid3x4Height,
          availableW,
          rhythmHeight,
          0.0,
          10.0,
          "II (Continuous Rhythm)"
        );
      }

      // Vertical separation guides between 2.5s columns
      ctx.save();
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 3]);
      ctx.strokeStyle = isDark ? "rgba(148, 163, 184, 0.4)" : "rgba(100, 116, 139, 0.4)";
      for (let c = 1; c < 4; c++) {
        const x = margin + c * colW;
        ctx.beginPath();
        ctx.moveTo(x, margin);
        ctx.lineTo(x, margin + grid3x4Height);
        ctx.stroke();
      }
      ctx.restore();
    } else if (data && layoutMode === "12_stacked") {
      // 12 leads stacked vertically
      const margin = 10;
      const availableW = width - margin * 2;
      const rowH = Math.max(65, (height - margin * 2) / 12);

      data.leads.forEach((lData, idx) => {
        renderWaveform(
          lData,
          margin,
          margin + idx * rowH,
          availableW,
          rowH,
          0.0,
          lData.duration_seconds,
          lData.lead_name
        );
      });
    } else if (data && layoutMode === "single_lead") {
      // Single Lead View
      const lData = getLead(selectedLead) || data.leads[0];
      if (lData) {
        renderWaveform(
          lData,
          12,
          12,
          width - 24,
          height - 24,
          0.0,
          lData.duration_seconds,
          `${lData.lead_name} (Magnified Single Lead)`
        );
      }
    }

    // 6. Caliper Measurement Overlay & Crosshair Cursor
    if (caliperPoints.length > 0) {
      ctx.save();
      ctx.strokeStyle = isDark ? "#fbbf24" : "#b45309";
      ctx.fillStyle = isDark ? "#fbbf24" : "#b45309";
      ctx.lineWidth = 1.4;
      caliperPoints.forEach((pt, idx) => {
        ctx.beginPath();
        ctx.arc(pt.x, pt.y, 4, 0, Math.PI * 2);
        ctx.fill();
        ctx.font = "11px monospace";
        ctx.fillText(idx === 0 ? "A" : "B", pt.x + 6, pt.y - 6);
      });
      if (caliperPoints.length === 2) {
        ctx.setLineDash([4, 3]);
        ctx.beginPath();
        ctx.moveTo(caliperPoints[0].x, caliperPoints[0].y);
        ctx.lineTo(caliperPoints[1].x, caliperPoints[1].y);
        ctx.stroke();
      }
      ctx.restore();
    }

    if (hoverCursor) {
      ctx.save();
      ctx.strokeStyle = isDark ? "#38bdf8" : "#2563eb";
      ctx.lineWidth = 0.8;
      ctx.setLineDash([4, 4]);

      // Vertical line
      ctx.beginPath();
      ctx.moveTo(hoverCursor.x, 0);
      ctx.lineTo(hoverCursor.x, height);
      ctx.stroke();

      // Horizontal line
      ctx.beginPath();
      ctx.moveTo(0, hoverCursor.y);
      ctx.lineTo(width, hoverCursor.y);
      ctx.stroke();

      // Tooltip box
      if (hoverCursor.xVal !== undefined && hoverCursor.yVal !== undefined) {
        const tipText = isCalibrated
          ? `t: ${hoverCursor.xVal.toFixed(3)}s | V: ${hoverCursor.yVal.toFixed(2)}mV`
          : `x: ${hoverCursor.xVal.toFixed(1)}px | y: ${hoverCursor.yVal.toFixed(1)}px`;
        ctx.font = "12px monospace";
        const tipMetrics = ctx.measureText(tipText);
        const tipW = tipMetrics.width + 12;
        const tipH = 22;
        const tipX = Math.min(hoverCursor.x + 10, width - tipW - 8);
        const tipY = Math.max(hoverCursor.y - 30, 8);

        ctx.fillStyle = isDark ? "#1e293b" : "#ffffff";
        ctx.fillRect(tipX, tipY, tipW, tipH);
        ctx.strokeStyle = isDark ? "#38bdf8" : "#2563eb";
        ctx.setLineDash([]);
        ctx.strokeRect(tipX, tipY, tipW, tipH);

        ctx.fillStyle = textColor;
        ctx.fillText(tipText, tipX + 6, tipY + 15);
      }
      ctx.restore();
    }
  }, [
    data,
    extractedWaveform,
    isCalibrated,
    layoutMode,
    traceMode,
    themeMode,
    paperSpeed,
    gain,
    zoom,
    panX,
    panY,
    selectedLead,
    hoverCursor,
    caliperPoints,
    getLead,
  ]);

  // Sync canvas size to container dimensions with devicePixelRatio
  useEffect(() => {
    const handleResize = () => {
      const container = containerRef.current;
      const canvas = canvasRef.current;
      if (!container || !canvas) return;

      const dpr = window.devicePixelRatio || 1;
      const rect = container.getBoundingClientRect();
      const targetW = Math.floor(rect.width) || 640;
      const targetH = compact ? 300 : Math.max(520, Math.floor(window.innerHeight * 0.65));

      canvas.width = targetW * dpr;
      canvas.height = targetH * dpr;
      canvas.style.width = `${targetW}px`;
      canvas.style.height = `${targetH}px`;

      const ctx = canvas.getContext("2d");
      if (ctx) {
        ctx.resetTransform?.();
        ctx.scale(dpr, dpr);
      }
      drawViewer();
    };

    handleResize();
    if (typeof ResizeObserver !== "undefined" && containerRef.current) {
      const ro = new ResizeObserver(handleResize);
      ro.observe(containerRef.current);
      return () => ro.disconnect();
    }
  }, [drawViewer, compact]);

  // Redraw whenever drawViewer dependencies change
  useEffect(() => {
    drawViewer();
  }, [drawViewer]);

  const computeCursorCoords = (mouseX: number, mouseY: number, canvas: HTMLCanvasElement) => {
    const canvasW = canvas.offsetWidth || 640;
    const canvasH = canvas.offsetHeight || (compact ? 300 : 520);
    if (extractedWaveform && !extractedWaveform.is_calibrated) {
      const xVals = extractedWaveform.x_values;
      const finiteYs = extractedWaveform.y_values.filter((y): y is number => y !== null && Number.isFinite(y));
      const xMin = xVals.length > 0 ? Math.min(...xVals) : 0;
      const xMax = xVals.length > 0 ? Math.max(...xVals) : 1;
      const yMin = finiteYs.length > 0 ? Math.min(...finiteYs) : 0;
      const yMax = finiteYs.length > 0 ? Math.max(...finiteYs) : 1;
      const plotW = Math.max(40, canvasW - 56) * zoom;
      const plotH = Math.max(40, canvasH - 92) * zoom;
      const normX = Math.max(0, Math.min(1, (mouseX - 28 - panX) / plotW));
      const normY = Math.max(0, Math.min(1, 1 - (mouseY - 46 - panY) / plotH));
      return {
        xVal: xMin + normX * (xMax === xMin ? 1 : xMax - xMin),
        yVal: yMin + normY * (yMax === yMin ? 1 : yMax - yMin),
      };
    }
    const basePxPerMm = 3.78 * zoom;
    const pxPerSecond = paperSpeed * basePxPerMm;
    const pxPerMv = gain * basePxPerMm;
    const xVal = Math.max(0, (mouseX - 20 - panX) / pxPerSecond);
    const yVal = -(mouseY - canvasH / 2 - panY) / pxPerMv;
    return { xVal, yVal };
  };

  // Pan / Caliper interaction
  const handleMouseDown = (e: React.MouseEvent<HTMLCanvasElement>) => {
    setIsDragging(true);
    setDragMoved(false);
    setDragStart({ x: e.clientX - panX, y: e.clientY - panY });
  };

  const handleMouseMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const mouseX = e.clientX - rect.left;
    const mouseY = e.clientY - rect.top;

    if (isDragging) {
      const nextPanX = e.clientX - dragStart.x;
      const nextPanY = e.clientY - dragStart.y;
      if (Math.abs(nextPanX - panX) > 2 || Math.abs(nextPanY - panY) > 2) {
        setDragMoved(true);
      }
      setPanX(nextPanX);
      setPanY(nextPanY);
    }

    const { xVal, yVal } = computeCursorCoords(mouseX, mouseY, canvas);
    setHoverCursor({ x: mouseX, y: mouseY, xVal, yVal });
  };

  const handleMouseUp = (e: React.MouseEvent<HTMLCanvasElement>) => {
    if (measureActive && !dragMoved && canvasRef.current) {
      const rect = canvasRef.current.getBoundingClientRect();
      const mouseX = e.clientX - rect.left;
      const mouseY = e.clientY - rect.top;
      const { xVal, yVal } = computeCursorCoords(mouseX, mouseY, canvasRef.current);
      setCaliperPoints((prev) => (prev.length >= 2 ? [{ x: mouseX, y: mouseY, xVal, yVal }] : [...prev, { x: mouseX, y: mouseY, xVal, yVal }]));
    }
    setIsDragging(false);
  };

  const handleMouseLeave = () => {
    setIsDragging(false);
    setHoverCursor(null);
  };

  // Zoom interaction via mouse wheel
  const handleWheel = (e: React.WheelEvent<HTMLCanvasElement>) => {
    e.preventDefault();
    const zoomDelta = e.deltaY < 0 ? 1.15 : 0.87;
    setZoom((prev) => Math.max(0.4, Math.min(prev * zoomDelta, 3.5)));
  };

  return (
    <div
      ref={containerRef}
      className={`relative flex flex-col rounded-lg border shadow-sm transition-colors ${
        themeMode === "dark"
          ? "border-slate-800 bg-slate-950 text-slate-100"
          : "border-slate-300 bg-white text-slate-800"
      }`}
    >
      {/* Top Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-3 py-2 dark:border-slate-800">
        {/* Left: Layout and Trace Modes (synthetic multi-lead only) */}
        {!isExtracted ? (
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-semibold text-slate-500 dark:text-slate-400">Layout:</span>
            {(
              [
                { id: "3x4_rhythm", label: "3x4 + Rhythm Strip" },
                { id: "12_stacked", label: "12 Stacked Leads" },
                { id: "single_lead", label: "Single Lead" },
              ] as const
            ).map((mode) => (
              <button
                key={mode.id}
                type="button"
                onClick={() => setLayoutMode(mode.id)}
                className={`rounded px-2.5 py-1 font-medium transition-colors ${
                  layoutMode === mode.id
                    ? "bg-indigo-600 text-white shadow-sm"
                    : "bg-slate-100 text-slate-700 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
                }`}
              >
                {mode.label}
              </button>
            ))}

            <span className="ml-3 font-semibold text-slate-500 dark:text-slate-400">Trace:</span>
            {(
              [
                { id: "raw", label: "Raw (mV)" },
                { id: "preprocessed", label: "Normalized (Z-Score)" },
                { id: "overlay", label: "Overlay Both" },
              ] as const
            ).map((tm) => (
              <button
                key={tm.id}
                type="button"
                onClick={() => setTraceMode(tm.id)}
                className={`rounded px-2.5 py-1 font-medium transition-colors ${
                  traceMode === tm.id
                    ? "bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900"
                    : "bg-slate-100 text-slate-700 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
                }`}
              >
                {tm.label}
              </button>
            ))}
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-semibold text-slate-700 dark:text-slate-200">
              Interactive Trace · Lead {extractedWaveform?.lead_name}
            </span>
            <button
              type="button"
              onClick={() => {
                setMeasureActive((v) => !v);
                if (measureActive) setCaliperPoints([]);
              }}
              className={`rounded border px-2 py-0.5 font-medium ${
                measureActive
                  ? "border-amber-600 bg-amber-100 text-amber-900"
                  : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
              }`}
            >
              {measureActive ? "Measure: On" : "Measure"}
            </button>
            {caliperPoints.length === 2 && (
              <span data-testid="ecg-caliper-delta" className="rounded bg-amber-50 px-2 py-0.5 font-mono text-[11px] text-amber-950">
                {isCalibrated
                  ? `Δt: ${Math.abs((caliperPoints[1].xVal - caliperPoints[0].xVal) * 1000).toFixed(0)} ms · ΔV: ${(caliperPoints[1].yVal - caliperPoints[0].yVal).toFixed(2)} mV`
                  : `Δx: ${Math.abs(caliperPoints[1].xVal - caliperPoints[0].xVal).toFixed(1)} px · Δy: ${(caliperPoints[1].yVal - caliperPoints[0].yVal).toFixed(1)} px`}
              </span>
            )}
          </div>
        )}

        {/* Right: Calibration Controls & View Actions */}
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {isCalibrated && (
            <>
              {/* Paper Speed */}
              <div className="flex items-center gap-1 rounded bg-slate-100 px-2 py-0.5 dark:bg-slate-800">
                <span className="text-slate-500 dark:text-slate-400">Speed:</span>
                <button
                  type="button"
                  onClick={() => setPaperSpeed(25)}
                  className={`rounded px-1.5 py-0.5 ${paperSpeed === 25 ? "font-bold text-indigo-600 dark:text-indigo-400" : ""}`}
                >
                  25 mm/s
                </button>
                <span className="text-slate-400">|</span>
                <button
                  type="button"
                  onClick={() => setPaperSpeed(50)}
                  className={`rounded px-1.5 py-0.5 ${paperSpeed === 50 ? "font-bold text-indigo-600 dark:text-indigo-400" : ""}`}
                >
                  50 mm/s
                </button>
              </div>

              {/* Gain */}
              <div className="flex items-center gap-1 rounded bg-slate-100 px-2 py-0.5 dark:bg-slate-800">
                <span className="text-slate-500 dark:text-slate-400">Gain:</span>
                {[5, 10, 20].map((g) => (
                  <button
                    key={g}
                    type="button"
                    onClick={() => setGain(g)}
                    className={`rounded px-1.5 py-0.5 ${gain === g ? "font-bold text-indigo-600 dark:text-indigo-400" : ""}`}
                  >
                    {g}
                  </button>
                ))}
                <span className="text-slate-500">mm/mV</span>
              </div>
            </>
          )}

          {/* Theme Mode */}
          <button
            type="button"
            onClick={() => setThemeMode(themeMode === "paper" ? "dark" : "paper")}
            className="rounded border border-slate-300 px-2 py-1 font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
            title="Toggle theme (Pink ECG Paper vs Dark Monitor)"
          >
            {themeMode === "paper" ? "Monitor Mode" : "Paper Mode"}
          </button>

          {/* Zoom - / + */}
          <button
            type="button"
            aria-label="Zoom out"
            onClick={() => setZoom((prev) => Math.max(0.4, Number((prev / 1.2).toFixed(2))))}
            className="rounded border border-slate-300 px-2 py-1 font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            −
          </button>
          <button
            type="button"
            aria-label="Zoom in"
            onClick={() => setZoom((prev) => Math.min(3.5, Number((prev * 1.2).toFixed(2))))}
            className="rounded border border-slate-300 px-2 py-1 font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            +
          </button>

          {/* Reset View */}
          <button
            type="button"
            onClick={handleResetView}
            className="rounded border border-slate-300 px-2 py-1 font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
            title="Reset Pan & Zoom"
          >
            Reset ({(zoom * 100).toFixed(0)}%)
          </button>

          {/* Fullscreen */}
          <button
            type="button"
            onClick={handleToggleFullscreen}
            className="rounded border border-slate-300 px-2 py-1 font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
          >
            Fullscreen
          </button>
        </div>
      </div>

      {/* Single lead selector if in single_lead mode (synthetic multi-lead) */}
      {!isExtracted && layoutMode === "single_lead" && data && (
        <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-200 bg-slate-50 px-4 py-2 text-xs dark:border-slate-800 dark:bg-slate-900">
          <span className="font-semibold text-slate-600 dark:text-slate-300">Select Lead:</span>
          {data.leads.map((l) => (
            <button
              key={l.lead_name}
              type="button"
              onClick={() => onSelectLead?.(l.lead_name)}
              className={`rounded px-2 py-0.5 font-mono font-medium transition-colors ${
                selectedLead === l.lead_name
                  ? "bg-indigo-600 text-white"
                  : "bg-white text-slate-700 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
              }`}
            >
              {l.lead_name}
            </button>
          ))}
        </div>
      )}

      {/* Main Interactive HTML5 Canvas */}
      <div className="relative w-full overflow-hidden">
        <canvas
          ref={canvasRef}
          onMouseDown={handleMouseDown}
          onMouseMove={handleMouseMove}
          onMouseUp={handleMouseUp}
          onMouseLeave={handleMouseLeave}
          onWheel={handleWheel}
          className={`block w-full ${measureActive ? "cursor-crosshair" : "cursor-grab active:cursor-grabbing"}`}
        />

        {/* Floating Calibration Legend */}
        <div className="pointer-events-none absolute bottom-3 left-4 rounded bg-white/85 px-2.5 py-1 font-mono text-[11px] text-slate-700 shadow-sm backdrop-blur dark:bg-slate-900/85 dark:text-slate-300">
          {isCalibrated
            ? `${paperSpeed} mm/s · ${gain} mm/mV · ${extractedWaveform?.sampling_rate_hz ?? 500} Hz · 1 sq = 0.04s / 0.1mV`
            : "Uncalibrated · raw pixel trace (px)"}
        </div>

        {/* Overlay trace legend */}
        {traceMode === "overlay" && (
          <div className="pointer-events-none absolute right-4 top-3 flex items-center gap-3 rounded bg-white/85 px-3 py-1 font-mono text-xs shadow-sm backdrop-blur dark:bg-slate-900/85">
            <span className="flex items-center gap-1">
              <span
                className="inline-block h-0.5 w-4"
                style={{ backgroundColor: themeMode === "dark" ? "#22d3ee" : "#111827" }}
              />
              <span className="text-slate-700 dark:text-slate-300">Raw (mV)</span>
            </span>
            <span className="flex items-center gap-1">
              <span
                className="inline-block h-0.5 w-4 border-b-2 border-dashed"
                style={{ borderColor: themeMode === "dark" ? "#f59e0b" : "#4f46e5" }}
              />
              <span className="text-slate-700 dark:text-slate-300">Normalized (Z)</span>
            </span>
          </div>
        )}
      </div>
    </div>
  );
}

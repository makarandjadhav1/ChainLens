"use strict";

document.documentElement.classList.add("js");

const graph = document.querySelector(".graph-window");
if (graph) {
  const plane = graph.querySelector(".graph-plane");
  const canvas = plane.querySelector("canvas");
  const width = canvas.width;
  const height = canvas.height;
  const ratio = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const ctx = canvas.getContext("2d");
  const paths = JSON.parse(canvas.dataset.edges);

  function drawEdges() {
    if (!ctx) return;
    ctx.scale(ratio, ratio);
    ctx.lineWidth = 1.5;
    const parallel = new Map();
    for (const [x1, y1, x2, y2] of paths) {
      const key = [x1, y1, x2, y2].join();
      parallel.set(key, (parallel.get(key) || 0) + 1);
    }
    const offsets = new Map();
    for (const [x1, y1, x2, y2, value] of paths) {
      const key = [x1, y1, x2, y2].join();
      const index = offsets.get(key) || 0;
      offsets.set(key, index + 1);
      const offset = Math.max(-20, Math.min(20, 9 * (index - (parallel.get(key) - 1) / 2)));
      const start = x1 + 56;
      const end = x2 - 58;
      const bend = (start + end) / 2;
      ctx.strokeStyle = "#7895af";
      ctx.fillStyle = "#7895af";
      ctx.beginPath();
      ctx.moveTo(start, y1 + offset);
      ctx.bezierCurveTo(bend, y1 + offset, bend, y2 + offset, end, y2 + offset);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(end, y2 + offset);
      ctx.lineTo(end - 5, y2 + offset - 3);
      ctx.lineTo(end - 5, y2 + offset + 3);
      ctx.closePath();
      ctx.fill();
      if (parallel.get(key) === 1 && value.length <= 4 && paths.length <= 12) {
        ctx.fillStyle = "#a9bdce";
        ctx.font = "10px Consolas, monospace";
        ctx.textAlign = "center";
        ctx.fillText(value, bend, (y1 + y2) / 2 - 7);
      }
    }
  }

  let scale = 1;
  let autoFit = true;

  function applyScale(next) {
    scale = Math.max(0.55, Math.min(1.5, next));
    plane.style.setProperty("--scale", scale);
  }

  function fit() {
    applyScale(Math.min(1, (graph.clientWidth - 8) / width, (graph.clientHeight - 8) / height));
  }

  drawEdges();
  fit();
  // Keep the focus readable on narrow screens while allowing manual fit.
  applyScale(Math.max(0.78, scale));
  const focus = plane.querySelector(".focus");
  if (focus && graph.scrollWidth > graph.clientWidth) {
    graph.scrollLeft = focus.offsetLeft * scale - graph.clientWidth / 2;
  }
  window.addEventListener("resize", () => {
    if (autoFit) {
      fit();
      applyScale(Math.max(0.78, scale));
    }
  });
  for (const button of document.querySelectorAll("[data-zoom]")) {
    button.addEventListener("click", () => {
      autoFit = false;
      if (button.dataset.zoom === "fit") {
        fit();
      } else {
        applyScale(scale * (button.dataset.zoom === "in" ? 1.2 : 1 / 1.2));
      }
    });
  }
}

for (const button of document.querySelectorAll("[data-copy]")) {
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(button.dataset.copy);
      button.textContent = "Copied";
      setTimeout(() => { button.textContent = "Copy TXID"; }, 1400);
    } catch {
      button.textContent = "Select the TXID to copy";
    }
  });
}

const output = document.querySelector('select[name="output"]');
if (output) {
  for (const field of document.querySelectorAll('[name="target"], [name="network"]')) {
    field.addEventListener("change", () => { output.value = ""; });
  }
}

const reviewedWallet = document.querySelector('input[type="hidden"][name="wallet"]');
const traceNetwork = document.querySelector('select[name="network"]');
if (reviewedWallet && traceNetwork) {
  traceNetwork.addEventListener("change", () => { reviewedWallet.value = ""; });
}

const reportData = document.getElementById("report-data");
if (reportData) {
  const report = JSON.parse(reportData.textContent);
  for (const button of document.querySelectorAll("[data-export]")) {
    button.addEventListener("click", () => {
      const kind = button.dataset.export;
      const body = kind === "json" ? JSON.stringify(report, null, 2) : makeCsv(report);
      download(body, kind === "json" ? "application/json" : "text/csv",
        `${report.case || "ChainLens"}-${report.target.slice(0, 8)}.${kind}`);
    });
  }
}

const investigationData = document.getElementById("investigation-data");
if (investigationData) {
  document.querySelector("[data-investigation-export]").addEventListener("click", event => {
    event.preventDefault();
    const report = JSON.parse(investigationData.textContent);
    download(JSON.stringify(report, null, 2), "application/json", `${report.case || "ChainLens"}-investigation.json`);
  });
  document.querySelector("[data-print-report]").addEventListener("click", () => window.print());
}

function download(body, mime, filename) {
  const url = URL.createObjectURL(new Blob([body], {type: mime}));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function makeCsv(report) {
  const rows = [
    ["source_txid", "spent_output_index", "destination_txid", "spending_input_index",
      "amount_base_units", "base_unit", "asset", "address", "script_type"],
    ...report.edges.map(edge => [edge.source, edge.output, edge.destination, edge.input,
      edge.units, report.base_unit, report.asset, edge.address, edge.script_type]),
  ];
  return rows.map(row => row.map(value => {
    let cell = String(value ?? "");
    if (/^[=+\-@\t\r]/.test(cell)) cell = "'" + cell;
    return '"' + cell.replaceAll('"', '""') + '"';
  }).join(",")).join("\r\n") + "\r\n";
}

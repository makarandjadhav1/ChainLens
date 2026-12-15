"use strict";

const root = document.documentElement;
root.classList.add("js");
document.querySelector("[data-theme-toggle]").addEventListener("click", () => {
  root.dataset.theme = root.dataset.theme === "light" ? "dark" : "light";
  try { localStorage.setItem("theme", root.dataset.theme); } catch {}
});

const sources = document.querySelector(".source-picker details");
if (sources) {
  document.addEventListener("click", event => {
    if (!sources.contains(event.target)) sources.open = false;
  });
  sources.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      sources.open = false;
      sources.querySelector("summary").focus();
    }
  });
}

for (const opener of document.querySelectorAll("[data-popup]")) {
  const dialog = document.getElementById(opener.dataset.popup);
  if (!dialog?.showModal) continue;
  opener.setAttribute("aria-haspopup", "dialog");
  opener.addEventListener("click", event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    dialog.showModal();
  });
}

for (const dialog of document.querySelectorAll(".summary-dialog")) {
  dialog.querySelector("[data-dismiss]").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", event => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right ||
        event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
  });
}

function revealDetails() {
  const section = document.getElementById(location.hash.slice(1));
  if (section?.matches("details.fold")) {
    section.open = true;
    section.scrollIntoView({block: "start"});
  }
}
window.addEventListener("hashchange", revealDetails);
revealDetails();
class GraphViewport {
  constructor(panel) {
    this.panel = panel;
    this.viewport = panel.querySelector(".graph-window");
    this.area = panel.querySelector(".graph-area");
    this.plane = panel.querySelector(".graph-plane");
    this.focus = panel.querySelector(".node.focus");
    this.expand = panel.querySelector("[data-expand]");
    this.zoom = panel.querySelector("output");
    this.scale = 1;
    this.autoFit = true;
    this.dialog = document.createElement("dialog");
    this.dialog.setAttribute("aria-label", "Expanded transaction flow");
    this.home = panel.parentElement;
    document.body.append(this.dialog);
    this.expand.addEventListener("click", () => this.toggle());
    this.dialog.addEventListener("close", () => {
      this.home.prepend(this.panel);
      this.setLabel("Expand graph");
      this.autoFit = true;
      this.fit(true);
      this.expand.focus({preventScroll: true});
    });
    for (const button of panel.querySelectorAll("[data-zoom]")) {
      button.addEventListener("click", () => {
        this.autoFit = false;
        const action = button.dataset.zoom;
        if (action === "fit") this.fit(false);
        else this.resize(this.scale * (action === "in" ? 1.2 : 1 / 1.2));
      });
    }
    new ResizeObserver(() => {
      requestAnimationFrame(() => {
        if (this.autoFit) this.fit(true);
      });
    }).observe(this.viewport);
    this.enablePan();
    this.fit(true);
  }

  setLabel(label) {
    this.expand.title = label;
    this.expand.setAttribute("aria-label", label);
  }

  toggle() {
    if (this.dialog.open) return this.dialog.close();
    this.dialog.append(this.panel);
    this.setLabel("Close graph");
    this.dialog.showModal();
    this.autoFit = true;
    this.fit(true);
  }

  fit(readable) {
    const factor = Math.min((this.viewport.clientWidth - 4) / this.plane.offsetWidth,
      (this.viewport.clientHeight - 4) / this.plane.offsetHeight, this.dialog.open ? 2 : 1.5);
    // On phones, leave room for the nearest transaction on either side.
    const minimum = this.viewport.clientWidth < 630
      ? Math.min(0.88, Math.max(0.7, (this.viewport.clientWidth - 8) / 474))
      : 0.67;
    this.resize(readable ? Math.max(minimum, factor) : factor, true);
  }

  resize(next, center = false) {
    const view = this.viewport;
    const x = center ? this.focus.offsetLeft : (view.scrollLeft + view.clientWidth / 2 - this.area.offsetLeft) / this.scale;
    const y = center ? this.focus.offsetTop : (view.scrollTop + view.clientHeight / 2 - this.area.offsetTop) / this.scale;
    this.scale = Math.max(0.05, Math.min(3, next));
    this.plane.style.transform = `scale(${this.scale})`;
    this.area.style.width = `${this.plane.offsetWidth * this.scale}px`;
    this.area.style.height = `${this.plane.offsetHeight * this.scale}px`;
    this.zoom.value = Math.round(this.scale * 100) + "%";
    view.scrollLeft = x * this.scale - view.clientWidth / 2;
    view.scrollTop = y * this.scale - view.clientHeight / 2;
  }

  enablePan() {
    const view = this.viewport;
    let start;
    view.addEventListener("pointerdown", event => {
      if (event.pointerType !== "mouse" || event.button !== 0 || event.target.closest("a")) return;
      view.setPointerCapture(event.pointerId);
      start = [event.clientX + view.scrollLeft, event.clientY + view.scrollTop];
    });
    view.addEventListener("pointermove", event => {
      if (!start || !view.hasPointerCapture(event.pointerId)) return;
      view.scrollLeft = start[0] - event.clientX;
      view.scrollTop = start[1] - event.clientY;
    });
    view.addEventListener("lostpointercapture", () => { start = null; });
  }
}

// Repeat the column headings beside their values when rows stack on small screens.
for (const table of document.querySelectorAll(".records table")) {
  const headings = Array.from(table.tHead.rows[0].cells, cell => cell.textContent);
  for (const row of table.tBodies[0].rows) {
    for (const cell of row.cells) {
      if (cell.colSpan === 1 && !cell.querySelector(".text-link")) {
        cell.dataset.field = headings[cell.cellIndex];
      }
    }
  }
}

const graph = document.querySelector(".panel.flow");
if (graph) new GraphViewport(graph);

for (const button of document.querySelectorAll("[data-copy]")) {
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(button.dataset.copy);
      button.classList.add("copied");
      button.title = "Copied";
      setTimeout(() => {
        button.classList.remove("copied");
        button.title = "Copy TXID";
      }, 1400);
    } catch {
      window.getSelection().selectAllChildren(button.previousElementSibling);
      button.title = "TXID selected. Use your copy shortcut.";
    }
  });
}

const form = document.querySelector(".search form");
if (form && ["core", "live"].includes(form.elements.mode.value)) {
  const button = form.querySelector('[type="submit"]');
  const original = [...button.childNodes];
  form.addEventListener("submit", event => {
    if (form.hasAttribute("aria-busy")) return event.preventDefault();
    form.setAttribute("aria-busy", "true");
    button.textContent = form.elements.target ? "Tracing…" : "Reviewing…";
  });
  window.addEventListener("pageshow", () => {
    form.removeAttribute("aria-busy");
    button.replaceChildren(...original);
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
    button.addEventListener("click", event => {
      event.preventDefault();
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
  const rows = [["From", "To", "Direction", "Block", "Amount", "source_txid", "spent_output_index",
    "destination_txid", "spending_input_index", "amount_base_units", "base_unit", "asset", "address", "script_type"]];
  for (const row of document.querySelectorAll(".transaction-table tr[data-edge]")) {
    const edge = report.edges[Number(row.dataset.edge)];
    rows.push([...Array.from(row.cells, cell => cell.textContent.trim()),
      edge.source, edge.output, edge.destination, edge.input, edge.units,
      report.base_unit, report.asset, edge.address, edge.script_type]);
  }
  return rows.map(row => row.map(value => {
    let cell = String(value ?? "");
    if (/^[=+\-@\t\r]/.test(cell)) cell = "'" + cell;
    return '"' + cell.replaceAll('"', '""') + '"';
  }).join(",")).join("\r\n") + "\r\n";
}

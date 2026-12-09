"""Static GitHub Pages site generation."""

from __future__ import annotations

import json
import time
from pathlib import Path

from .results import load_result_records, summarize, write_json
from .taxonomy import TAXONOMY


HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>CLAASP Benchmarks</title>
  <link rel="stylesheet" href="style.css?v=__ASSET_VERSION__">
</head>
<body>
  <header>
    <h1>CLAASP Solver Benchmarks</h1>
    <details class="site-about">
      <summary>About this dashboard</summary>
      <div class="site-about-body">
        <p>This dashboard reports automated cryptanalysis benchmarks run with <a href="https://github.com/Crypto-TII/claasp" target="_blank" rel="noopener">CLAASP</a> — a Python/Sage library for the algebraic analysis of symmetric cryptographic primitives. Each benchmark encodes a cryptanalytic challenge (finding XOR differential or linear trails, proving bounds, enumerating trails) for a specific cipher, then runs a full solver sweep comparing SAT, SMT, MILP, and CP (MiniZinc) backends.</p>
        <p>Archived results come from GitHub Actions. Current CLAASP v5 results come from EPYC2. Use the CLAASP Version filter to choose a release and CLAASP Revision to choose a recorded commit. The Columns checkboxes control which fields Full Database displays.</p>
        <p>Source: <a href="https://github.com/peacker/claasp_solvers_benchmarks" target="_blank" rel="noopener">github.com/peacker/claasp_solvers_benchmarks</a></p>
      </div>
    </details>
    <p class="site-meta" id="site-generated"></p>
  </header>
  <main>
    <nav class="tabs" aria-label="Views">
      <button class="tab-button active" type="button" data-tab="dashboard-panel">Dashboard</button>
      <button class="tab-button" type="button" data-tab="summary-panel">Benchmark Summary</button>
      <button class="tab-button" type="button" data-tab="database-panel">Full Database</button>
    </nav>
    <section class="filter-panel" aria-label="Benchmark filters">
      <h2>Filters</h2>
      <div id="filters" class="filter-grid"></div>
      <details class="advanced-filters">
        <summary>More filters <span id="advanced-count"></span></summary>
        <div id="advanced-filter-fields" class="filter-grid"></div>
      </details>
    </section>
    <section id="dashboard-panel" class="tab-panel active">
      <div class="dashboard-controls">
        <label>Group by <select id="dashboard-group"></select></label>
        <label>Then by <select id="dashboard-subgroup"></select></label>
        <label class="inline-option"><input type="checkbox" id="dashboard-all"> Show all solvers</label>
      </div>
      <p class="dashboard-explanation">For comparable cases, completion rate comes first and median time breaks ties. The table shows wins and the number of cases each solver contested. Status and duration filters apply to the other tabs.</p>
      <div id="dashboard-groups"></div>
    </section>
    <section id="summary-panel" class="tab-panel">
      <section class="summary">
        <h2 class="section-heading">Stats</h2>
        <div><strong id="count">0</strong><span>runs</span></div>
        <div><strong id="total-wall">-</strong><span>total wall time</span></div>
        <div><strong id="best">-</strong><span>best time</span></div>
        <div><strong id="median">-</strong><span>median time</span></div>
        <div><strong id="statuses">-</strong><span>statuses</span></div>
        <div><strong id="bench-dates">-</strong><span>benchmark dates</span></div>
      </section>
      <div class="toolbar table-toolbar">
        <section>
          <h2>Display</h2>
          <div class="display-controls" aria-label="Summary cell display mode">
            <button type="button" class="display-button active" data-table="summary" data-mode="compact">Compact</button>
            <button type="button" class="display-button" data-table="summary" data-mode="wrap">Wrap Cells</button>
            <button type="button" class="display-button" data-table="summary" data-mode="expanded">Expand Lines</button>
          </div>
        </section>
        <section>
          <h2>Export</h2>
          <button type="button" id="export-summary-csv">Export CSV</button>
        </section>
      </div>
      <table id="summary-table" class="compact">
          <colgroup id="summary-colgroup"></colgroup>
          <thead>
            <tr id="summary-header"></tr>
          </thead>
          <tbody id="summary-rows"></tbody>
        </table>
    </section>
    <section id="database-panel" class="tab-panel">
      <div class="toolbar">
        <section>
          <h2>Columns</h2>
          <div id="column-controls" class="column-controls" aria-label="Column controls"></div>
        </section>
        <section>
          <h2>Display</h2>
          <div class="display-controls" aria-label="Cell display mode">
            <button type="button" class="display-button active" data-table="runs" data-mode="compact">Compact</button>
            <button type="button" class="display-button" data-table="runs" data-mode="wrap">Wrap Cells</button>
            <button type="button" class="display-button" data-table="runs" data-mode="expanded">Expand Lines</button>
          </div>
        </section>
        <section>
          <h2>Export</h2>
          <button type="button" id="export-runs-csv">Export CSV</button>
        </section>
      </div>
      <table id="runs-table" class="compact">
        <colgroup id="runs-colgroup"></colgroup>
        <thead>
          <tr id="runs-header"></tr>
        </thead>
        <tbody id="rows"></tbody>
      </table>
    </section>
  </main>
  <textarea id="cell-tooltip" readonly aria-hidden="true"></textarea>
  <script src="app.js?v=__ASSET_VERSION__"></script>
</body>
</html>
"""

CSS = """body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  color: #17202a;
  background: #f7f8fa;
}
header, main {
  max-width: 1180px;
  margin: 0 auto;
  padding: 24px;
}
header {
  background: #ffffff;
  border-bottom: 1px solid #dfe4ea;
}
h1 {
  margin: 0 0 8px;
  font-size: 28px;
}
h2 {
  margin: 18px 0 10px;
  font-size: 18px;
}
p {
  margin: 0;
  color: #57606f;
}
.site-meta {
  font-size: 12px;
  color: #8395a7;
  margin-top: 6px;
}
.section-heading {
  grid-column: 1 / -1;
  position: sticky;
  left: 0;
  z-index: 2;
  background: #f7f8fa;
}
.filter-panel {
  margin-bottom: 16px;
  position: relative;
  z-index: 10;
  overflow: visible;
}
.site-about {
  margin: 8px 0 2px;
}
.site-about summary {
  cursor: pointer;
  font-size: 13px;
  color: #3498db;
  user-select: none;
}
.site-about-body {
  padding: 8px 0 4px;
}
.site-about-body p {
  margin: 6px 0;
  font-size: 13px;
  color: #57606f;
}
.site-about a {
  color: #3498db;
}
.filter-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(132px, 1fr));
  gap: 10px;
}
.advanced-filters { margin-top: 12px; }
.advanced-filters summary { cursor: pointer; font-size: 13px; font-weight: 600; }
.advanced-filters .filter-grid { margin-top: 10px; }
label {
  display: grid;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
  min-width: 0;
}
.column-controls {
  display: block;
  margin-bottom: 10px;
}
.column-controls label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-weight: 500;
}
.col-ctrl-btns {
  display: flex;
  gap: 6px;
  margin-bottom: 8px;
}
.col-checkboxes {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
}
select {
  width: 100%;
  min-width: 0;
  min-height: 36px;
  border: 1px solid #ced6e0;
  border-radius: 6px;
  background: #ffffff;
  padding: 6px 8px;
}
.tabs {
  display: flex;
  gap: 8px;
  margin: 14px 0;
  border-bottom: 1px solid #dfe4ea;
}
button {
  min-height: 34px;
  border: 1px solid #ced6e0;
  border-radius: 6px;
  background: #ffffff;
  padding: 6px 10px;
  cursor: pointer;
}
.tab-button {
  border-bottom-left-radius: 0;
  border-bottom-right-radius: 0;
  border-bottom-color: transparent;
}
.tab-button.active,
.display-button.active {
  background: #17202a;
  border-color: #17202a;
  color: #ffffff;
}
.tab-panel {
  display: none;
}
.tab-panel.active {
  display: block;
}
.toolbar {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  gap: 18px;
  align-items: start;
  position: sticky;
  left: 0;
  z-index: 3;
  width: fit-content;
  min-width: 100%;
  background: #f7f8fa;
  padding-bottom: 8px;
}
.table-toolbar {
  margin: 12px 0 8px;
}
.display-controls {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.summary {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 12px;
  margin: 16px 0;
}
.summary div {
  background: #ffffff;
  border: 1px solid #dfe4ea;
  border-radius: 8px;
  padding: 14px;
}
.summary strong {
  display: block;
  font-size: 22px;
}
.summary span {
  color: #57606f;
}
section {
  overflow-x: auto;
}
table {
  width: max-content;
  min-width: 100%;
  table-layout: fixed;
  border-collapse: collapse;
  background: #ffffff;
  border: 1px solid #dfe4ea;
}
th, td {
  padding: 9px 10px;
  border-bottom: 1px solid #edf0f2;
  text-align: left;
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  vertical-align: top;
}
#runs-table.fit, #summary-table.fit {
  width: 100%;
  min-width: 0;
}
#runs-table.fit th, #summary-table.fit th { white-space: normal; }
#summary-table.fit col:first-child { width: 32%; }
.tabs, .col-ctrl-btns { flex-wrap: wrap; }
.dashboard-controls { display: flex; gap: 16px; align-items: end; flex-wrap: wrap; }
.dashboard-controls label { min-width: 145px; }
.inline-option { display: flex; align-items: center; min-height: 36px; }
.dashboard-explanation { color: #57606f; font-size: 13px; max-width: 74ch; }
.dashboard-group { margin: 14px 0; background: #fff; border: 1px solid #dfe4ea; border-radius: 8px; padding: 10px 14px; }
.dashboard-group summary { cursor: pointer; font-weight: 600; padding: 4px 0; }
.dashboard-group summary span { font-weight: 400; color: #57606f; }
.dashboard-group table { width: 100%; margin-top: 8px; }
.dashboard-group th { white-space: normal; cursor: default; }
.dashboard-group th, .dashboard-group td { overflow-wrap: anywhere; }
.dashboard-group td:first-child { font-weight: 600; }
table.compact td {
  white-space: nowrap;
  max-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}
table.wrap td {
  white-space: normal;
  max-width: 0;
  overflow: hidden;
  text-overflow: clip;
}
table.expanded {
  table-layout: auto;
  width: max-content;
}
table.expanded td {
  white-space: nowrap;
  overflow: visible;
  text-overflow: clip;
}
th {
  background: #f1f3f5;
  position: sticky;
  top: 0;
  white-space: nowrap;
  cursor: pointer;
  user-select: none;
}
th:hover {
  background: #e8eaed;
}
th.sorted {
  background: #dde1e5;
}
.resizable-th {
  position: relative;
}
.resize-handle {
  position: absolute;
  right: 0;
  top: 0;
  width: 6px;
  height: 100%;
  cursor: col-resize;
  user-select: none;
}
#cell-tooltip {
  display: none;
  position: fixed;
  z-index: 10;
  width: min(620px, calc(100vw - 32px));
  min-height: 96px;
  max-height: 240px;
  padding: 10px;
  border: 1px solid #a4b0be;
  border-radius: 6px;
  background: #ffffff;
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.16);
  color: #17202a;
  font: 12px ui-monospace, SFMono-Regular, Menlo, monospace;
  resize: both;
}
.filter-group {
  display: grid;
  gap: 6px;
  min-width: 0;
}
.filter-label {
  font-size: 13px;
  font-weight: 600;
}
.multi-select {
  position: relative;
}
.multi-select-toggle {
  width: 100%;
  text-align: left;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.multi-select-toggle.ms-active {
  background: #e8f4fd;
  border-color: #3498db;
  color: #1a5276;
}
.multi-select-panel {
  display: none;
  position: absolute;
  top: calc(100% + 2px);
  left: 0;
  min-width: 100%;
  max-height: 260px;
  overflow-y: auto;
  background: #ffffff;
  border: 1px solid #ced6e0;
  border-radius: 6px;
  box-shadow: 0 4px 16px rgba(0,0,0,0.12);
  z-index: 100;
  padding: 4px 0;
}
.multi-select.open .multi-select-panel {
  display: block;
}
.ms-option {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 12px;
  font-size: 13px;
  font-weight: 400;
  cursor: pointer;
  white-space: nowrap;
  min-width: 0;
}
.ms-option:hover {
  background: #f1f3f5;
}
.ms-all {
  font-weight: 600;
  border-bottom: 1px solid #edf0f2;
  padding-bottom: 8px;
  margin-bottom: 2px;
}
@media (max-width: 760px) {
  .toolbar {
    grid-template-columns: 1fr;
  }
}
"""

JS = """const assetVersion = "__ASSET_VERSION__";
const dimensions = [
  ["tier", "Tier", record => record.tier],
  ["campaign", "Campaign", campaign],
  ["size", "Primitive Size", primitiveSize],
  ["architecture", "CPU Architecture", cpuArchitecture],
  ["primitive", "Primitive", record => record.primitive],
  ["source_case", "Source Case", record => record.provenance?.source_case],
  ["primitive_family", "Primitive Family", record => record.primitive_family],
  ["goal", "Task", record => record.goal],
  ["construction", "Construction", record => record.parameters?.construction],
  ["operations", "Nonlinear Operations", record => (record.parameters?.nonlinear_operations || []).join(", ")],
  ["endpoints", "Endpoints", record => record.parameters?.endpoints],
  ["host", "Host", record => record.execution.host || record.execution.machine?.node],
  ["version", "CLAASP Version", claaspVersion],
  ["revision", "CLAASP Revision", claaspRevision],
  ["analysis", "Analysis", record => record.analysis],
  ["claasp_method", "CLAASP Method", record => claaspMethod(record)],
  ["model_family", "Model", record => record.model_family],
  ["solver", "Solver", record => record.execution.solver],
  ["cores", "Core Budget", record => String(coreBudget(record) ?? "Not recorded")],
  ["duration", "Duration", record => durationBucket(record.timing.wall_time_seconds)],
  ["status", "Status", record => record.status],
];
const columnDescriptions = {
  tier: "Benchmark suite tier, such as smoke or extended.",
  benchmark: "Stable run identifier emitted by the benchmark runner.",
  primitive: "Concrete cipher or primitive under test.",
  cipher_parameters: "Cipher parameters reported by CLAASP, such as rounds, block size, and key size.",
  architecture: "CPU, usable cores, platform, and runtime architecture used for the run.",
  claasp_method: "CLAASP model method invoked for this run.",
  goal: "Taxonomy goal recorded in the benchmark manifest.",
  analysis: "Cryptanalytic analysis family recorded in the benchmark manifest.",
  model: "CLAASP modeling family used for this run.",
  solver: "Solver/backend used for this run.",
  solver_version: "Solver version detected from the executable, when available.",
  solver_options: "Executable, options, selector, and command format used to call the solver.",
  status: "Normalized run status.",
  cores: "Actual thread count observed via /proc during the solver run (observed_threads). Falls back to configured num_threads or usable_cpu_count when not available.",
  build: "Model building time reported by CLAASP, when available.",
  solve: "Solver time reported by CLAASP, when available.",
  wall: "End-to-end wall-clock time measured by the benchmark runner.",
  memory: "Peak memory in MB, preferring CLAASP/solver data when available.",
  model_size: "Model size fields such as variables, constraints, clauses, and generated file size.",
  claasp_output: "CLAASP metadata and method-specific fields.",
  solver_output: "Solver-specific metadata and output fields.",
  error: "Error details when a run fails or times out.",
  artifacts: "Captured stdout/stderr excerpts and worker details.",
};
const summaryColumnDescriptions = {
  instance: "Cipher, parameters, CLAASP method, and analysis defining this benchmark instance.",
  runs: "Number of run records in this summary group after filters are applied.",
  solvers: "Solvers represented in this summary group.",
  statuses: "Status counts for this summary group.",
  total_wall: "Sum of wall-clock time for all runs in this summary group.",
  best_wall: "Fastest conclusive wall-clock time in this summary group.",
  median_wall: "Median wall-clock time of conclusive runs in this summary group.",
};
const summaryColumns = [
  ["instance", "Instance", item => item.key, item => item.key],
  ["runs", "Runs", item => item.runs, item => item.runs],
  ["solvers", "Solvers", item => item.solvers, item => item.solvers],
  ["statuses", "Statuses", item => item.statuses, item => item.statuses],
  ["total_wall", "Total Wall", item => item.totalWall, item => item.totalWallRaw],
  ["best_wall", "Best Wall", item => item.bestWall, item => item.bestWallRaw],
  ["median_wall", "Median Wall", item => item.medianWall, item => item.medianWallRaw],
];
const runColumns = [
  ["tier", "Tier", record => record.tier],
  ["date", "Run Date", runDate],
  ["campaign", "Campaign", campaign],
  ["benchmark", "Benchmark", record => record.benchmark_name || record.benchmark_id],
  ["benchmark_id", "Benchmark ID", record => record.benchmark_id],
  ["trial", "Trial", record => record.execution.repeat],
  ["case", "Case", caseLabel],
  ["primitive", "Primitive", record => record.primitive],
  ["cipher_parameters", "Cipher Parameters", record => cipherParameters(record)],
  ["architecture", "Architecture", record => architecture(record)],
  ["claasp_method", "CLAASP Method", record => claaspMethod(record)],
  ["goal", "Task", record => record.goal],
  ["version", "CLAASP Version", claaspVersion],
  ["revision", "CLAASP Revision", claaspRevision],
  ["objective", "Objective", record => {
    if (record.goal === "decide_weight_threshold" && record.analysis === "linear") return null;
    return record.verification?.witness?.objective;
  }],
  ["bound", "Lower Bound", record => record.verification?.lower_bound],
  ["proof", "Proof Time", record => fmtSeconds(record.timing.proof_time_seconds)],
  ["affinity", "CPU Affinity", record => record.execution.affinity],
  ["analysis", "Analysis", record => record.analysis],
  ["model", "Model", record => record.model_family],
  ["solver", "Solver", record => record.execution.solver],
  ["solver_version", "Solver Version", record => (record.solver_output || {}).solver_version],
  ["solver_options", "Solver Options", record => solverOptions(record)],
  ["status", "Status", record => record.status],
  ["cores", "Cores", record => {
    const exec = record.execution || {};
    const observed = exec.observed_threads;
    const n = exec.num_threads;
    const usable = (exec.machine || {}).usable_cpu_count;
    if (observed !== null && observed !== undefined) {
      const budget = n ?? usable;
      return budget !== null && budget !== undefined && Number(budget) !== Number(observed)
        ? `${observed} (budget: ${budget})`
        : String(observed);
    }
    if (n !== null && n !== undefined) {
      return usable !== null && usable !== undefined && usable !== n ? `${n} (avail: ${usable})` : String(n);
    }
    return usable !== null && usable !== undefined ? String(usable) : "NA";
  }],
  ["build", "Build", record => fmtSeconds(record.timing.build_time_seconds)],
  ["solve", "Solve", record => fmtSeconds(record.timing.solve_time_seconds)],
  ["wall", "Wall", record => fmtSeconds(record.timing.wall_time_seconds)],
  ["memory", "Memory", record => fmtMemory(record.resources?.peak_memory_mb)],
  ["model_size", "Model Size", record => modelSize(record)],
  ["claasp_output", "CLAASP Output", record => fmtValue(record.claasp_output || {})],
  ["solver_output", "Solver Output", record => fmtValue(record.solver_output || {})],
  ["error", "Error", record => record.error],
  ["artifacts", "Artifacts", record => fmtValue(record.artifacts || {})],
];
let allResults = [];
let taxonomy = {};
const presets = {
  Default: ["date", "case", "goal", "solver", "status", "cores", "wall", "objective"],
  Timing: ["case", "solver", "status", "cores", "wall", "solve", "proof", "objective", "bound"],
  Provenance: ["date", "tier", "campaign", "benchmark", "architecture", "version", "revision"],
};
let visibleColumns = new Set(presets.Default);
let fitColumns = true;
const filterState = new Map();
const tableState = {
  runs: {displayMode: "compact", columnWidths: {}},
  summary: {displayMode: "compact", columnWidths: {}},
};
const sortState = {
  runs: {column: null, ascending: true},
  summary: {column: null, ascending: true},
};

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function fmtValue(value) {
  if (value === null || value === undefined || value === "") return "NA";
  if (typeof value === "boolean") return value ? "true" : "false";
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(3);
  if (Array.isArray(value)) return `[${value.map(fmtValue).join(", ")}]`;
  if (typeof value === "object") {
    const entries = Object.entries(value).filter(([, item]) => item !== null && item !== undefined);
    if (!entries.length) return "NA";
    return entries.sort(([a], [b]) => a.localeCompare(b)).map(([key, item]) => `${key}=${fmtValue(item)}`).join(", ");
  }
  return String(value);
}

function fmtSeconds(value) {
  return value === null || value === undefined ? "NA" : `${Number(value).toFixed(3)}s`;
}

function fmtDate(iso) {
  return iso ? String(iso).slice(0, 10) : "-";
}

function fmtMemory(value) {
  return value === null || value === undefined ? "NA" : `${Number(value).toFixed(1)} MB`;
}

function durationBucket(value) {
  if (typeof value !== "number") return "NA";
  if (value < 1) return "t < 1s";
  if (value < 60) return "1s <= t < 1m";
  if (value < 3600) return "1m <= t < 1h";
  return "t >= 1h";
}

function cipherParameters(record) {
  const cipher = record.cipher || {};
  const parameters = {...(record.parameters || {}), ...(cipher.parameters || {})};
  for (const key of ["number_of_rounds", "block_bit_size", "key_bit_size", "state_bit_size"]) {
    if (cipher[key] !== null && cipher[key] !== undefined && parameters[key] === undefined) {
      parameters[key] = cipher[key];
    }
  }
  return fmtValue(parameters);
}

function modelSize(record) {
  return fmtValue(record.model || {});
}

function solverOptions(record) {
  const output = record.solver_output || {};
  return fmtValue({
    executable: output.solver_executable,
    options: output.solver_options,
    selector: output.solver_selector,
    format: output.solver_command_format,
  });
}

function campaign(record) {
  return record.campaign || (record.execution.runner === "docker" ? "Archived GitHub Actions" : record.tier);
}

function runDate(record) {
  return fmtDate(record.started_at || record.created_at);
}

function coreBudget(record) {
  const execution = record.execution;
  return execution.num_threads ?? execution.machine?.usable_cpu_count ?? execution.machine?.cpu_count;
}

function cpuArchitecture(record) {
  const machine = record.execution.machine || {};
  return machine.cpu_model || machine.processor || machine.machine || record.execution.host || "Not recorded";
}

function architecture(record) {
  const machine = record.execution.machine || {};
  return [cpuArchitecture(record), `cores=${fmtValue(coreBudget(record))}`, machine.platform]
    .filter(Boolean).join("; ");
}

function caseLabel(record) {
  const rounds = record.parameters?.number_of_rounds ?? record.cipher?.number_of_rounds;
  return record.provenance?.source_case || `${record.primitive}${rounds ? ` · ${rounds} rounds` : ""}`;
}

function primitiveSize(record) {
  const fields = {...record.cipher, ...record.parameters, ...record.cipher?.parameters};
  return [["block_bit_size", "block"], ["key_bit_size", "key"], ["state_bit_size", "state"]]
    .filter(([key]) => fields[key]).map(([key, name]) => `${fields[key]}-bit ${name}`).join(", ") || "Not recorded";
}

function claaspVersion(record) {
  return record.claasp?.version || record.claasp_output?.version || "Not recorded";
}

function claaspRevision(record) {
  return record.claasp?.revision || "Not recorded";
}

function claaspMethod(record) {
  const method = record.execution.claasp_method || (record.claasp_output || {}).method_name;
  return method ? String(method).split(".").pop() : "NA";
}

function median(values) {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

function fieldValue(record, fieldId) {
  const dimension = dimensions.find(([id]) => id === fieldId);
  return dimension ? dimension[2](record) : "";
}

const primaryFilters = ["goal", "analysis", "primitive", "cores", "model_family", "solver", "version"];

function buildFilters() {
  const primary = document.getElementById("filters");
  const advanced = document.getElementById("advanced-filter-fields");
  primary.replaceChildren();
  advanced.replaceChildren();
  for (const [field, labelText, getter] of dimensions) {
    const values = [...new Set(allResults.map(r => getter(r)).filter(Boolean))].sort();
    filterState.set(field, new Set());
    const wrapper = document.createElement("div");
    wrapper.className = "filter-group";
    const lbl = document.createElement("div");
    lbl.className = "filter-label";
    lbl.textContent = labelText;
    wrapper.appendChild(lbl);
    const ms = document.createElement("div");
    ms.className = "multi-select";
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "multi-select-toggle";
    toggle.id = `ms-toggle-${field}`;
    toggle.textContent = "All ▾";
    toggle.addEventListener("click", e => {
      e.stopPropagation();
      document.querySelectorAll(".multi-select.open").forEach(el => { if (el !== ms) el.classList.remove("open"); });
      ms.classList.toggle("open");
    });
    const panel = document.createElement("div");
    panel.className = "multi-select-panel";
    panel.addEventListener("click", event => event.stopPropagation());
    const allLabel = document.createElement("label");
    allLabel.className = "ms-option ms-all";
    const allCb = document.createElement("input");
    allCb.type = "checkbox";
    allCb.checked = true;
    allCb.addEventListener("change", () => {
      filterState.get(field).clear();
      panel.querySelectorAll("input.ms-value").forEach(cb => { cb.checked = false; });
      updateToggleText(field);
      render();
    });
    allLabel.appendChild(allCb);
    allLabel.append(" All");
    panel.appendChild(allLabel);
    for (const v of values) {
      const optLabel = document.createElement("label");
      optLabel.className = "ms-option";
      const optCb = document.createElement("input");
      optCb.type = "checkbox";
      optCb.className = "ms-value";
      optCb.value = v;
      optCb.addEventListener("change", () => {
        const state = filterState.get(field);
        if (optCb.checked) state.add(v);
        else state.delete(v);
        allCb.checked = state.size === 0;
        updateToggleText(field);
        render();
      });
      optLabel.appendChild(optCb);
      optLabel.append(` ${v}`);
      panel.appendChild(optLabel);
    }
    ms.appendChild(toggle);
    ms.appendChild(panel);
    wrapper.appendChild(ms);
    const container = primaryFilters.includes(field) ? primary : advanced;
    container.appendChild(wrapper);
  }
}

function updateToggleText(field) {
  const toggle = document.getElementById(`ms-toggle-${field}`);
  if (!toggle) return;
  const state = filterState.get(field);
  const count = [...filterState].filter(([key, selected]) =>
    !primaryFilters.includes(key) && selected.size > 0).length;
  document.getElementById("advanced-count").textContent = count ? `(${count} active)` : "";
  if (!state || state.size === 0) {
    toggle.textContent = "All ▾";
    toggle.classList.remove("ms-active");
  } else if (state.size === 1) {
    toggle.textContent = `${[...state][0]} ▾`;
    toggle.classList.add("ms-active");
  } else {
    toggle.textContent = `${state.size} selected ▾`;
    toggle.classList.add("ms-active");
  }
}

function filteredResults(forDashboard = false) {
  return allResults.filter(record =>
    dimensions.every(([field, , getter]) => {
      if (forDashboard && ["status", "duration"].includes(field)) return true;
      const state = filterState.get(field);
      if (!state || state.size === 0) return true;
      return state.has(getter(record));
    })
  );
}

const dashboardDimensions = ["goal", "analysis", "primitive", "primitive_family", "size",
  "construction", "cores", "architecture", "model_family", "tier"];

function buildDashboardControls() {
  for (const [id, allLabel, initial] of [
    ["dashboard-group", "All categories", "goal"],
    ["dashboard-subgroup", "None", "analysis"],
  ]) {
    const select = document.getElementById(id);
    select.add(new Option(allLabel, ""));
    for (const [field, name] of dimensions) {
      if (dashboardDimensions.includes(field)) select.add(new Option(name, field));
    }
    select.value = initial;
    select.addEventListener("change", () => renderDashboard(filteredResults(true)));
  }
  document.getElementById("dashboard-all").addEventListener("change", () => renderDashboard(filteredResults(true)));
}

function comparisonKey(record) {
  const execution = record.execution;
  const suffix = `_${(record.model_family || "").toLowerCase()}_${execution.solver}`;
  const archived = execution.runner === "docker";
  const legacyId = archived && record.benchmark_id.endsWith(suffix);
  const instance = legacyId ? record.benchmark_id.slice(0, -suffix.length) : record.benchmark_id;
  return JSON.stringify([
    instance, record.goal, record.analysis, cipherParameters(record),
    claaspVersion(record), claaspRevision(record), execution.protocol, execution.runner,
    cpuArchitecture(record), execution.machine?.platform, coreBudget(record), execution.affinity,
    execution.solver_timeout_seconds ?? execution.timeout_seconds,
    archived ? runDate(record) : execution.host,
  ]);
}

function terminalAnswer(record) {
  return ["sat", "unsat", "optimum"].includes(record.status);
}

function dashboardStats(records) {
  const entries = new Map();
  const cases = new Map();
  for (const record of records) {
    const solver = record.execution.solver;
    const family = record.model_family || "Not recorded";
    const key = JSON.stringify([solver, family]);
    if (!entries.has(key)) entries.set(key, {solver, family, completed: 0, trials: 0, wins: 0, matched: 0});
    const entry = entries.get(key);
    entry.trials += 1;
    if (terminalAnswer(record)) entry.completed += 1;
    if (record.execution.runner === "synthetic") continue;
    const caseKey = comparisonKey(record);
    if (!cases.has(caseKey)) cases.set(caseKey, new Map());
    const group = cases.get(caseKey);
    if (!group.has(key)) group.set(key, []);
    group.get(key).push(record);
  }
  for (const group of cases.values()) {
    const eligible = [...group.entries()].filter(([, rows]) =>
      rows.every(row => row.status !== "error" && Number.isFinite(row.timing.wall_time_seconds)));
    const matchedTrials = new Map();
    for (const [key, rows] of eligible) {
      const repeats = rows.map(row => row.execution.repeat ?? 0).sort((a, b) => a - b).join(",");
      if (!matchedTrials.has(repeats)) matchedTrials.set(repeats, []);
      const completed = rows.filter(terminalAnswer);
      matchedTrials.get(repeats).push({key, count: completed.length,
        time: median(completed.map(row => row.timing.wall_time_seconds))});
    }
    for (const scores of matchedTrials.values()) {
      if (scores.length < 2) continue;
      for (const {key} of scores) entries.get(key).matched += 1;
      scores.sort((a, b) => b.count - a.count || a.time - b.time);
      if (scores[0].count === 0) continue;
      for (const score of scores) {
        if (score.count === scores[0].count && score.time === scores[0].time) entries.get(score.key).wins += 1;
      }
    }
  }
  return [...entries.values()].sort((a, b) =>
    b.wins - a.wins || b.completed / b.trials - a.completed / a.trials || a.solver.localeCompare(b.solver));
}

function readableCategory(value) {
  const special = {
    craft08_baseline: "CRAFT-08 baseline",
    epyc2_followup: "EPYC2 follow-up",
    maxsat_primary: "MaxSAT primary",
    maxsat_overnight: "MaxSAT overnight",
    minimize_active_sboxes: "Minimize active S-boxes",
    decide_weight_threshold: "Decide weight threshold",
  };
  const label = String(value || "Not recorded");
  if (Object.hasOwn(special, label)) return special[label];
  return label.includes("_") ? label.replaceAll("_", " ").replace(/^./, ch => ch.toUpperCase()) : label;
}

function renderDashboard(records) {
  const fields = [...new Set([document.getElementById("dashboard-group").value,
    document.getElementById("dashboard-subgroup").value].filter(Boolean))];
  const all = document.getElementById("dashboard-all").checked;
  const container = document.getElementById("dashboard-groups");
  const open = new Set([...container.querySelectorAll("details[open]")].map(el => el.dataset.group));
  const groups = new Map();
  for (const record of records) {
    const values = [claaspVersion(record), readableCategory(campaign(record)),
      ...fields.map(field => readableCategory(fieldValue(record, field)))];
    const key = values.join(" · ");
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(record);
  }
  if (!groups.size) {
    container.innerHTML = "<p>No runs match these filters.</p>";
    return;
  }
  const groupChanged = ![...open].some(key => groups.has(key));
  container.innerHTML = [...groups.entries()].sort(([a], [b]) => a.localeCompare(b, undefined, {numeric: true}))
    .map(([key, rows], index) => {
      const stats = dashboardStats(rows);
      const winners = stats[0].wins ? stats.filter(item => item.wins === stats[0].wins).map(item => item.solver).join(", ") : "";
      const label = winners ? `${winners} · ${stats[0].wins} wins` : "No matched wins";
      const isOpen = open.has(key) || (groupChanged && index < 3) || groups.size === 1;
      return `<details class="dashboard-group" data-group="${escapeHtml(key)}"${isOpen ? " open" : ""}>
        <summary>${escapeHtml(key)} <span> · ${escapeHtml(label)}</span></summary>
        <table><thead><tr><th>Solver</th><th>Model</th><th>Completed / runs</th><th>Wins / matched cases</th></tr></thead>
        <tbody>${(all ? stats : stats.slice(0, 5)).map(item =>
          `<tr><td>${escapeHtml(item.solver)}</td><td>${escapeHtml(item.family)}</td>
          <td>${item.completed} / ${item.trials}</td><td>${item.wins} / ${item.matched}</td></tr>`).join("")}</tbody></table>
        </details>`;
    }).join("");
}

function instanceKey(record) {
  return [
    record.primitive,
    cipherParameters(record),
    claaspMethod(record),
    record.goal,
    record.analysis,
    claaspVersion(record),
    claaspRevision(record),
    record.execution.runner,
    record.execution.host,
    record.execution.num_threads,
    campaign(record),
    record.tier
  ].join(" | ");
}

function buildColumnControls() {
  const controls = document.getElementById("column-controls");
  controls.innerHTML = "";
  const btnRow = document.createElement("div");
  btnRow.className = "col-ctrl-btns";
  const allColumns = runColumns.map(([id]) => id);
  for (const [name, columns] of Object.entries({...presets, "Select All": allColumns, "Deselect All": []})) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = name;
    button.addEventListener("click", () => {
      visibleColumns = new Set(columns);
      controls.querySelectorAll("input[data-column]").forEach(cb => {
        cb.checked = visibleColumns.has(cb.dataset.column);
      });
      fitColumns = Object.hasOwn(presets, name);
      tableState.runs.displayMode = "compact";
      tableState.runs.columnWidths = {};
      document.querySelectorAll('.display-button[data-table="runs"]').forEach(item => {
        item.classList.toggle("active", item.dataset.mode === "compact");
      });
      render();
    });
    btnRow.appendChild(button);
  }
  controls.appendChild(btnRow);
  const cbBox = document.createElement("div");
  cbBox.className = "col-checkboxes";
  runColumns.forEach(([id, label]) => {
    const lbl = document.createElement("label");
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.dataset.column = id;
    cb.checked = visibleColumns.has(id);
    cb.addEventListener("change", e => {
      const colId = e.target.dataset.column;
      if (e.target.checked) visibleColumns.add(colId);
      else visibleColumns.delete(colId);
      fitColumns = false;
      render();
    });
    lbl.appendChild(cb);
    lbl.append(` ${label}`);
    cbBox.appendChild(lbl);
  });
  controls.appendChild(cbBox);
}

function buildTabs() {
  document.querySelectorAll(".tab-button").forEach(button => {
    button.addEventListener("click", () => {
      document.querySelectorAll(".tab-button").forEach(item => item.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach(item => item.classList.remove("active"));
      button.classList.add("active");
      document.getElementById(button.dataset.tab).classList.add("active");
    });
  });
}

function buildDisplayControls() {
  document.querySelectorAll(".display-button").forEach(button => {
    button.addEventListener("click", () => {
      const tableName = button.dataset.table;
      const state = tableState[tableName];
      state.displayMode = button.dataset.mode;
      if (state.displayMode === "compact") state.columnWidths = {};
      document.querySelectorAll(`.display-button[data-table="${tableName}"]`).forEach(item => item.classList.remove("active"));
      button.classList.add("active");
      document.getElementById(`${tableName === "runs" ? "runs" : "summary"}-table`).className = state.displayMode;
      if (tableName === "runs") renderRunHeader();
      else renderSummaryHeader();
    });
  });
}

function minColumnWidth(label) {
  return Math.max(88, Math.ceil(label.length * 8.2) + 34);
}

function renderTableHeader({tableName, tableId, colgroupId, headerId, columns, descriptions}) {
  const state = tableState[tableName];
  const st = sortState[tableName];
  const fit = state.displayMode !== "expanded" && (tableName === "summary" || fitColumns);
  document.getElementById(tableId).className = `${state.displayMode}${fit ? " fit" : ""}`;
  document.getElementById(colgroupId).innerHTML = columns.map(([id, label]) => `
    <col data-table="${tableName}" data-column="${id}" style="${state.displayMode === "expanded" || (fit && !state.columnWidths[id]) ? "" : `width: ${state.columnWidths[id] || `${minColumnWidth(label)}px`}`}">
  `).join("");
  document.getElementById(headerId).innerHTML = columns.map(([id, label]) => {
    const isSorted = st && st.column === id;
    const arrow = isSorted ? (st.ascending ? " ↑" : " ↓") : "";
    return `<th class="resizable-th${isSorted ? " sorted" : ""}" data-column="${id}" data-table-name="${tableName}" title="${escapeHtml(descriptions[id] || label)}">${escapeHtml(label)}${arrow}<span class="resize-handle" data-table="${tableName}" data-column="${id}"></span></th>`;
  }).join("");
  document.querySelectorAll(`#${headerId} th`).forEach(th => {
    th.addEventListener("click", e => {
      if (e.target.closest(".resize-handle")) return;
      const col = th.dataset.column;
      const tName = th.dataset.tableName;
      const sortSt = sortState[tName];
      if (!sortSt) return;
      if (sortSt.column === col) sortSt.ascending = !sortSt.ascending;
      else { sortSt.column = col; sortSt.ascending = true; }
      render();
    });
  });
  document.querySelectorAll(`#${tableId} .resize-handle`).forEach(handle => {
    handle.addEventListener("mousedown", startResize);
  });
}

function renderRunHeader() {
  const active = runColumns.filter(([id]) => visibleColumns.has(id));
  renderTableHeader({
    tableName: "runs",
    tableId: "runs-table",
    colgroupId: "runs-colgroup",
    headerId: "runs-header",
    columns: active,
    descriptions: columnDescriptions,
  });
}

function renderSummaryHeader() {
  renderTableHeader({
    tableName: "summary",
    tableId: "summary-table",
    colgroupId: "summary-colgroup",
    headerId: "summary-header",
    columns: summaryColumns,
    descriptions: summaryColumnDescriptions,
  });
}

function startResize(event) {
  event.preventDefault();
  const tableName = event.target.dataset.table;
  const columnId = event.target.dataset.column;
  const state = tableState[tableName];
  const col = document.querySelector(`col[data-table="${tableName}"][data-column="${columnId}"]`);
  const startX = event.clientX;
  const startWidth = col.getBoundingClientRect().width;
  function move(moveEvent) {
    const nextWidth = Math.max(70, startWidth + moveEvent.clientX - startX);
    state.columnWidths[columnId] = `${nextWidth}px`;
    col.style.width = state.columnWidths[columnId];
  }
  function stop() {
    document.removeEventListener("mousemove", move);
    document.removeEventListener("mouseup", stop);
  }
  document.addEventListener("mousemove", move);
  document.addEventListener("mouseup", stop);
}

function sortedRunData(records) {
  const st = sortState.runs;
  if (!st.column) return records;
  const colDef = runColumns.find(([id]) => id === st.column);
  if (!colDef) return records;
  const getter = colDef[2];
  return [...records].sort((a, b) => {
    const va = String(getter(a) ?? "");
    const vb = String(getter(b) ?? "");
    const na = parseFloat(va);
    const nb = parseFloat(vb);
    const cmp = (!isNaN(na) && !isNaN(nb)) ? na - nb : va.localeCompare(vb, undefined, {numeric: true});
    return st.ascending ? cmp : -cmp;
  });
}

function buildSummaryData(records) {
  const groups = new Map();
  for (const record of records) {
    const key = instanceKey(record);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(record);
  }
  return [...groups.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([key, items]) => {
    const durations = items.map(r => r.timing.wall_time_seconds).filter(v => typeof v === "number");
    const statuses = items.reduce((counts, r) => { counts[r.status] = (counts[r.status] || 0) + 1; return counts; }, {});
    const solvers = [...new Set(items.map(r => r.execution.solver).filter(Boolean))].sort();
    const total = durations.length ? durations.reduce((s, v) => s + v, 0) : null;
    const completed = items.filter(r => ["sat", "unsat", "optimum"].includes(r.status))
      .map(r => r.timing.wall_time_seconds).filter(v => typeof v === "number");
    const best = completed.length ? Math.min(...completed) : null;
    const med = median(completed);
    return {
      key,
      runs: items.length,
      solvers: solvers.join(", ") || "NA",
      statuses: Object.entries(statuses).map(([k, v]) => `${k}: ${v}`).join(", ") || "NA",
      totalWall: total !== null ? fmtSeconds(total) : "NA",
      totalWallRaw: total,
      bestWall: best !== null ? fmtSeconds(best) : "NA",
      bestWallRaw: best,
      medianWall: fmtSeconds(med),
      medianWallRaw: med,
    };
  });
}

function sortedSummaryData(summaryRows) {
  const st = sortState.summary;
  if (!st.column) return summaryRows;
  const colDef = summaryColumns.find(([id]) => id === st.column);
  if (!colDef) return summaryRows;
  const rawGetter = colDef[3];
  return [...summaryRows].sort((a, b) => {
    const va = rawGetter(a);
    const vb = rawGetter(b);
    const aNum = typeof va === "number";
    const bNum = typeof vb === "number";
    if (aNum || bNum) {
      const na = aNum ? va : (st.ascending ? Infinity : -Infinity);
      const nb = bNum ? vb : (st.ascending ? Infinity : -Infinity);
      return st.ascending ? na - nb : nb - na;
    }
    const sa = String(va ?? "");
    const sb = String(vb ?? "");
    return st.ascending ? sa.localeCompare(sb, undefined, {numeric: true}) : sb.localeCompare(sa, undefined, {numeric: true});
  });
}

function renderBenchmarkSummary(records) {
  const summaryRows = sortedSummaryData(buildSummaryData(records));
  renderSummaryHeader();
  document.getElementById("summary-rows").innerHTML = summaryRows.map(item => `
      <tr>
        ${summaryColumns.map(([, , getter]) => {
          const value = fmtValue(getter(item));
          return `<td data-full="${escapeHtml(value)}">${escapeHtml(value)}</td>`;
        }).join("")}
      </tr>
    `).join("");
}

function render() {
  const records = filteredResults();
  const durations = records.map(record => record.timing.wall_time_seconds).filter(value => typeof value === "number");
  const statusCounts = records.reduce((counts, record) => {
    counts[record.status] = (counts[record.status] || 0) + 1;
    return counts;
  }, {});
  document.getElementById("count").textContent = records.length;
  document.getElementById("total-wall").textContent = durations.length ? fmtSeconds(durations.reduce((total, value) => total + value, 0)) : "-";
  document.getElementById("best").textContent = durations.length ? fmtSeconds(Math.min(...durations)) : "-";
  document.getElementById("median").textContent = fmtSeconds(median(durations));
  document.getElementById("statuses").textContent = Object.entries(statusCounts).map(([k, v]) => `${k}: ${v}`).join(", ") || "-";
  const timestamps = records.map(r => r.started_at || r.created_at).filter(Boolean).sort();
  const earliest = timestamps.length ? fmtDate(timestamps[0]) : "-";
  const latest = timestamps.length ? fmtDate(timestamps[timestamps.length - 1]) : "-";
  document.getElementById("bench-dates").textContent = earliest === latest ? earliest : `${earliest} – ${latest}`;
  renderDashboard(filteredResults(true));
  renderBenchmarkSummary(records);
  renderRunHeader();
  const active = runColumns.filter(([id]) => visibleColumns.has(id));
  document.getElementById("rows").innerHTML = sortedRunData(records).map(record => `
    <tr>
      ${active.map(([, , getter]) => {
        const value = fmtValue(getter(record));
        return `<td data-full="${escapeHtml(value)}">${escapeHtml(value)}</td>`;
      }).join("")}
    </tr>
  `).join("");
  bindCellTooltips();
}

function exportCsv(tableName) {
  const records = filteredResults();
  let headers, rows;
  if (tableName === "runs") {
    const active = runColumns.filter(([id]) => visibleColumns.has(id));
    headers = active.map(([, label]) => label);
    rows = sortedRunData(records).map(record =>
      active.map(([, , getter]) => String(getter(record) ?? ""))
    );
  } else {
    headers = summaryColumns.map(([, label]) => label);
    rows = sortedSummaryData(buildSummaryData(records)).map(item =>
      summaryColumns.map(([, , getter]) => String(getter(item) ?? ""))
    );
  }
  const esc = v => `"${v.replaceAll('"', '""')}"`;
  const csv = [headers.map(esc).join(","), ...rows.map(r => r.map(esc).join(","))].join("\\n");
  const blob = new Blob([csv], {type: "text/csv"});
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `claasp_benchmarks_${tableName}.csv`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

document.addEventListener("click", () => {
  document.querySelectorAll(".multi-select.open").forEach(el => el.classList.remove("open"));
});

function bindCellTooltips() {
  const tooltip = document.getElementById("cell-tooltip");
  document.querySelectorAll("#runs-table td, #summary-table td").forEach(cell => {
    cell.addEventListener("mouseenter", event => {
      tooltip.value = event.currentTarget.dataset.full || "";
      tooltip.style.display = "block";
      tooltip.setAttribute("aria-hidden", "false");
      moveTooltip(event);
    });
    cell.addEventListener("mousemove", moveTooltip);
    cell.addEventListener("mouseleave", () => {
      tooltip.style.display = "none";
      tooltip.setAttribute("aria-hidden", "true");
    });
  });
}

function moveTooltip(event) {
  const tooltip = document.getElementById("cell-tooltip");
  const left = Math.min(event.clientX + 14, window.innerWidth - tooltip.offsetWidth - 16);
  const top = Math.min(event.clientY + 14, window.innerHeight - tooltip.offsetHeight - 16);
  tooltip.style.left = `${Math.max(12, left)}px`;
  tooltip.style.top = `${Math.max(12, top)}px`;
}

function buildExportButtons() {
  document.getElementById("export-summary-csv").addEventListener("click", () => exportCsv("summary"));
  document.getElementById("export-runs-csv").addEventListener("click", () => exportCsv("runs"));
}

Promise.all([
  fetch(`results.json?v=${assetVersion}`).then(response => response.json()),
  fetch(`taxonomy.json?v=${assetVersion}`).then(response => response.json())
])
  .then(([results, taxonomyData]) => {
    allResults = results;
    taxonomy = taxonomyData;
    const generatedAt = new Date(parseInt(assetVersion) * 1000);
    document.getElementById("site-generated").textContent = `Last updated: ${generatedAt.toUTCString().replace(/ GMT$/, " UTC")}`;
    buildFilters();
    buildDashboardControls();
    buildTabs();
    buildColumnControls();
    buildDisplayControls();
    buildExportButtons();
    render();
  });
"""


def generate_site(results_dir: Path, output_dir: Path) -> None:
    records = load_result_records(results_dir)
    asset_version = str(int(time.time()))
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "results.json", records)
    write_json(output_dir / "summary.json", summarize(records))
    write_json(output_dir / "taxonomy.json", TAXONOMY)
    (output_dir / "index.html").write_text(HTML.replace("__ASSET_VERSION__", asset_version), encoding="utf-8")
    (output_dir / "style.css").write_text(CSS, encoding="utf-8")
    (output_dir / "app.js").write_text(JS.replace("__ASSET_VERSION__", asset_version), encoding="utf-8")

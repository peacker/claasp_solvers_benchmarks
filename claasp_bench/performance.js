/* Minimum-weight comparisons for the Dashboard tab. */
const profileState = {
  view: "case", caseKey: "", scope: "matched_maxsat", hidden: new Set(), records: [],
};
const profileColors = ["#126b83", "#a44b12", "#5843a6", "#216c42", "#a02c66", "#555c6e"];
const profileDashes = ["", "7 4", "2 3", "10 4 2 4", "12 5", "5 3 2 3"];

function performanceVersion(record) {
  return record.solver_output?.solver_version || record.solver?.version || "Not recorded";
}

function minimumWeightRecord(record) {
  return record.execution.runner !== "synthetic" && record.goal === "minimize_trail_weight";
}

function performanceSolverKey(record) {
  return JSON.stringify([record.execution.solver, record.model_family || "Unknown model", performanceVersion(record)]);
}

function proofSeconds(record) {
  const seconds = record.timing.proof_time_seconds ?? record.timing.wall_time_seconds;
  if (record.status !== "optimum" || !Number.isFinite(seconds) || seconds < 0) return Infinity;
  if (record.execution.runner === "epyc2") {
    const verification = record.verification;
    if (!verification?.witness?.valid || !Number.isFinite(verification.witness.objective) ||
        !Number.isFinite(verification.lower_bound) ||
        Math.abs(verification.witness.objective - verification.lower_bound) > 1e-6) return Infinity;
  }
  // The profile uses a positive floor for times recorded as zero.
  return Math.max(0.001, seconds);
}

function performanceCap(record) {
  return record.execution.solver_timeout_seconds ?? record.execution.timeout_seconds;
}

function caseGroups(records) {
  const groups = new Map();
  for (const record of records) {
    const key = comparisonKey(record);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(record);
  }
  return groups;
}

function solverGroups(records) {
  const groups = new Map();
  for (const record of records) {
    const key = performanceSolverKey(record);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(record);
  }
  return groups;
}

function profileMedian(records) {
  return median(records.map(proofSeconds));
}

function comparisonPanel(records) {
  const solvers = solverGroups(records);
  const cases = caseGroups(records);
  const matched = [];
  for (const rows of cases.values()) {
    const bySolver = solverGroups(rows);
    if (bySolver.size !== solvers.size || solvers.size < 2) continue;
    const repeats = [...bySolver.values()].map(trials => trials.map(row => row.execution.repeat ?? 0)
      .sort((a, b) => a - b).join(","));
    if (new Set(repeats).size !== 1) continue;
    if (rows.some(row => !["optimum", "timeout"].includes(row.status) ||
                         (row.status === "optimum" && !Number.isFinite(proofSeconds(row))))) continue;
    const objectives = rows.filter(row => row.status === "optimum")
      .map(row => row.verification?.witness?.objective).filter(Number.isFinite);
    if (Math.max(...objectives) - Math.min(...objectives) > 1e-6) continue;
    const model = rows[0];
    const times = new Map([...bySolver].map(([key, trials]) => [key, profileMedian(trials)]));
    matched.push({
      family: model.primitive_family || "Not recorded",
      primitive: model.primitive,
      instance: JSON.stringify([model.analysis, cipherParameters(model)]),
      times,
      fastest: Math.min(...times.values()),
    });
  }
  const strata = new Map();
  for (const cell of matched) {
    if (!strata.has(cell.family)) strata.set(cell.family, new Map());
    const primitives = strata.get(cell.family);
    if (!primitives.has(cell.primitive)) primitives.set(cell.primitive, new Map());
    const instances = primitives.get(cell.primitive);
    if (!instances.has(cell.instance)) instances.set(cell.instance, []);
    instances.get(cell.instance).push(cell);
  }
  for (const primitives of strata.values()) {
    for (const instances of primitives.values()) {
      for (const settings of instances.values()) {
        for (const cell of settings) {
          cell.weight = 1 / (strata.size * primitives.size * instances.size * settings.length);
        }
      }
    }
  }
  const profiles = [...solvers.keys()].map(key => {
    const ratios = matched.map(cell => {
      const time = cell.times.get(key);
      return {ratio: Number.isFinite(time) ? time / cell.fastest : Infinity, weight: cell.weight};
    });
    const within = factor => ratios.reduce((sum, item) =>
      sum + ((Number.isFinite(item.ratio) && item.ratio <= factor) ? item.weight : 0), 0);
    return {key, ratios, wins: within(1), near: within(2), coverage: within(Infinity)};
  }).sort((a, b) => compareProfileScores(a, b) || a.key.localeCompare(b.key));
  return {matched, total: cases.size, profiles};
}

function compareProfileScores(a, b) {
  for (const score of ["coverage", "near", "wins"]) {
    const difference = b[score] - a[score];
    if (Math.abs(difference) > 1e-12) return difference;
  }
  return 0;
}

function performanceCaseLabel(rows) {
  const first = rows[0];
  const host = first.execution.host || first.execution.machine?.cpu_model || "Host not recorded";
  const limit = performanceCap(first);
  const rounds = first.parameters?.number_of_rounds ?? first.cipher?.number_of_rounds;
  const roundsLabel = !first.provenance?.source_case && rounds && !caseLabel(first).includes("rounds")
    ? ` · ${rounds} rounds` : "";
  return `${caseLabel(first)}${roundsLabel} · ${readableCategory(first.analysis)} · ${host} · ${coreBudget(first) ?? "?"} cores${limit ? ` · ${limit} s` : ""} · ${readableCategory(campaign(first))}`;
}

function performanceSolverLabel(key) {
  const [name, model, version] = JSON.parse(key);
  return `${name} · ${model}${version === "Not recorded" ? "" : ` · ${version}`}`;
}

function caseDetails(record) {
  const witness = record.verification?.witness;
  const bound = record.verification?.lower_bound;
  const label = `${performanceSolverLabel(performanceSolverKey(record))} · trial ${record.execution.repeat ?? 1}`;
  const details = [record.status === "optimum" ? "Verified optimum" : readableCategory(record.status)];
  if (Number.isFinite(proofSeconds(record))) details.push(fmtSeconds(proofSeconds(record)));
  if (record.status === "timeout" && Number.isFinite(performanceCap(record))) details.push(`cap ${performanceCap(record)} s`);
  if (witness?.valid && Number.isFinite(witness.objective)) details.push(`objective ${witness.objective}`);
  if (Number.isFinite(bound)) details.push(`bound ${bound}`);
  return `${label} · ${details.join(" · ")}`;
}

function renderPerformanceCase(container, rows) {
  const first = rows[0];
  const settings = [`CLAASP ${claaspVersion(first)}`, cpuArchitecture(first), first.execution.machine?.platform,
    cipherParameters(first)].filter(Boolean).join(" · ");
  const bySolver = solverGroups(rows);
  const sorted = [...bySolver.entries()].sort((a,b) =>
    profileMedian(a[1]) - profileMedian(b[1]) || performanceSolverLabel(a[0]).localeCompare(performanceSolverLabel(b[0])));
  const complete = rows.map(proofSeconds).filter(Number.isFinite);
  const timeouts = rows.filter(row => row.status === "timeout").map(performanceCap).filter(Number.isFinite);
  const upper = Math.max(0.001, ...complete, ...timeouts);
  const lower = Math.max(0.001, Math.min(...complete, upper));
  const log = upper / lower >= 30;
  const min = log ? 10 ** Math.floor(Math.log10(lower)) : 0;
  const max = log ? 10 ** Math.ceil(Math.log10(upper)) : upper;
  const position = time => log ? 100 * Math.log(time/min) / Math.log(max/min) : 100 * time / max;
  const ticks = log
    ? Array.from({length: Math.round(Math.log10(max/min)) + 1}, (_, i) => min * 10**i)
    : [0, max/4, max/2, 3*max/4, max];
  const statusLegend = "Dots show proofs, squares show timeouts at the cap, and ticks show trial medians. Select a mark for its result.";
  container.innerHTML = `<p class="profile-note">${escapeHtml(settings)}</p><p class="profile-note">${statusLegend}</p><div class="profile-plot">
    <div class="case-series"><span class="case-axis-label">Proof time · ${log ? "log scale" : "seconds"}</span><div class="case-track case-axis">
      ${ticks.map(t => `<span class="case-tick" style="left:${position(t)}%">${escapeHtml(Number(t.toPrecision(3)) + " s")}</span>`).join("")}</div></div>
    ${sorted.map(([key, trials]) => {
      const medianTime = profileMedian(trials);
      const count = trials.filter(row => Number.isFinite(proofSeconds(row))).length;
      const marks = trials.map((row, index) => {
        const time = proofSeconds(row);
        const kind = Number.isFinite(time) ? "proof" : row.status === "timeout" && Number.isFinite(performanceCap(row)) ? "timeout" : "other";
        if (kind === "other") return "";
        const value = kind === "proof" ? time : performanceCap(row);
        const description = escapeHtml(caseDetails(row));
        const vertical = 8 + 28 * ((index + 0.5) / trials.length);
        return `<button type="button" class="case-mark" data-kind="${kind}" data-detail="${description}" aria-label="${description}" title="${description}" style="left:${position(value)}%;top:${vertical}px"></button>`;
      }).join("");
      return `<div class="case-series"><span class="case-title">${escapeHtml(performanceSolverLabel(key))}
        <small>${count}/${trials.length} proofs${Number.isFinite(medianTime) ? ` · median ${fmtSeconds(medianTime)}` : ""}
        ${trials.some(row => row.status !== "timeout" && !Number.isFinite(proofSeconds(row))) ? " · other outcomes recorded" : ""}</small></span>
        <div class="case-track">${Number.isFinite(medianTime) ? `<span class="case-median" style="left:${position(medianTime)}%"></span>` : ""}${marks}</div></div>`;
    }).join("")}
    </div><p class="profile-detail" id="case-proof-detail"></p>`;
  const detail = container.querySelector("#case-proof-detail");
  for (const mark of container.querySelectorAll(".case-mark")) {
    const select = () => { detail.textContent = mark.dataset.detail; };
    mark.addEventListener("click", select);
    mark.addEventListener("focus", select);
  }
}

function percentProfile(value) {
  return `${Math.round(value * 100)}%`;
}

function renderProfileChart(container, profiles) {
  const width = Math.max(300, container.clientWidth || 640);
  const left = 46, right = width - 24, top = 25, bottom = 185;
  const factors = [1,2,5,10,20,50,100,200,500,1000,2000,5000,10000];
  const maxRatio = Math.max(2, ...profiles.flatMap(p => p.ratios.map(item => item.ratio).filter(Number.isFinite)));
  const limit = factors.find(factor => factor >= maxRatio) ?? Math.ceil(maxRatio);
  const x = ratio => left + (right - left) * Math.log(ratio) / Math.log(limit);
  const y = share => bottom - (bottom - top) * share;
  const line = (x1,y1,x2,y2) => `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="#dfe4ea"/>`;
  const label = (x,y,text,anchor) => `<text x="${x}" y="${y}" text-anchor="${anchor}" font-size="12">${escapeHtml(text)}</text>`;
  const xTicks = [...new Set([...factors.filter(f => f <= limit && (width > 520 || [1,2,5,10,100,1000].includes(f))), limit])]
    .filter((f, i, arr) => f === limit || i === 0 || x(limit)-x(f) >= 26);
  let marks = label(left, 14, "Matched cases", "start");
  for (const tick of [0,.25,.5,.75,1]) marks += line(left,y(tick),right,y(tick)) + label(left-5,y(tick)+4,percentProfile(tick),"end");
  for (const factor of xTicks) marks += label(x(factor),bottom+17,`${factor}×`,"middle");
  marks += label((left+right)/2,222,"Time relative to fastest solver","middle");
  profiles.forEach((profile, index) => {
    if (profileState.hidden.has(profile.key)) return;
    const color = profileColors[index % profileColors.length];
    const dash = profileDashes[index % profileDashes.length];
    let share = profile.wins, path = `M ${left} ${y(share)}`;
    const steps = profile.ratios.filter(item => Number.isFinite(item.ratio) && item.ratio > 1)
      .sort((a,b) => a.ratio-b.ratio);
    for (const step of steps) {
      share += step.weight;
      path += ` H ${x(step.ratio)} V ${y(share)}`;
    }
    path += ` H ${right}`;
    const description = `${performanceSolverLabel(profile.key)} · ${percentProfile(profile.wins)} fastest · ${percentProfile(profile.near)} within 2× · ${percentProfile(profile.coverage)} complete`;
    marks += `<path d="${path}" fill="none" stroke="${color}" stroke-width="2.5" stroke-dasharray="${dash}"><title>${escapeHtml(description)}</title></path>`;
  });
  container.innerHTML = `<svg class="profile-chart" viewBox="0 0 ${width} 229" role="img" aria-label="Performance profiles showing the share of matched cases proved within a factor of the fastest solver">${marks}</svg>`;
}

function renderPerformanceAcross(container, records) {
  const {matched, total, profiles} = comparisonPanel(records);
  if (!matched.length) {
    container.innerHTML = `<p class="profile-note">No common panel across ${total} case settings. Select a narrower campaign or fewer solver versions.</p>`;
    return;
  }
  const leaders = profiles.filter(p => compareProfileScores(p, profiles[0]) === 0);
  const lead = profiles[0].coverage ? `<strong>${escapeHtml(leaders.map(p=>performanceSolverLabel(p.key)).join(", "))}</strong>${leaders.length === 1 ? " leads" : " tie for the lead"} by completion, then share within 2×, then fastest share.` : "No solver proved an optimum in a majority of trials on a matched case.";
  container.innerHTML = `<p class="profile-note">${lead} <strong>${matched.length}</strong> of ${total} case settings matched.</p>
    <div class="profile-plot"><div id="profile-chart-holder"></div></div>
    <p class="profile-note">Equal weight per primitive family, primitive, and instance within that hierarchy. A case needs the same recorded trials for every selected solver version. Timeouts count as unfinished. A case time is the trial median, with unfinished trials treated as infinite. Zero-second readings use a 1 ms floor.</p>
    <div class="profile-legend" aria-label="Show or hide profile lines">${profiles.map((p,index) =>
      `<label><input type="checkbox" data-profile-index="${index}" ${profileState.hidden.has(p.key) ? "" : "checked"}><span class="profile-key" style="--series-color:${profileColors[index%profileColors.length]}"></span>
      <span>${escapeHtml(performanceSolverLabel(p.key))} · ${percentProfile(p.wins)} fastest · ${percentProfile(p.near)} within 2× · ${percentProfile(p.coverage)} complete</span></label>`).join("")}</div>`;
  const holder = container.querySelector("#profile-chart-holder");
  renderProfileChart(holder, profiles);
  for (const checkbox of container.querySelectorAll("[data-profile-index]")) {
    checkbox.addEventListener("change", () => {
      const key = profiles[Number(checkbox.dataset.profileIndex)].key;
      if (checkbox.checked) profileState.hidden.delete(key);
      else profileState.hidden.add(key);
      renderProfileChart(holder, profiles);
    });
  }
}

function buildDashboardControls() {
  for (const view of ["case", "across"]) {
    document.getElementById(`profile-${view}-tab`).addEventListener("click", () => {
      profileState.view = view;
      renderDashboard(profileState.records);
    });
  }
  window.addEventListener("resize", () => {
    if (profileState.view === "across" && document.getElementById("dashboard-panel").classList.contains("active")) {
      renderDashboard(profileState.records);
    }
  });
}

function renderDashboard(records) {
  profileState.records = records;
  const eligible = records.filter(minimumWeightRecord);
  const controls = document.getElementById("profile-controls");
  const content = document.getElementById("profile-content");
  for (const view of ["case", "across"]) {
    document.getElementById(`profile-${view}-tab`).setAttribute("aria-pressed", String(profileState.view === view));
  }
  if (!eligible.length) {
    controls.replaceChildren();
    const archived = records.some(row => row.execution.runner === "docker" &&
      /find_lowest_weight$/.test(row.execution.kind || ""));
    content.innerHTML = `<p class="profile-note">${archived
      ? "Archived lowest-weight runs are available in Full Database. Returned trails in that archive have SAT status and lack the verified optimum records used here."
      : "No minimum-weight optimization runs match these filters."}</p>`;
    return;
  }
  const field = document.createElement("label");
  const select = document.createElement("select");
  field.textContent = profileState.view === "case" ? "Benchmark case" : "Comparison scope";
  field.append(select);
  controls.replaceChildren(field);
  if (profileState.view === "case") {
    const cases = caseGroups(eligible);
    const options = [...cases].sort((a,b) => performanceCaseLabel(a[1]).localeCompare(performanceCaseLabel(b[1]), undefined, {numeric:true}));
    options.forEach(([key, rows]) => select.add(new Option(performanceCaseLabel(rows), key)));
    if (!cases.has(profileState.caseKey)) {
      const preferred = options.find(([, rows]) => campaign(rows[0]) === "maxsat_primary" &&
                              rows[0].provenance?.source_case === "speck-07");
      profileState.caseKey = (preferred ?? options[0])[0];
    }
    select.value = profileState.caseKey;
    select.addEventListener("change", () => {
      profileState.caseKey = select.value;
      renderPerformanceCase(content, cases.get(select.value));
    });
    renderPerformanceCase(content, cases.get(select.value));
    return;
  }
  const campaigns = [...new Set(eligible.map(campaign))].sort();
  const options = new Map([["all_campaigns", "All selected campaigns"]]);
  if (campaigns.some(name => ["maxsat_primary", "maxsat_overnight"].includes(name))) {
    options.set("matched_maxsat", "Matched MaxSAT and Innovium campaigns");
  }
  campaigns.forEach(name => options.set(name, readableCategory(name)));
  options.forEach((label, key) => select.add(new Option(label, key)));
  if (!options.has(profileState.scope)) profileState.scope = "all_campaigns";
  select.value = profileState.scope;
  const scoped = () => eligible.filter(row => select.value === "all_campaigns" ||
    (select.value === "matched_maxsat" ? ["maxsat_primary", "maxsat_overnight"].includes(campaign(row)) : campaign(row) === select.value));
  select.addEventListener("change", () => {
    profileState.scope = select.value;
    renderPerformanceAcross(content, scoped());
  });
  renderPerformanceAcross(content, scoped());
}

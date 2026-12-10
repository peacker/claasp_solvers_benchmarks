/* Task-specific solver comparisons for the Dashboard tab. */
const dashboardTasks = {
  minimize_trail_weight: {
    label: "Minimum trail weight",
    metric: "Time to prove the minimum trail weight",
    timeLabel: "Proof time",
    scope: "matched_maxsat",
  },
  minimize_active_sboxes: {
    label: "Minimum active S-boxes",
    metric: "Time to prove the minimum active S-box count",
    timeLabel: "Proof time",
    scope: "matched_maxsat",
  },
  decide_weight_threshold: {
    label: "Decide a weight threshold",
    metric: "Time to return a verified feasible trail or report infeasibility at the specified weight limit",
    timeLabel: "Decision time",
    scope: "bare_metal_followup",
  },
  find_one_trail: {
    label: "Find one trail (archive)",
    metric: "End-to-end time for CLAASP v3.2.0 to report a trail. The archive records solver-reported results",
    timeLabel: "Wall time",
  },
  enumerate_trails: {
    label: "Enumerate fixed-weight trails (archive)",
    metric: "End-to-end time for CLAASP v3.2.0 to return its enumeration result. The archive records counts from the solver API without independent checks of completeness",
    timeLabel: "Wall time",
  },
};
const optimizationGoals = new Set(["minimize_trail_weight", "minimize_active_sboxes"]);
const profileState = {
  task: "minimize_trail_weight", view: "case", caseKey: "", scopes: new Map(), panels: new Map(),
  hidden: new Set(), records: [],
};
const profileColors = ["#126b83", "#a44b12", "#5843a6", "#216c42", "#a02c66", "#555c6e"];
const profileDashes = ["", "7 4", "2 3", "10 4 2 4", "12 5", "5 3 2 3"];

function performanceVersion(record) {
  return record.solver_output?.solver_version || record.solver?.version || "Not recorded";
}

function solverConfiguration(record) {
  return record.execution.solver_configuration || "default";
}

function performanceSolverKey(record) {
  const parameters = Object.entries(record.solver_output?.solver_parameters || {}).sort(([a], [b]) => a.localeCompare(b));
  return JSON.stringify([record.execution.solver, record.model_family || "Unknown model", performanceVersion(record),
    solverConfiguration(record), parameters]);
}

function conclusiveResult(record) {
  const verification = record.verification;
  const witness = verification?.witness;
  const timing = record.timing;
  let seconds;
  let result;
  if (optimizationGoals.has(record.goal)) {
    if (record.status !== "optimum" || !witness?.valid || !Number.isFinite(witness.objective) ||
        !Number.isFinite(verification.lower_bound) ||
        Math.abs(witness.objective - verification.lower_bound) > 1e-6) return null;
    seconds = timing.proof_time_seconds ?? timing.wall_time_seconds;
    result = {label: "Verified optimum", answer: "optimum", value: witness.objective};
  } else if (record.goal === "decide_weight_threshold") {
    const limit = record.parameters?.weight_limit;
    const measuredWeight = Number.isFinite(witness?.objective) && witness.objective <= limit + 1e-6;
    const checkedThreshold = witness?.threshold_satisfied === true && verification?.threshold === limit;
    if (record.status === "sat" && witness?.valid && Number.isFinite(limit) && (measuredWeight || checkedThreshold)) {
      seconds = timing.time_to_first_solution_seconds ?? timing.wall_time_seconds;
      result = {label: "Verified feasible trail", answer: "sat"};
    }
    if (record.status === "unsat" && verification?.solver_status === "infeasible") {
      seconds = timing.proof_time_seconds ?? timing.wall_time_seconds;
      result = {label: "Solver reported infeasible", answer: "unsat"};
    }
  } else if (record.execution.runner === "docker") {
    const output = record.solver_output;
    seconds = timing.wall_time_seconds;
    if (record.goal === "find_one_trail" && record.status === "sat" && output?.status === "SATISFIABLE") {
      result = {label: "Reported trail", answer: "sat"};
    }
    if (record.goal === "enumerate_trails" && Number.isFinite(timing.enumeration_time_seconds)) {
      const count = output?.enumerated_trails;
      const fixedWeight = output?.fixed_weight;
      const validCount = Number.isSafeInteger(count) && count >= 0 && fixedWeight === record.parameters?.weight;
      const returned = record.status === "sat" && count > 0 && output.first_solution?.status === "SATISFIABLE";
      if (validCount && (returned || (record.status === "unsat" && count === 0))) {
        result = {label: "Enumeration returned", answer: "count", value: count};
      }
    }
  }
  if (!result || !Number.isFinite(seconds) || seconds < 0) return null;
  return {...result, seconds: Math.max(0.001, seconds)};
}

function resultSeconds(record) {
  return conclusiveResult(record)?.seconds ?? Infinity;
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
  return median(records.map(resultSeconds));
}

function comparisonPanel(records) {
  const solvers = solverGroups(records);
  const cases = caseGroups(records);
  const matched = [];
  for (const rows of cases.values()) {
    const bySolver = solverGroups(rows);
    if (bySolver.size !== solvers.size || solvers.size < 2) continue;
    const repeats = [...bySolver.values()].map(trials => trials.map(row => row.execution.repeat ?? 0));
    if (repeats.some(ids => new Set(ids).size !== ids.length)) continue;
    if (new Set(repeats.map(ids => ids.sort((a, b) => a - b).join(","))).size !== 1) continue;
    const results = rows.map(conclusiveResult);
    if (rows.some((row, i) => row.status !== "timeout" && !results[i])) continue;
    const completed = results.filter(Boolean);
    if (new Set(completed.map(result => result.answer)).size > 1) continue;
    const values = completed.map(result => result.value).filter(Number.isFinite);
    if (Math.max(...values) - Math.min(...values) > 1e-6) continue;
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
  const [name, model, version, config, parameters] = JSON.parse(key);
  const options = parameters.map(([parameter, value]) => `${parameter}=${value}`).join(", ");
  const label = config !== "default" || options ? ` · ${config}${options ? ` (${options})` : ""}` : "";
  return `${name} · ${model}${version === "Not recorded" ? "" : ` · ${version}`}${label}`;
}

function caseDetails(record) {
  const witness = record.verification?.witness;
  const bound = record.verification?.lower_bound;
  const label = `${performanceSolverLabel(performanceSolverKey(record))} · trial ${record.execution.repeat ?? 1}`;
  const result = conclusiveResult(record);
  const details = [result?.label ?? readableCategory(record.status)];
  if (result) details.push(fmtSeconds(result.seconds));
  if (result?.answer === "count") details.push(`${result.value} reported trails`);
  if (record.status === "timeout" && Number.isFinite(performanceCap(record))) details.push(`cap ${performanceCap(record)} s`);
  if (witness?.valid && Number.isFinite(witness.objective)) details.push(`objective ${witness.objective}`);
  if (Number.isFinite(bound)) details.push(`bound ${bound}`);
  const resources = record.resources ?? {};
  if (Number.isFinite(resources.process_peak_rss_kib)) {
    details.push(`process peak RSS ${fmtRSS(resources.process_peak_rss_kib)}`);
  }
  if (Number.isFinite(resources.portfolio_sampled_peak_rss_kib)) {
    details.push(`sampled portfolio peak RSS ${fmtRSS(resources.portfolio_sampled_peak_rss_kib)}`);
  }
  return `${label} · ${details.join(" · ")}`;
}

function renderPerformanceCase(container, rows) {
  const first = rows[0];
  const settings = [`CLAASP ${claaspVersion(first)}`, cpuArchitecture(first), first.execution.machine?.platform,
    cipherParameters(first)].filter(Boolean).join(" · ");
  const bySolver = solverGroups(rows);
  const sorted = [...bySolver.entries()].sort((a,b) =>
    profileMedian(a[1]) - profileMedian(b[1]) || performanceSolverLabel(a[0]).localeCompare(performanceSolverLabel(b[0])));
  const complete = rows.map(resultSeconds).filter(Number.isFinite);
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
  const statusLegend = "Dots show completed results, squares show timeouts at the cap, and ticks show finite trial medians. Select a mark for its result.";
  container.innerHTML = `<p class="profile-note">${escapeHtml(settings)}</p><p class="profile-note">${statusLegend}</p><div class="profile-plot">
    <div class="case-series"><span class="case-axis-label">${escapeHtml(dashboardTasks[first.goal].timeLabel)} · ${log ? "log scale" : "seconds"}</span><div class="case-track case-axis">
      ${ticks.map(t => `<span class="case-tick" style="left:${position(t)}%">${escapeHtml(Number(t.toPrecision(3)) + " s")}</span>`).join("")}</div></div>
    ${sorted.map(([key, trials]) => {
      const medianTime = profileMedian(trials);
      const count = trials.filter(row => Number.isFinite(resultSeconds(row))).length;
      const marks = trials.map((row, index) => {
        const time = resultSeconds(row);
        const kind = Number.isFinite(time) ? "proof" : row.status === "timeout" && Number.isFinite(performanceCap(row)) ? "timeout" : "other";
        if (kind === "other") return "";
        const value = kind === "proof" ? time : performanceCap(row);
        const description = escapeHtml(caseDetails(row));
        const vertical = 8 + 28 * ((index + 0.5) / trials.length);
        return `<button type="button" class="case-mark" data-kind="${kind}" data-detail="${description}" aria-label="${description}" title="${description}" style="left:${position(value)}%;top:${vertical}px"></button>`;
      }).join("");
      const otherStatuses = [...new Set(trials.filter(row => row.status !== "timeout" && !conclusiveResult(row))
        .map(row => `unranked ${readableCategory(row.status).toLowerCase()}`))];
      return `<div class="case-series"><span class="case-title">${escapeHtml(performanceSolverLabel(key))}
        <small>${count}/${trials.length} complete${Number.isFinite(medianTime) ? ` · median ${fmtSeconds(medianTime)}` : ""}
        ${otherStatuses.length ? ` · ${escapeHtml(otherStatuses.join(", "))}` : ""}</small></span>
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
  container.innerHTML = `<svg class="profile-chart" viewBox="0 0 ${width} 229" role="img" aria-label="Performance profiles showing the share of matched cases completed within a factor of the fastest solver">${marks}</svg>`;
}

function renderPerformanceAcross(container, {matched, total, profiles}) {
  if (!matched.length) {
    container.innerHTML = `<p class="profile-note">No matched comparison across ${total} case settings. Try a narrower campaign or different solvers.</p>`;
    return;
  }
  const leaders = profiles.filter(p => compareProfileScores(p, profiles[0]) === 0);
  const lead = profiles[0].coverage ? `<strong>${escapeHtml(leaders.map(p=>performanceSolverLabel(p.key)).join(", "))}</strong>${leaders.length === 1 ? " leads" : " tie for the lead"} by completion, then share within 2×, then fastest share.` : "No solver has a finite trial median on a matched case.";
  container.innerHTML = `<p class="profile-note">${lead} <strong>${matched.length}</strong> of ${total} case settings matched.</p>
    <div class="profile-plot"><div id="profile-chart-holder"></div></div>
    <p class="profile-note">Equal weight per primitive family, primitive, and instance within that hierarchy. A case needs matching trial IDs for every solver in the panel. Contradictory answers, incompatible counts, and errors are excluded. Timeouts count as unfinished. A case time is the trial median, with unfinished trials treated as infinite. Zero-second readings use a 1 ms floor.</p>
    <div class="profile-legend" aria-label="Show or hide profile lines">${profiles.map((p,index) =>
      `<label><input type="checkbox" data-profile-index="${index}" ${profileState.hidden.has(p.key) ? "" : "checked"}><svg class="profile-key" width="18" height="8" aria-hidden="true"><path d="M0 4H18" stroke="${profileColors[index % profileColors.length]}" stroke-width="3" stroke-dasharray="${profileDashes[index % profileDashes.length]}"/></svg>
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
  const taskSelect = document.getElementById("profile-task");
  for (const [goal, task] of Object.entries(dashboardTasks)) taskSelect.add(new Option(task.label, goal));
  taskSelect.addEventListener("change", () => {
    profileState.task = taskSelect.value;
    renderDashboard(profileState.records);
  });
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

function profileSelect(container, label) {
  const field = document.createElement("label");
  const select = document.createElement("select");
  field.textContent = label;
  field.append(select);
  container.append(field);
  return select;
}

function matchedPanels(records) {
  const full = comparisonPanel(records);
  const choices = [{key: "", label: "All filtered solvers", data: full}];
  const rosters = new Map();
  for (const rows of caseGroups(records).values()) {
    const keys = [...solverGroups(rows).keys()].sort();
    if (keys.length < 2 || keys.length === full.profiles.length) continue;
    rosters.set(JSON.stringify(keys), new Set(keys));
  }
  const alternatives = [];
  for (const [key, roster] of rosters) {
    const data = comparisonPanel(records.filter(row => roster.has(performanceSolverKey(row))));
    if (!data.matched.length) continue;
    const names = [...roster].map(entry => {
      const [solver, , , config] = JSON.parse(entry);
      return config === "default" ? solver : `${solver} (${config})`;
    }).join(", ");
    alternatives.push({key, label: `${data.matched.length} matched · ${names}`, data});
  }
  alternatives.sort((a, b) => b.data.matched.length - a.data.matched.length ||
    b.data.profiles.length - a.data.profiles.length || a.label.localeCompare(b.label));
  return choices.concat(alternatives);
}

function renderDashboard(records) {
  profileState.records = records;
  const goal = profileState.task;
  const task = dashboardTasks[goal];
  const eligible = records.filter(row => row.goal === goal && row.execution.runner !== "synthetic");
  const controls = document.getElementById("profile-controls");
  const content = document.getElementById("profile-content");
  document.getElementById("profile-explanation").textContent =
    `${task.metric}. Use the filters above to select benchmark settings and solvers. The Dashboard uses its own task selector and keeps all outcomes and durations.`;
  controls.replaceChildren();
  for (const view of ["case", "across"]) {
    document.getElementById(`profile-${view}-tab`).setAttribute("aria-pressed", String(profileState.view === view));
  }
  if (!eligible.length) {
    const archived = goal === "minimize_trail_weight" && records.some(row => row.goal === "prove_bound");
    content.innerHTML = `<p class="profile-note">${archived
      ? "Archived lowest-weight runs are available in Full Database. Returned trails in that archive have SAT status and lack the verified optimum records used here."
      : "No runs for this task match these filters."}</p>`;
    return;
  }
  if (profileState.view === "case") {
    const select = profileSelect(controls, "Benchmark case");
    const cases = caseGroups(eligible);
    const options = [...cases].sort((a,b) => performanceCaseLabel(a[1]).localeCompare(performanceCaseLabel(b[1]), undefined, {numeric:true}));
    options.forEach(([key, rows]) => select.add(new Option(performanceCaseLabel(rows), key)));
    if (!cases.has(profileState.caseKey)) {
      const preferred = options.find(([, rows]) => campaign(rows[0]) === "maxsat_primary" &&
                              rows[0].provenance?.source_case === "speck-07");
      const firstComplete = options.find(([, rows]) => rows.some(row => conclusiveResult(row)));
      profileState.caseKey = (preferred ?? firstComplete ?? options[0])[0];
    }
    select.value = profileState.caseKey;
    select.addEventListener("change", () => {
      profileState.caseKey = select.value;
      renderPerformanceCase(content, cases.get(select.value));
    });
    renderPerformanceCase(content, cases.get(select.value));
    return;
  }
  const select = profileSelect(controls, "Comparison scope");
  const campaigns = [...new Set(eligible.map(campaign))].sort();
  const options = new Map([["all_campaigns", "All selected campaigns"]]);
  const maxsat = new Set(["maxsat_primary", "maxsat_overnight"]);
  if (campaigns.some(name => maxsat.has(name))) {
    options.set("matched_maxsat", "Matched MaxSAT and Innovium campaigns");
  }
  campaigns.forEach(name => options.set(name, readableCategory(name)));
  options.forEach((label, key) => select.add(new Option(label, key)));
  const preferred = profileState.scopes.get(goal) ?? task.scope;
  select.value = options.has(preferred) ? preferred : "all_campaigns";
  const panelSelect = profileSelect(controls, "Solver panel");
  const update = () => {
    const scope = select.value;
    const scoped = eligible.filter(row => scope === "all_campaigns" ||
      (scope === "matched_maxsat" ? maxsat.has(campaign(row)) : campaign(row) === scope));
    const choices = matchedPanels(scoped);
    panelSelect.replaceChildren(...choices.map(choice => new Option(choice.label, choice.key)));
    panelSelect.disabled = choices.length === 1;
    const stateKey = JSON.stringify([goal, scope]);
    const previous = choices.find(choice => choice.key === profileState.panels.get(stateKey));
    const chosen = previous ?? (choices[0].data.matched.length ? choices[0] : choices[1] ?? choices[0]);
    panelSelect.value = chosen.key;
    panelSelect.onchange = () => {
      profileState.panels.set(stateKey, panelSelect.value);
      renderPerformanceAcross(content, choices.find(choice => choice.key === panelSelect.value).data);
    };
    renderPerformanceAcross(content, chosen.data);
  };
  select.addEventListener("change", () => {
    profileState.scopes.set(goal, select.value);
    update();
  });
  update();
}

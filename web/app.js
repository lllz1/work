const elements = Object.fromEntries(Array.from(document.querySelectorAll("[id]"), element => [element.id, element]));
const statusLabels = { feasible: "可执行", pending: "待补证", blocked: "未通过" };
const checkLabels = { pass: "通过", fail: "未通过", unknown: "待确认" };
const changeSources = { local: "本地规则", agentarts: "AgentArts 工作流", csv: "CSV 导入", scenario: "推演确认依据" };
const operators = { gte: "≥", lt: "<", eq: "=", lte: "≤" };
let state;
let busy = false;
let changeDraft = null;
let importDraft = null;
let scenarioRevision;
let scenarioDraft = null;
let executionRevision = null;
let blockerTaskId = null;
let blockerIsUpdate = false;
const executionLabels = { ready: "现在可做", waiting: "等待前置", queued: "同组排队", done: "已完成" };

function node(tag, className = "", ...children) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  element.append(...children);
  return element;
}

function empty(text) {
  return node("p", "empty", text);
}

function factValue(key, value) {
  if (value === null) return "待确认";
  if (typeof value === "boolean") return value ? "是" : "否";
  return `${value} ${state.catalog[key].unit}`.trim();
}

function linkTo(target, text) {
  const link = node("a", "", text);
  link.href = `#${target}`;
  return link;
}

function focusHeading(id) {
  const heading = elements[id];
  heading.focus({ preventScroll: true });
  heading.scrollIntoView({ block: "start" });
}

function announce(text, error = false) {
  elements.status.textContent = text;
  elements.status.classList.toggle("error", error);
  elements.status.hidden = !text;
}

async function copyText(text, message) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const area = node("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.append(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
  announce(message);
}

function openBlocker(task) {
  blockerTaskId = task.id;
  blockerIsUpdate = Boolean(task.blocker);
  elements["blocker-title"].textContent = task.blocker ? "更新任务阻塞" : "登记任务阻塞";
  elements["blocker-task"].textContent = task.owner + " · " + task.title;
  elements["blocker-note"].value = task.blocker?.note || "";
  elements["blocker-submit"].textContent = task.blocker ? "更新阻塞" : "登记阻塞";
  if (!elements["blocker-dialog"].open) elements["blocker-dialog"].showModal();
  elements["blocker-note"].focus();
  renderControls();
}

function closeBlocker() {
  blockerTaskId = null;
  blockerIsUpdate = false;
  elements["blocker-note"].value = "";
  if (elements["blocker-dialog"].open) elements["blocker-dialog"].close();
  renderControls();
}

elements["blocker-form"].addEventListener("submit", event => {
  event.preventDefault();
  const note = elements["blocker-note"].value.trim();
  if (!blockerTaskId || !note || busy) return;
  mutate("/api/tasks/blocker", { task_id: blockerTaskId, blocked: true, note },
    blockerIsUpdate ? "任务阻塞已更新。" : "任务阻塞已登记。", closeBlocker);
});
elements["blocker-note"].addEventListener("input", renderControls);
elements["blocker-cancel"].addEventListener("click", closeBlocker);
elements["blocker-close"].addEventListener("click", closeBlocker);
elements["blocker-dialog"].addEventListener("click", event => {
  if (event.target === elements["blocker-dialog"]) closeBlocker();
});
elements["blocker-dialog"].addEventListener("close", () => {
  blockerTaskId = null;
  blockerIsUpdate = false;
  renderControls();
});

async function refreshOnConflict(error) {
  if (error.status === 409) {
    try {
      state = await request("/api/state");
      render();
    } catch {
      // Keep the last loaded view when the server is temporarily unavailable.
    }
  }
}

async function request(path, body, revision = state?.revision) {
  const options = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...body, revision }),
  };
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) {
    const error = new Error(result.error || "操作失败。");
    error.status = response.status;
    error.workflowRun = result.workflow_run;
    throw error;
  }
  return result;
}

async function mutate(path, body, successMessage, after, revision = state?.revision) {
  if (!state || busy) return;
  busy = true;
  renderControls();
  const applyingChange = path === "/api/changes/apply";
  if (applyingChange) changeFeedback("正在保存已确认的变更…");
  else announce("正在保存…");
  try {
    state = await request(path, body, revision);
    announce(successMessage);
    if (after) after();
  } catch (error) {
    await refreshOnConflict(error);
    if (applyingChange) {
      announce("");
      if (error.status === 409) clearChangeReview();
      changeFeedback(error.status === 409 ? "预览已失效，请重新分析现场消息。" : error.message, true);
      elements["change-feedback"].scrollIntoView({ block: "nearest" });
    } else {
      announce(error.message, true);
      elements.status.scrollIntoView({ block: "nearest" });
    }
  } finally {
    busy = false;
    render();
  }
}

function renderControls() {
  elements["analyze-button"].disabled = busy || !state || !elements.message.value.trim();
  elements.message.readOnly = busy;
  elements["confirm-change"].disabled = busy || !changeDraft;
  elements["cancel-change"].disabled = busy;
  elements.reset.disabled = busy || !state;
  elements["facts-file"].disabled = busy || !state;
  elements["import-apply"].disabled = busy || !importDraft;
  elements["scenario-fields"].disabled = busy || !state;
  elements["scenario-preview"].disabled = busy || !state || !Object.keys(scenarioUpdates()).length;
  elements["scenario-note"].disabled = busy;
  elements["scenario-apply"].disabled = busy || !scenarioDraft || !elements["scenario-note"].value.trim();
  elements["copy-digest"].disabled = !state?.digest;
  elements["blocker-note"].disabled = busy;
  elements["blocker-submit"].disabled = busy || !blockerTaskId || !elements["blocker-note"].value.trim();
  for (const control of document.querySelectorAll("[data-mutation]")) {
    control.disabled = busy || control.dataset.locked === "true";
  }
}

function workflowRunLabel(run) {
  const details = [];
  if (run?.execution_id) details.push(`运行编号 ${run.execution_id}`);
  if (Number.isInteger(run?.duration_ms)) details.push(`云端耗时 ${run.duration_ms} 毫秒`);
  return details.join(" · ");
}

function changeFeedback(message, error = false, run) {
  const feedback = elements["change-feedback"];
  feedback.textContent = message;
  const details = workflowRunLabel(run);
  if (details) feedback.append(node("span", "workflow-reference", details));
  feedback.classList.toggle("error", error);
  feedback.hidden = !message;
}

function clearChangeReview() {
  changeDraft = null;
  elements["change-review"].hidden = true;
  changeFeedback("");
}

function renderChangeReview(preview) {
  elements["change-review-source"].textContent = changeSources[preview.source];
  const run = elements["change-review-run"];
  run.textContent = workflowRunLabel(preview.workflow_run);
  run.hidden = !run.textContent;
  const facts = Object.entries(preview.updates).map(([key, value]) => {
    const detail = node("dd", "", node("div", "review-values", node("span", "", factValue(key, preview.before[key])),
      node("span", "", " → "), node("strong", "", factValue(key, value))));
    const quote = preview.quotes?.[key];
    if (quote) detail.append(node("small", "change-quote", `原文「${quote}」`));
    return node("div", "change-review-row", node("dt", "", state.catalog[key].label), detail);
  });
  elements["change-review-facts"].replaceChildren(...facts);

  const affected = preview.affected_tasks || [];
  const affectedTitles = Object.fromEntries(affected.map(task => [task.id, task.title]));
  const impacts = affected.map(task => node("li", "review-item",
    node("div", "review-item-head", node("strong", "", task.title), node("span", "review-owner", task.owner)),
    node("p", "", impactReasons(task, affectedTitles))));
  elements["change-review-impact-count"].textContent = `${preview.affected_count} 项`;
  const baseline = preview.impact_baseline || preview.archive_title || state.impact_baseline;
  elements["change-review-baseline"].textContent = `对比「${baseline}」`;
  const noTasks = preview.affected_count ? "确认后可查看任务明细。" : "相对基准没有受影响的任务。";
  elements["change-review-impacts"].replaceChildren(
    impacts.length ? node("ul", "review-list", ...impacts) : empty(noTasks)
  );

  const plans = preview.feasible_plans.map(plan => {
    const margin = Number.isInteger(plan.slack_hours) ? ` · ${marginLabel(plan.slack_hours)}` : "";
    const row = node("li", "review-item", node("strong", "", plan.title),
      node("p", "review-estimate", `准备 ${plan.hours} 小时${margin}`));
    if (plan.reusable_tasks?.length) {
      row.append(node("p", "review-reuse", `可沿用「${plan.reusable_tasks.join("」「")}」`));
    }
    return row;
  });
  elements["change-review-plan-count"].textContent = `${plans.length} 个`;
  elements["change-review-plans"].replaceChildren(
    plans.length ? node("ul", "review-list", ...plans) : empty("这组条件下还没有可执行方案。")
  );
  elements["change-review-archive"].textContent = preview.archive_title
    ? `应用后会归档「${preview.archive_title}」及其进度。` : "";
  elements["change-review-archive"].hidden = !preview.archive_title;
  elements["change-review"].hidden = false;
  focusHeading("change-review-title");
}

function clearImport() {
  importDraft = null;
  elements["facts-file"].value = "";
  elements["import-apply"].hidden = true;
  elements["import-preview"].replaceChildren();
}

elements["facts-file"].addEventListener("change", async () => {
  const file = elements["facts-file"].files[0];
  clearImport();
  if (!file || busy || !state) return;
  busy = true;
  renderControls();
  try {
    if (file.size > 32768) throw new Error("CSV 文件最多支持 32 KB。");
    const decoder = new TextDecoder("utf-8", { fatal: true });
    let content;
    try {
      content = decoder.decode(await file.arrayBuffer());
    } catch {
      throw new Error("无法读取 UTF-8 CSV。请在 Excel 中另存为 CSV UTF-8。");
    }
    const payload = { filename: file.name, content };
    const preview = await request("/api/import/preview", payload);
    const changed = preview.rows.filter(row => row.value !== row.before);
    const lines = preview.rows.map(row => {
      const label = state.catalog[row.key].label;
      const values = row.value === row.before ? "与当前一致" : factValue(row.key, row.before) + " → " + factValue(row.key, row.value);
      return node("li", "", label + " · " + values, node("small", "", "第 " + row.line + " 行 · " + row.note));
    });
    elements["import-preview"].replaceChildren(node("strong", "", file.name + " · " + changed.length + " 项变化"), node("ul", "", ...lines));
    if (changed.length) {
      importDraft = { payload, revision: preview.revision };
      elements["import-apply"].hidden = false;
    }
  } catch (error) {
    await refreshOnConflict(error);
    elements["import-preview"].replaceChildren(node("p", "import-error", error.message));
  } finally {
    busy = false;
    renderControls();
  }
});

elements["import-apply"].addEventListener("click", () => {
  if (importDraft) mutate("/api/import", importDraft.payload, "项目资料已导入，方案已重新计算。", clearImport, importDraft.revision);
});

function scenarioUpdates() {
  const updates = {};
  for (const input of elements["scenario-inputs"].querySelectorAll("[name]")) {
    const value = input.type === "number" ? input.valueAsNumber : JSON.parse(input.value);
    if (value !== state.facts[input.name]) updates[input.name] = value;
  }
  return updates;
}

function clearScenario(message) {
  scenarioDraft = null;
  elements["scenario-note"].value = "";
  elements["scenario-apply-form"].hidden = true;
  elements["scenario-result"].replaceChildren(empty(message));
}

function renderScenarioInputs() {
  if (scenarioRevision === state.revision) return;
  const wasEditing = scenarioRevision !== undefined && elements["scenario-form"].dataset.edited === "true";
  clearScenario(wasEditing ? "项目已更新，已载入最新条件。可在此基础上重新推演。" : "修改条件即可试算。推演期间，团队可以继续使用当前执行清单。");
  elements["scenario-form"].dataset.edited = "false";
  const labels = Object.entries(state.catalog).map(([key, fact]) => {
    let input;
    if (fact.unit) {
      input = node("input");
      input.type = "number";
      input.min = 0;
      input.max = 1000000;
      input.required = true;
      input.value = state.facts[key];
    } else {
      input = node("select");
      for (const value of [null, true, false]) {
        const option = node("option", "", factValue(key, value));
        option.value = JSON.stringify(value);
        input.append(option);
      }
      input.value = JSON.stringify(state.facts[key]);
    }
    input.name = key;
    return node("label", "", fact.label + (fact.unit ? "（" + fact.unit + "）" : ""), input);
  });
  elements["scenario-inputs"].replaceChildren(...labels);
  scenarioRevision = state.revision;
}

function marginLabel(hours) {
  return hours < 0 ? "超时 " + -hours + " 小时" : hours > 0 ? "富余 " + hours + " 小时" : "刚好到期";
}

function renderForecast(forecast) {
  const before = new Map(state.plans.map(plan => [plan.id, plan]));
  const after = new Map(forecast.plans.map(plan => [plan.id, plan]));
  const rows = [...new Set([...after.keys(), ...before.keys()])].map(key => {
    const old = before.get(key);
    const next = after.get(key);
    const previous = old ? statusLabels[old.status] : "未列入";
    const status = next ? node("span", "badge " + next.status, statusLabels[next.status]) : "不再适用";
    const decision = node("td", "", status);
    if (next) {
      const issues = next.checks.filter(check => check.status !== "pass");
      if (issues.length) decision.append(node("details", "", node("summary", "", issues.length + " 项限制"),
        node("ul", "checks", ...issues.map(check => node("li", check.status, describeCheck(check))))));
    }
    const estimate = next ? next.hours + " 小时" : "—";
    const timing = node("td", "", estimate);
    if (next && old && next.hours !== old.hours) timing.append(node("small", "", "原估算 " + old.hours + " 小时"));
    const margin = node("td", "", next ? marginLabel(next.slack_hours) : "—");
    if (next && old && next.slack_hours !== old.slack_hours) margin.append(node("small", "", "原为" + marginLabel(old.slack_hours)));
    return node("tr", "", node("td", "", (next || old).title), node("td", "", previous), decision, timing, margin);
  });
  const headings = ["方案", "当前", "推演后", "预计准备", "距截止余量"];
  const changes = Object.entries(forecast.updates).map(([key, value]) =>
    state.catalog[key].label + " " + factValue(key, state.facts[key]) + " → " + factValue(key, value));
  const viable = forecast.plans.filter(plan => plan.status === "feasible").length;
  const result = elements["scenario-result"];
  result.replaceChildren(node("h3", "", "推演结果 · " + viable + " 个方案可执行"),
    node("p", "muted", changes.join("，")),
    node("div", "table-wrap", node("table", "", node("thead", "", node("tr", "", ...headings.map(label => node("th", "", label)))),
      node("tbody", "", ...rows))));
  const tasks = forecast.affected.map(task => node("li", "", task.title + " · " + task.owner));
  result.append(node("details", "", node("summary", "", "相对「" + forecast.impact_baseline + "」有 " + tasks.length + " 项任务受影响"),
    node("ul", "checks", ...tasks)));
  if (state.active_plan) {
    result.append(node("p", "muted", "正式录入后将归档「" + state.active_plan.title + "」及其进度，再次定案时会检查可沿用的任务。"));
  }
  elements["scenario-apply-form"].hidden = false;
}

elements["scenario-form"].addEventListener("input", () => {
  elements["scenario-form"].dataset.edited = "true";
  clearScenario("点击「比较推演结果」查看这组条件下的可行方案。");
  renderControls();
});
elements["scenario-note"].addEventListener("input", renderControls);
elements["scenario-form"].addEventListener("submit", async event => {
  event.preventDefault();
  if (!state || busy) return;
  const updates = scenarioUpdates();
  busy = true;
  clearScenario("正在计算推演结果…");
  renderControls();
  try {
    const forecast = await request("/api/scenario/preview", { updates }, scenarioRevision);
    scenarioDraft = { revision: forecast.revision, updates: forecast.updates };
    renderForecast(forecast);
  } catch (error) {
    await refreshOnConflict(error);
    clearScenario(error.message);
  } finally {
    busy = false;
    renderControls();
  }
});
elements["scenario-apply-form"].addEventListener("submit", event => {
  event.preventDefault();
  if (scenarioDraft) {
    const body = { updates: scenarioDraft.updates, note: elements["scenario-note"].value };
    mutate("/api/scenario/apply", body, "推演条件及确认依据已录入，方案已重新计算。",
      () => { elements["scenario-form"].dataset.edited = "false"; }, scenarioDraft.revision);
  }
});

function renderHero() {
  elements["project-title"].textContent = state.title;
  elements["project-description"].textContent = state.description;
  elements.mode.textContent = state.mode === "agentarts" ? "AgentArts 已配置" : "本地样例模式";
  elements.mode.hidden = false;
  elements.version.textContent = state.version || "";
  const active = state.active_plan;
  elements["hero-progress"].hidden = !active;
  if (active) {
    elements["hero-active-plan"].textContent = active.title + " →";
    elements["hero-plan-progress"].textContent = `完成 ${state.execution.completed_count}/${active.tasks.length} 项`;
  }
  const keys = ["attendees", "room_capacity", "host_slots", "deadline_hours"];
  elements.metrics.replaceChildren(...keys.map(key => {
    const fact = state.catalog[key];
    const value = state.facts[key];
    const number = node("strong", "metric-value", String(value), node("small", "", fact.unit));
    number.classList.toggle("changed", fact.value !== value);
    return node("div", "metric", node("span", "metric-label", fact.label), number);
  }));
}

function renderSamples() {
  elements.samples.replaceChildren(...state.samples.map(sample => {
    const button = node("button", "sample", sample.label);
    button.type = "button";
    button.dataset.mutation = "sample";
    button.addEventListener("click", () => {
      elements.message.value = sample.text;
      clearChangeReview();
      renderControls();
      elements.message.focus();
    });
    return button;
  }));
}

function impactReasons(task, affectedTitles) {
  const fields = task.fields.map(key => state.catalog[key].label).join("、");
  const upstream = task.upstream.map(key => affectedTitles[key]).join("、");
  return [fields && `${fields}发生变化`, upstream && `依赖「${upstream}」`].filter(Boolean).join("，");
}

function renderImpacts() {
  elements["impact-count"].textContent = `基于${state.impact_baseline} · ${state.affected.length} 项受影响`;
  const affectedTitles = Object.fromEntries(state.affected.map(task => [task.id, task.title]));
  const items = state.affected.map(task => {
    const refs = [linkTo(`source-${task.source}`, state.sources[task.source].label)];
    for (const id of task.changes) {
      const index = state.history.findIndex(change => change.id === id);
      refs.push(linkTo(id, `变更 ${index + 1}`));
    }
    return node("article", "impact",
      node("div", "impact-heading", node("h3", "", task.title), node("span", "", task.owner)),
      node("p", "", impactReasons(task, affectedTitles)), node("div", "evidence-links", ...refs));
  });
  elements.impacts.replaceChildren(...(items.length ? items : [empty("录入变更后，这里会列出受影响的任务和证据。") ]));
}

function describeCheck(check) {
  if (check.status === "unknown") {
    return `${checkLabels.unknown} · ${check.fields.map(key => state.catalog[key].label).join("、")}`;
  }
  const label = checkLabels[check.status];
  if (typeof check.left === "boolean") return `${label} · ${check.label}`;
  return `${label} · ${check.label}（${check.left} ${operators[check.operator]} ${check.right}）`;
}

function planCard(plan) {
  const head = node("div", "plan-header", node("h3", "", plan.title), node("span", `badge ${plan.status}`, statusLabels[plan.status]));
  const checks = node("ul", "checks", ...plan.checks.map(check => node("li", check.status, describeCheck(check))));
  const details = node("details", "", node("summary", "", "查看约束检查"), checks);
  const meta = node("div", "plan-meta", node("span", "muted", `准备 ${plan.hours} 小时 · ${marginLabel(plan.slack_hours)}`));
  if (plan.status === "feasible" && !state.active_plan) {
    const approve = node("button", "outline", "采用方案");
    approve.type = "button";
    approve.setAttribute("aria-label", `采用方案：${plan.title}`);
    approve.dataset.mutation = "approve";
    approve.addEventListener("click", () => mutate("/api/approval", { plan_id: plan.id }, `已采用「${plan.title}」，执行清单已生成。`));
    meta.append(approve);
  }
  if (plan.id === state.active_plan?.id) {
    const finished = state.execution.completed_count === state.active_plan.tasks.length;
    meta.append(node("span", "badge feasible", finished ? "已完成" : "执行中"));
  }
  const exception = plan.checks.find(check => check.status === "fail") || plan.checks.find(check => check.status === "unknown");
  const card = node("article", `plan ${plan.status}`, head, node("p", "", plan.approach));
  const carried = plan.tasks.filter(task => task.carried_from).length;
  if (carried) card.append(node("p", "", "可沿用 " + carried + " 项已完成工作，已从估算用时中扣除。"));
  if (exception) card.append(node("p", "muted", describeCheck(exception)));
  const missing = plan.checks.find(check => check.status === "unknown");
  if (missing) {
    const tryField = node("button", "outline", "推演待确认条件");
    tryField.type = "button";
    tryField.dataset.mutation = "scenario";
    tryField.addEventListener("click", () => {
      elements.scenario.open = true;
      elements["scenario-form"].elements.namedItem(missing.fields[0]).focus();
    });
    details.append(tryField);
  }
  card.append(meta, details);
  return card;
}

function renderPlans() {
  const viable = state.plans.filter(plan => plan.status === "feasible").length;
  elements["plan-count"].textContent = state.history.length ? `${viable} 个可执行` : "等待变更";
  const cards = state.history.length ? state.plans.map(planCard) : [empty("选择一条样例或输入现场消息，比较方案是否满足当前条件。")];
  elements.plans.replaceChildren(...cards);
}

function renderTimeline() {
  const panel = elements.timeline;
  const timeline = state.execution?.timeline;
  if (!timeline || !timeline.lanes.some(lane => lane.tasks.length)) {
    panel.hidden = true;
    panel.replaceChildren();
    return;
  }
  const span = timeline.span_hours;
  const step = [1, 2, 3, 4, 6, 8, 12, 24].find(value => span / value <= 6) || Math.ceil(span / 6);
  const ticks = [];
  for (let hour = 0; hour <= span; hour += step) ticks.push(hour);
  if (ticks[ticks.length - 1] !== span) ticks.push(span);
  const axis = node("div", "timeline-row timeline-axis",
    node("span", "lane-name", ""),
    node("div", "lane-track", ...ticks.map(hour => {
      const tick = node("span", "tick", hour + "h");
      tick.style.left = (hour / span * 100) + "%";
      return tick;
    })));
  const lanes = timeline.lanes.map(lane => {
    const track = node("div", "lane-track");
    for (const task of lane.tasks) {
      const bar = node("div", "bar" + (task.critical ? " critical" : "") + (task.blocked ? " blocked" : ""),
        node("span", "", task.title));
      bar.style.left = (task.start / span * 100) + "%";
      bar.style.width = ((task.finish - task.start) / span * 100) + "%";
      bar.title = `${task.title} · 第 ${task.start}–${task.finish} 小时${task.critical ? " · 关键任务" : ""}`
        + (task.blocked ? " · 已阻塞" : "");
      track.append(bar);
    }
    if (!lane.tasks.length) track.append(node("span", "lane-idle", "无剩余任务"));
    const name = node("span", "lane-name", lane.owner);
    if (lane.completed.length) name.append(node("small", "", "已完成 " + lane.completed.length + " 项"));
    return node("div", "timeline-row", name, track);
  });
  const hasBlocked = timeline.lanes.some(lane => lane.tasks.some(task => task.blocked));
  const legend = [node("span", "swatch"), "可调整", node("span", "swatch critical"), "关键任务"];
  if (hasBlocked) legend.push(node("span", "swatch blocked"), "阻塞");
  panel.replaceChildren(
    node("div", "timeline-head", node("h3", "", "排程时间线"),
      node("div", "timeline-legend", ...legend)),
    node("div", "timeline-scroll", node("div", "timeline", axis, ...lanes)));
  panel.hidden = false;
}

function renderTeamBoard() {
  const panel = elements["team-board"];
  const plan = state.active_plan;
  const board = state.execution;
  if (!plan || !board) {
    panel.hidden = true;
    panel.replaceChildren();
    return;
  }
  const selected = elements["task-owner"].value;
  const owners = [...new Set(plan.tasks.map(task => task.owner))];
  const cards = owners.map(ownerName => {
    const tasks = plan.tasks.filter(task => task.owner === ownerName);
    const done = tasks.filter(task => task.done).length;
    const open = tasks.filter(task => !task.done);
    const hours = open.reduce((total, task) => total + task.finish - task.start, 0);
    const blocked = open.filter(task => task.blocker);
    const urgent = open.filter(task => board.tasks[task.id].start_now);
    const next = open.slice().sort((left, right) =>
      board.tasks[left.id].start - board.tasks[right.id].start)[0];
    const card = node("button", "team-card" + (selected === ownerName ? " active" : ""));
    card.type = "button";
    card.dataset.mutation = "owner";
    card.disabled = busy;
    if (selected === ownerName) card.setAttribute("aria-current", "true");
    card.setAttribute("aria-label", "查看" + ownerName + "任务");
    const meter = node("span", "team-meter");
    const fill = node("span");
    fill.style.width = (tasks.length ? done / tasks.length * 100 : 100) + "%";
    meter.append(fill);
    const nextText = blocked.length ? "先解除：" + blocked[0].title
      : next ? "下一步：" + next.title : "本组任务已完成";
    const badges = [];
    if (blocked.length) badges.push(node("span", "team-badge blocked", "阻塞 " + blocked.length + " 项"));
    if (urgent.length) badges.push(node("span", "team-badge urgent", "需立即启动"));
    card.append(
      node("span", "team-head", node("strong", "", ownerName), node("span", "", done + " / " + tasks.length + " 项")),
      meter,
      node("span", "team-hours", "剩余 " + hours + " 小时"),
      node("span", "team-next", nextText),
      ...badges);
    card.addEventListener("click", () => {
      if (busy) return;
      elements["task-owner"].value = selected === ownerName ? "" : ownerName;
      elements["task-filter"].value = "";
      renderTasks();
    });
    return card;
  });
  panel.replaceChildren(
    node("div", "team-board-head", node("h3", "", "负责人工作台"), node("span", "muted", "点击卡片筛选负责人")),
    node("div", "team-cards", ...cards));
  panel.hidden = false;
}

function renderTasks() {
  const plan = state.active_plan;
  elements["execution-overview"].hidden = !plan;
  elements["export-execution"].hidden = !plan;
  elements["execution-risk"].hidden = true;
  elements["execution-risk"].textContent = "";
  elements["execution-risk"].classList.remove("urgent");
  elements["team-board"].hidden = true;
  renderTimeline();
  if (!plan) {
    executionRevision = null;
    elements["execution-count"].textContent = "";
    elements.tasks.replaceChildren(empty("确认可执行方案后生成清单，按依赖顺序标记任务进度。"));
    return;
  }
  const board = state.execution;
  const lookup = Object.fromEntries(plan.tasks.map(task => [task.id, task]));
  const owner = elements["task-owner"];
  const filter = elements["task-filter"];
  if (executionRevision !== plan.approved_at) {
    const owners = [...new Set(plan.tasks.map(task => task.owner))];
    owner.replaceChildren(...["", ...owners].map(value => {
      const option = node("option", "", value || "全部负责人");
      option.value = value;
      return option;
    }));
    owner.value = filter.value = "";
    executionRevision = plan.approved_at;
  }
  renderTeamBoard();
  elements["execution-count"].textContent = `${board.completed_count} / ${plan.tasks.length} 项已完成`;
  elements["execution-plan"].textContent = plan.title;
  elements["execution-timing"].textContent = board.completed_count === plan.tasks.length
    ? "本方案任务已全部完成。"
    : `现在可做 ${board.ready_count} 项 · 预计还需 ${board.remaining_hours} 小时完成全部准备`;
  const urgent = board.start_now || [];
  const deadlineText = board.deadline_hours == null ? ""
    : `距准备截止 ${board.deadline_hours} 小时 · 当前排程还需 ${board.remaining_hours} 小时 · `
      + (board.deadline_margin_hours < 0 ? `超时 ${-board.deadline_margin_hours} 小时` : `富余 ${board.deadline_margin_hours} 小时`);
  const urgentText = urgent.length
    ? `需立即启动：${urgent.map(id => lookup[id]?.title || id).join("、")}`
    : "";
  const blocked = plan.tasks.filter(task => !task.done && task.blocker);
  const blockedText = blocked.length
    ? `阻塞 ${blocked.length} 项：${blocked.map(task => task.title).join("、")}`
    : "";
  const riskText = [deadlineText, urgentText, blockedText].filter(Boolean).join(" · ");
  elements["execution-risk"].textContent = riskText;
  elements["execution-risk"].hidden = !riskText;
  elements["execution-risk"].classList.toggle("urgent", urgent.length > 0 || blocked.length > 0);
  const headers = ["任务", "负责人", "从现在起", "可延后", "等待事项", "任务状态"];
  const thead = node("thead", "", node("tr", "", ...headers.map(text => node("th", "", text))));
  const visible = plan.tasks.filter(task => {
    const row = board.tasks[task.id];
    const matches = filter.value === "critical" ? row.float_hours === 0
      : filter.value === "urgent" ? row.start_now
      : filter.value === "blocked" ? row.blocked
      : !filter.value || row.status === filter.value;
    return matches && (!owner.value || task.owner === owner.value);
  });
  const rows = visible.map(task => {
    const row = board.tasks[task.id];
    const checkbox = node("input");
    checkbox.type = "checkbox";
    checkbox.checked = task.done;
    checkbox.setAttribute("aria-label", `完成${task.title}`);
    checkbox.dataset.mutation = "task";
    checkbox.addEventListener("change", () => mutate("/api/tasks", { task_id: task.id, done: checkbox.checked }, "任务状态已更新。"));
    const waits = row.waiting_for.map(id => lookup[id].title);
    if (row.owner_after && !row.waiting_for.includes(row.owner_after)) waits.push("同组先做「" + lookup[row.owner_after].title + "」");
    const completedFollowers = plan.tasks.filter(other => other.done && other.dependencies.includes(task.id));
    const blocked = Boolean(task.blocker) && !task.done;
    const locked = task.done ? completedFollowers.length > 0 : row.waiting_for.length > 0 || blocked;
    checkbox.dataset.locked = String(locked);
    checkbox.disabled = busy || locked;
    const status = task.carried_from ? "沿用完成" : blocked ? "已阻塞"
      : row.start_now ? "现在可做 · 立即启动" : executionLabels[row.status];
    const label = node("label", "task-status", checkbox, status);
    if (locked) {
      label.title = blocked ? "请先解除阻塞：" + task.blocker.note
        : task.done ? "撤销前请先撤销后续任务：" + completedFollowers.map(item => item.title).join("、")
        : "等待完成：" + waits.join("、");
    }
    const statusCell = node("td", "", label);
    if (blocked) {
      const edit = node("button", "text-button", "更新原因");
      edit.type = "button";
      edit.dataset.mutation = "blocker";
      edit.setAttribute("aria-label", "更新" + task.title + "的阻塞原因");
      edit.addEventListener("click", () => openBlocker(task));
      const unblock = node("button", "text-button", "解除阻塞");
      unblock.type = "button";
      unblock.dataset.mutation = "blocker";
      unblock.setAttribute("aria-label", "解除" + task.title + "的阻塞");
      unblock.title = "解除后会记录在操作记录中";
      unblock.addEventListener("click", () => {
        mutate("/api/tasks/blocker", { task_id: task.id, blocked: false },
          "任务阻塞已解除。");
      });
      statusCell.append(node("small", "blocker-note", task.blocker.note),
        node("span", "blocker-actions", edit, unblock));
    } else if (!task.done) {
      const report = node("button", "text-button", "报告阻塞");
      report.type = "button";
      report.dataset.mutation = "blocker";
      report.setAttribute("aria-label", "报告" + task.title + "的阻塞");
      report.addEventListener("click", () => openBlocker(task));
      statusCell.append(report);
    }
    const title = node("td", "", task.title);
    if (row.float_hours === 0) title.append(node("small", "critical-task", "关键任务"));
    const delay = task.done ? "—" : row.float_hours === 0 ? "不可延后" : `${row.float_hours} 小时`;
    const cells = [title, node("td", "", task.owner),
      node("td", "", task.done ? "已完成" : `${row.start}–${row.finish} 小时`),
      node("td", "", delay),
      node("td", "", waits.join("、") || "无"), statusCell];
    cells.forEach((cell, i) => cell.dataset.label = headers[i]);
    return node("tr", blocked ? "blocked-row" : "", ...cells);
  });
  elements.tasks.replaceChildren(rows.length ? node("div", "table-wrap", node("table", "execution-table", thead, node("tbody", "", ...rows)))
    : empty("当前筛选条件下没有任务。"));
}

elements["task-owner"].addEventListener("change", renderTasks);
elements["task-filter"].addEventListener("change", renderTasks);
elements["copy-digest"].addEventListener("click", () => {
  if (state?.digest) copyText(state.digest.text, "已复制执行进展摘要。");
});

function renderNotices() {
  const notices = state.notices || [];
  const panel = elements.notices;
  panel.hidden = !notices.length;
  if (!notices.length) {
    elements["notice-list"].replaceChildren();
    return;
  }
  const cards = notices.map(notice => {
    const copy = node("button", "outline", "复制");
    copy.type = "button";
    copy.setAttribute("aria-label", "复制" + notice.owner + "通知");
    copy.addEventListener("click", () => copyText(notice.text, "已复制" + notice.owner + "通知。"));
    return node("article", "notice-card" + (notice.done ? " done" : ""),
      node("div", "notice-head", node("h3", "", notice.owner), copy),
      node("pre", "notice-text", notice.text));
  });
  const all = node("button", "outline", "复制全部");
  all.type = "button";
  all.addEventListener("click", () => copyText(notices.map(notice => notice.text).join("\n\n"), "已复制全部分组通知。"));
  elements["notice-list"].replaceChildren(
    node("div", "notice-actions", node("span", "muted", "每条通知只包含本组任务和当前变更依据。"), all), ...cards);
}

function renderDigest() {
  const digest = state.digest;
  elements.digest.hidden = !digest;
  elements["digest-text"].textContent = digest ? digest.text : "";
}

function renderEvidence() {
  elements["history-count"].textContent = `${state.history.length} 条变更记录`;
  const history = state.history.map((change, index) => {
    const differences = Object.entries(change.updates).map(([key, value]) => (
      `${state.catalog[key].label}：${factValue(key, change.before[key])} → ${factValue(key, value)}`
    )).join("\n");
    const source = changeSources[change.source];
    const origin = source ? " · " + source : "";
    const item = node("article", "evidence-item", node("h3", "", `变更 ${index + 1}${origin}`), node("p", "", change.message), node("p", "", differences));
    const run = workflowRunLabel(change.workflow_run);
    if (run) item.append(node("p", "workflow-reference", run));
    for (const [key, quote] of Object.entries(change.quotes || {})) {
      item.append(node("p", "", `${state.catalog[key].label} · 原文「${quote}」`));
    }
    for (const [key, evidence] of Object.entries(change.evidence || {})) {
      item.append(node("p", "", state.catalog[key].label + " · 第 " + evidence.line + " 行 · " + evidence.note));
    }
    item.id = change.id;
    return item;
  }).reverse();
  elements.history.replaceChildren(...(history.length ? history : [empty("暂无变更记录。") ]));
  elements.sources.replaceChildren(...Object.entries(state.sources).map(([key, source]) => {
    const item = node("article", "evidence-item", node("h3", "", source.label), node("p", "", source.text));
    item.id = `source-${key}`;
    return item;
  }));
  const logActions = { done: "完成", undone: "撤销完成", block: "报告阻塞", unblock: "解除阻塞" };
  const log = (state.task_log || []).slice().reverse().map(entry => {
    const action = logActions[entry.action] || (entry.done ? "完成" : "撤销完成");
    const note = entry.note ? " · " + entry.note : "";
    return node("article", "evidence-item", node("h3", "", entry.title),
      node("p", "", `${entry.owner} · ${action}${note} · ${entry.at}`));
  });
  elements["task-log"].replaceChildren(...(log.length ? log : [empty("勾选任务后，这里会记录完成时间。") ]));
  const archives = state.previous_plans.map(plan => node("li", "", `${plan.title} · ${plan.tasks.filter(task => task.done).length} / ${plan.tasks.length} 项完成`));
  elements.archives.replaceChildren(...(archives.length ? [node("details", "", node("summary", "", `已归档方案 ${archives.length} 个`), node("ul", "checks", ...archives))] : []));
}

function render() {
  if (changeDraft && changeDraft.revision !== state.revision) {
    clearChangeReview();
    changeFeedback("项目已更新，请重新分析现场消息。");
  }
  if (importDraft && importDraft.revision !== state.revision) {
    clearImport();
    elements["import-preview"].textContent = "项目条件已更新，请重新选择文件预览。";
  }
  renderHero();
  renderScenarioInputs();
  renderSamples();
  renderImpacts();
  renderPlans();
  renderTasks();
  renderDigest();
  renderNotices();
  renderEvidence();
  renderControls();
}

elements.message.addEventListener("input", () => {
  clearChangeReview();
  renderControls();
});

elements["change-form"].addEventListener("submit", async event => {
  event.preventDefault();
  if (!state || busy) return;
  clearChangeReview();
  busy = true;
  announce("");
  changeFeedback(state.mode === "agentarts" ? "正在调用 AgentArts 分析现场消息…" : "正在分析现场消息…");
  renderControls();
  try {
    changeDraft = await request("/api/changes/preview", { message: elements.message.value });
    changeFeedback("");
    renderChangeReview(changeDraft);
  } catch (error) {
    await refreshOnConflict(error);
    changeFeedback(error.message, true, error.workflowRun);
  } finally {
    busy = false;
    renderControls();
  }
});

elements["confirm-change"].addEventListener("click", () => {
  if (!changeDraft) return;
  mutate("/api/changes/apply", { draft_id: changeDraft.draft_id }, "", () => {
    elements.message.value = "";
    clearChangeReview();
    changeFeedback("变更已录入，影响和方案已更新。 ");
    elements["change-feedback"].append(linkTo("options-title", "查看备选方案"));
    requestAnimationFrame(() => focusHeading("impact-title"));
  }, changeDraft.revision);
});

elements["cancel-change"].addEventListener("click", () => {
  clearChangeReview();
  renderControls();
  elements.message.focus();
});

elements.reset.addEventListener("click", () => {
  if (window.confirm("清除当前演示的变更与任务进度，恢复样例初始状态？")) {
    mutate("/api/reset", {}, "已恢复样例初始状态。", () => {
      elements.message.value = "";
      clearChangeReview();
    });
  }
});

try {
  state = await request("/api/state");
  render();
} catch (error) {
  announce(`无法加载演示数据。${error.message}`, true);
}

const elements = Object.fromEntries(Array.from(document.querySelectorAll("[id]"), element => [element.id, element]));
const statusLabels = { feasible: "可执行", pending: "待补证", blocked: "未通过" };
const checkLabels = { pass: "通过", fail: "未通过", unknown: "待确认" };
const operators = { gte: "≥", lt: "<", eq: "=", lte: "≤" };
let state;
let busy = false;
let importDraft = null;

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

function announce(text, error = false) {
  elements.status.textContent = text;
  elements.status.classList.toggle("error", error);
  elements.status.hidden = !text;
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
    throw error;
  }
  return result;
}

async function mutate(path, body, successMessage, after, revision = state?.revision) {
  if (!state || busy) return;
  busy = true;
  renderControls();
  announce(path === "/api/changes" ? "正在分析变更…" : "正在保存…");
  try {
    state = await request(path, body, revision);
    announce(successMessage);
    if (after) after();
  } catch (error) {
    if (error.status === 409) {
      try {
        state = await request("/api/state");
      } catch {
        // Keep the last loaded view if a refresh also fails.
      }
    }
    announce(error.message, true);
    elements.status.scrollIntoView({ block: "nearest" });
  } finally {
    busy = false;
    render();
  }
}

function renderControls() {
  elements["analyze-button"].disabled = busy || !state;
  elements.reset.disabled = busy || !state;
  elements["facts-file"].disabled = busy || !state;
  elements["import-apply"].disabled = busy || !importDraft;
  for (const control of document.querySelectorAll("[data-mutation]")) {
    control.disabled = busy || control.dataset.locked === "true";
  }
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
    if (error.status === 409) {
      try {
        state = await request("/api/state");
        render();
      } catch {
        // The next file selection can retry the preview.
      }
    }
    elements["import-preview"].replaceChildren(node("p", "import-error", error.message));
  } finally {
    busy = false;
    renderControls();
  }
});

elements["import-apply"].addEventListener("click", () => {
  if (importDraft) mutate("/api/import", importDraft.payload, "项目资料已导入，方案已重新计算。", clearImport, importDraft.revision);
});

function renderHero() {
  elements["project-title"].textContent = state.title;
  elements["project-description"].textContent = state.description;
  elements.mode.textContent = state.mode === "agentarts" ? "AgentArts 已配置" : "本地样例模式";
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
      elements.message.focus();
    });
    return button;
  }));
}

function renderImpacts() {
  elements["impact-count"].textContent = `基于${state.impact_baseline} · ${state.affected.length} 项受影响`;
  const affectedTitles = Object.fromEntries(state.affected.map(task => [task.id, task.title]));
  const items = state.affected.map(task => {
    const fields = task.fields.map(key => state.catalog[key].label).join("、");
    const upstream = task.upstream.map(key => affectedTitles[key]).join("、");
    const reasons = [fields && `${fields}发生变化`, upstream && `依赖「${upstream}」`].filter(Boolean);
    const refs = [linkTo(`source-${task.source}`, state.sources[task.source].label)];
    for (const id of task.changes) {
      const index = state.history.findIndex(change => change.id === id);
      refs.push(linkTo(id, `变更 ${index + 1}`));
    }
    return node("article", "impact",
      node("div", "impact-heading", node("h3", "", task.title), node("span", "", task.owner)),
      node("p", "", reasons.join("，")), node("div", "evidence-links", ...refs));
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
  const meta = node("div", "plan-meta", node("span", "muted", `准备时间估算 ${plan.hours} 小时`));
  if (plan.status === "feasible" && !state.active_plan) {
    const approve = node("button", "outline", "采用方案");
    approve.type = "button";
    approve.setAttribute("aria-label", `采用方案：${plan.title}`);
    approve.dataset.mutation = "approve";
    approve.addEventListener("click", () => mutate("/api/approval", { plan_id: plan.id }, `已采用「${plan.title}」，执行清单已生成。`));
    meta.append(approve);
  }
  if (plan.id === state.active_plan?.id) meta.append(node("span", "badge feasible", "执行中"));
  const exception = plan.checks.find(check => check.status === "fail") || plan.checks.find(check => check.status === "unknown");
  const card = node("article", `plan ${plan.status}`, head, node("p", "", plan.approach));
  const carried = plan.tasks.filter(task => task.carried_from).length;
  if (carried) card.append(node("p", "", "可沿用 " + carried + " 项已完成工作，已从估算用时中扣除。"));
  if (exception) card.append(node("p", "muted", describeCheck(exception)));
  card.append(meta, details);
  return card;
}

function renderPlans() {
  const viable = state.plans.filter(plan => plan.status === "feasible").length;
  elements["plan-count"].textContent = state.history.length ? `${viable} 个可执行` : "等待变更";
  const cards = state.history.length ? state.plans.map(planCard) : [empty("选择一条样例或输入现场消息，比较方案是否满足当前条件。")];
  elements.plans.replaceChildren(...cards);
}

function renderTasks() {
  const plan = state.active_plan;
  if (!plan) {
    elements["execution-count"].textContent = "";
    elements.tasks.replaceChildren(empty("确认可执行方案后生成清单，按依赖顺序标记任务进度。"));
    return;
  }
  const completed = plan.tasks.filter(task => task.done).length;
  elements["execution-count"].textContent = `${completed} / ${plan.tasks.length} 项已完成`;
  const lookup = Object.fromEntries(plan.tasks.map(task => [task.id, task]));
  const headers = ["任务", "负责人", "预计时段（确认后）", "前置任务", "完成状态"];
  const thead = node("thead", "", node("tr", "", ...headers.map(text => node("th", "", text))));
  const rows = plan.tasks.map(task => {
    const checkbox = node("input");
    checkbox.type = "checkbox";
    checkbox.checked = task.done;
    checkbox.setAttribute("aria-label", `完成${task.title}`);
    checkbox.dataset.mutation = "task";
    checkbox.addEventListener("change", () => mutate("/api/tasks", { task_id: task.id, done: checkbox.checked }, "任务状态已更新。"));
    const predecessors = task.dependencies.map(key => lookup[key].title).join("、") || "无";
    const unfinished = task.dependencies.filter(id => !lookup[id].done);
    const completedFollowers = plan.tasks.filter(other => other.done && other.dependencies.includes(task.id));
    const locked = task.done ? completedFollowers.length > 0 : unfinished.length > 0;
    checkbox.dataset.locked = String(locked);
    const status = task.carried_from ? "沿用完成" : task.done ? "已完成" : locked ? "等待前置" : "待完成";
    const label = node("label", "task-status", checkbox, status);
    if (locked) {
      label.title = task.done ? "撤销前请先撤销后续任务：" + completedFollowers.map(item => item.title).join("、")
        : "等待完成：" + unfinished.map(id => lookup[id].title).join("、");
    }
    return node("tr", "", node("td", "", task.title), node("td", "", task.owner),
      node("td", "", task.carried_from ? "此前已完成" : `第 ${task.start}–${task.finish} 小时`), node("td", "", predecessors), node("td", "", label));
  });
  elements.tasks.replaceChildren(node("h3", "active-heading", plan.title),
    node("div", "table-wrap", node("table", "", thead, node("tbody", "", ...rows))));
}

function renderEvidence() {
  elements["history-count"].textContent = `${state.history.length} 条变更记录`;
  const history = state.history.map((change, index) => {
    const differences = Object.entries(change.updates).map(([key, value]) => (
      `${state.catalog[key].label}：${factValue(key, change.before[key])} → ${factValue(key, value)}`
    )).join("\n");
    const item = node("article", "evidence-item", node("h3", "", `变更 ${index + 1}`), node("p", "", change.message), node("p", "", differences));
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
  const archives = state.previous_plans.map(plan => node("li", "", `${plan.title} · ${plan.tasks.filter(task => task.done).length} / ${plan.tasks.length} 项完成`));
  elements.archives.replaceChildren(...(archives.length ? [node("details", "", node("summary", "", `已归档方案 ${archives.length} 个`), node("ul", "checks", ...archives))] : []));
}

function render() {
  if (importDraft && importDraft.revision !== state.revision) {
    clearImport();
    elements["import-preview"].textContent = "项目条件已更新，请重新选择文件预览。";
  }
  renderHero();
  renderSamples();
  renderImpacts();
  renderPlans();
  renderTasks();
  renderEvidence();
  renderControls();
}

elements["change-form"].addEventListener("submit", event => {
  event.preventDefault();
  mutate("/api/changes", { message: elements.message.value }, "变更已录入，影响和方案已重新计算。", () => { elements.message.value = ""; });
});

elements.reset.addEventListener("click", () => {
  if (window.confirm("清除当前演示的变更与任务进度，恢复样例初始状态？")) {
    mutate("/api/reset", {}, "已恢复样例初始状态。", () => { elements.message.value = ""; });
  }
});

try {
  state = await request("/api/state");
  render();
} catch (error) {
  announce(`无法加载演示数据。${error.message}`, true);
}

import { $, el, button, select, labels, duration, relations, kinds } from "./ui.js";
import { lengthOf, folded } from "./timeline.js";
import { comparisonHeading, objectComparison } from "./comparison.js";

let tab, start, end, left, right, changesOnly, pointCount, clickedPause;
export function comparing(comparison) {
  return tab === "对象树" || (comparison.base && (tab === "字段变化" || tab === "JSON"));
}

export function resetDetails(pause, comparison) {
  const keepTab = comparison && comparing(comparison);
  if (!keepTab) tab = null;
  start = end = left = right = null;
  clickedPause = pause?.before != null && pause.after != null ? pause : null;
  if (clickedPause && !keepTab) tab = "字段变化";
  changesOnly = false;
  pointCount = 0;
  if (!keepTab) $("panel").scrollTop = 0;
}
function plain(x) {
  if (x === undefined) return "—";
  return typeof x === "string" ? x : JSON.stringify(x, null, 2);
}
function code(x) {
  return el("pre", "code", plain(x));
}
function tree(name, value, depth = 0) {
  if (value === null || typeof value !== "object") {
    const line = el("div", "field");
    line.append(el("b", "", name), el("span", "", plain(value)));
    return line;
  }
  const box = el("details", "object");
  const entries = Object.entries(value);
  const title = el(
    "summary",
    "",
    name + "  " + (Array.isArray(value) ? "[" + entries.length + "]" : "{" + entries.length + "}"),
  );
  box.append(title);
  function fill() {
    if (!box.open || box.childElementCount > 1) return;
    for (const [k, v] of entries) box.append(tree(k, v, depth + 1));
  }
  box.ontoggle = fill;
  box.open = depth === 0;
  fill();
  return box;
}

function diff(a, b, path, output) {
  if (a === b) return;
  if (
    a &&
    b &&
    typeof a === "object" &&
    typeof b === "object" &&
    Array.isArray(a) === Array.isArray(b)
  ) {
    for (const key of new Set([...Object.keys(a), ...Object.keys(b)])) {
      const name = Array.isArray(a) ? path + "[" + key + "]" : (path ? path + "." : "") + key;
      diff(
        Object.hasOwn(a, key) ? a[key] : undefined,
        Object.hasOwn(b, key) ? b[key] : undefined,
        name,
        output,
      );
    }
    return;
  }
  output.push([path, a, b]);
}

function snapshots(doc, span, panel, redraw, comparison) {
  if (comparing(comparison)) {
    panel.append(comparisonHeading(comparison));
    if (tab === "对象树") {
      objectComparison(panel, comparison);
      return;
    }
    const a = comparison.base.value;
    const b = comparison.current?.value;
    if (!b) return;
    if (tab === "JSON") {
      const columns = el("div", "columns");
      columns.append(code(a), code(b));
      panel.append(columns);
    } else {
      const bar = el("div", "controls");
      panel.append(bar);
      showChanges(a, b, bar, panel, true);
    }
    return;
  }
  if (span.before == null) {
    panel.append(el("p", "muted", "该事件仅记录耗时。"));
    return;
  }
  const options = [[span.before, "开始"]];
  for (const [i, p] of span.pauses.entries()) {
    if (p === clickedPause) {
      start = options.length;
      end = start + 1;
      clickedPause = null;
    }
    if (p.before != null) options.push([p.before, "Yield " + (i + 1)]);
    if (p.after != null) options.push([p.after, "恢复 " + (i + 1)]);
  }
  if (span.after != null) options.push([span.after, "结束"]);
  if (options.length === 1) {
    panel.append(tree("开始 · AstrMessageEvent", doc.pool[span.before]));
    return;
  }
  const choices = options.map((pair, i) => [i, pair[1]]);
  const bar = el("div", "controls");
  const last = options.length - 1;
  bar.append(
    select(choices, start ?? 0, "起始快照", (v) => {
      start = +v;
      redraw();
    }),
    el("span", "", "→"),
    select(choices, end ?? last, "对比快照", (v) => {
      end = +v;
      redraw();
    }),
  );
  panel.append(bar);
  const a = doc.pool[options[start ?? 0][0]],
    b = doc.pool[options[end ?? last][0]];
  if (tab === "JSON") {
    const columns = el("div", "columns");
    columns.append(code(a), code(b));
    panel.append(columns);
    return;
  }
  showChanges(a, b, bar, panel, false);
}

function showChanges(a, b, bar, panel, pinned) {
  const changes = [];
  diff(a, b, "", changes);
  bar.append(el("span", "subtle", changes.length + " 处变化"));
  if (!changes.length) {
    panel.append(el("p", "muted", "两个时间点的事件字段相同。"));
    return;
  }
  const table = el("div", "diff");
  const headings = pinned ? ["字段", "基准", "当前"] : ["字段", "Before", "After"];
  for (const name of headings) table.append(el("b", "", name));
  for (const [path, oldValue, newValue] of changes) {
    const kind = oldValue === undefined ? "new" : newValue === undefined ? "removed" : "edited";
    const mark = { new: "+ ", removed: "− ", edited: "~ " }[kind];
    const cells = [el("span", kind, mark + (path || "Event")), code(oldValue), code(newValue)];
    if (pinned) for (const cell of cells) cell.dataset.change = kind;
    table.append(...cells);
  }
  panel.append(table);
}

// Snapshot IDs are content-addressed. LCS keeps repeated messages distinct
// and handles insertion or removal in the middle of a history.
function align(before, after) {
  const n = before.length,
    m = after.length;
  const matrix = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      matrix[i][j] =
        before[i] === after[j]
          ? matrix[i + 1][j + 1] + 1
          : Math.max(matrix[i + 1][j], matrix[i][j + 1]);
    }
  }
  const rows = [];
  let i = 0,
    j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && before[i] === after[j]) {
      rows.push(["same", after[j++]]);
      i++;
    } else if (j === m || (i < n && matrix[i + 1][j] >= matrix[i][j + 1])) {
      rows.push(["removed", before[i++]]);
    } else {
      rows.push(["new", after[j++]]);
    }
  }
  return rows;
}

function messages(doc, span, panel, redraw) {
  let runner = span;
  while (runner && runner.kind !== "runner") runner = doc.spans[runner.parent];
  const points = runner?.checkpoints;
  if (!points?.length) {
    panel.append(el("p", "muted", "完整追踪模式会记录 Runner 的上下文。"));
    return;
  }
  const latest = points.length - 1;
  if (right == null || (right === pointCount - 1 && points.length > pointCount)) {
    right = Math.min(
      latest,
      span.round ?? (points[latest].label === "结束" && latest > 1 ? latest - 1 : latest),
    );
    left = Math.max(0, right - 1);
  }
  pointCount = points.length;
  const strip = el("div", "points");
  const choices = points.map((p, i) => [i, p.label + " · " + p.messages.length + " 条"]);
  choices.forEach(([i, title]) => {
    const b = button(title, i === right ? "selected" : "", () => {
      right = i;
      left = Math.max(0, i - 1);
      redraw();
    });
    b.title = "+" + duration(points[i].at);
    strip.append(b);
  });
  panel.append(strip);
  const bar = el("div", "controls");
  const a = points[left],
    b = points[right];
  const rows = align(a.messages, b.messages);
  const added = rows.filter(([kind]) => kind === "new").length;
  const removed = rows.filter(([kind]) => kind === "removed").length;
  bar.append(
    el("span", "", "对比"),
    select(choices, left, "对比轮次", (v) => {
      left = +v;
      redraw();
    }),
    el("span", "new", "+" + added),
    el("span", "removed", "−" + removed),
    button(changesOnly ? "查看全部" : "仅看变化", "link", () => {
      changesOnly = !changesOnly;
      redraw();
    }),
  );
  panel.append(bar);
  if (a.omitted || b.omitted) panel.append(el("p", "error", "仅保留每轮最后 512 条上下文。"));
  if (changesOnly && !added && !removed) panel.append(el("p", "muted", "所选轮次的上下文相同。"));
  for (const [kind, ref] of rows) {
    if (changesOnly && kind === "same") continue;
    const message = doc.pool[ref];
    const block = el("div", "message " + kind);
    const role = String(message?.role || "message").toUpperCase();
    block.append(el("b", "", role + { same: "", new: "  + 新增", removed: "  − 移除" }[kind]));
    if (typeof message === "string") block.append(code(message));
    else {
      if (message.content != null) block.append(code(message.content));
      const rest = Object.fromEntries(
        Object.entries(message).filter(
          ([key, value]) => key !== "role" && key !== "content" && value != null,
        ),
      );
      if (Object.keys(rest).length) block.append(tree("调用与属性", rest));
    }
    panel.append(block);
  }
}

function showOperations(doc, span, panel) {
  for (const op of span.operations) {
    const block = el("div", "message");
    const title = (kinds[op.kind] || op.kind) + " · " + op.name;
    block.append(el("b", "", title), tree("状态", labels[op.state] || op.state));
    block.append(tree("开始", "+" + duration(op.start)));
    if (op.end != null) block.append(tree("耗时", duration(op.end - op.start)));
    if (op.args != null) block.append(tree("调用参数", doc.pool[op.args]));
    for (const out of op.outputs || [])
      block.append(tree(out.type + " · +" + duration(out.at), doc.pool[out.value]));
    panel.append(block);
  }
}

function showLinks(doc, node, panel, jump) {
  for (const { source, link } of node.links) {
    const outgoing = source === node;
    const target = doc.spans[outgoing ? link.target : link.source];
    const label =
      (outgoing ? "↗ " : "↙ ") +
      (link.label || relations[link.kind]) +
      (outgoing ? "去向 · " : "来源 · ") +
      (target.task ? "T" + target.task + " · " : "") +
      target.name;
    const row = el("div", "field relation");
    const at = outgoing ? link.at : (link.received ?? link.at);
    row.append(
      el("b", "", at != null ? "+" + duration(at) : "关联调用"),
      button(label, "link jump", () => jump(target.id, outgoing ? link.received : link.at)),
    );
    panel.append(row);
  }
}

export function showDetails(doc, node, jump, comparison) {
  const { span } = node;
  const { pool } = doc;
  const panel = $("panel");
  const position = panel.scrollTop;
  const redraw = () => showDetails(doc, node, jump, comparison);
  const tabs = ["概览"];
  if (span.before != null || comparison.base) tabs.push("字段变化", "对象树", "JSON");
  else if (doc.info.mode !== "basic") tabs.push("对象树");
  if (span.kind === "handler" || span.args != null || span.outputs.length)
    tabs.push("参数与返回值");
  if (span.argsAfter != null && span.argsAfter !== span.args) tabs.push("参数变化");
  if (span.operations?.length) tabs.push("模型与工具");
  if (["step", "runner"].includes(span.kind) && doc.info.mode === "full") tabs.push("Messages");
  if (span.error) tabs.push("异常");
  if (!tab || !tabs.includes(tab)) {
    if (span.error) tab = "异常";
    else if (tabs.includes("Messages")) tab = "Messages";
    else if (span.kind === "handler" && doc.info.mode !== "basic") tab = "参数与返回值";
    else tab = span.before != null ? "字段变化" : "概览";
  }
  $("node").textContent = (span.task ? "T" + span.task + " · " : "") + span.name;
  $("node").title = span.name;
  $("tabs").replaceChildren(
    ...tabs.map((t) =>
      button(
        t + (t === "概览" && node.links.length ? " ↗" + node.links.length : ""),
        t === tab ? "selected" : "",
        () => {
          tab = t;
          panel.scrollTop = 0;
          redraw();
        },
      ),
    ),
  );
  panel.replaceChildren();
  if (tab === "概览") {
    const time = node.costs;
    const root = node.taskRoot;
    const modern = doc.info.schema === 2;
    showLinks(doc, node, panel, jump);
    const fields = {
      类型: span.kind === "hook" ? "钩子分发" : span.hook ? "钩子处理器" : kinds[span.kind],
      状态: labels[span.state],
      所属任务: span.task ? "Task #" + span.task : undefined,
      "Turn ID": span.turnId,
      任务创建: root?.created != null ? "+" + duration(root.created) : undefined,
      创建至首次观测:
        root?.created != null ? duration(Math.max(0, root.start - root.created)) : undefined,
      插件: span.plugin,
      钩子: span.hook,
      优先级: span.priority,
      轮次: span.round,
      上游暂停:
        span.yieldIndex != null
          ? [doc.spans[span.yieldOwner]?.name, "yield #" + span.yieldIndex]
              .filter(Boolean)
              .join(" · ")
          : undefined,
      消息结果: span.empty ? "无结果" : undefined,
      开始: "+" + duration(span.start),
      结束: span.end == null ? "进行中" : "+" + duration(span.end),
      总耗时: duration(time.total),
      字段快照开销:
        span.kind === "event" && doc.info.snapshotUs ? duration(doc.info.snapshotUs) : undefined,
      [modern ? "自身执行" : "推算自身耗时"]:
        span.kind !== "event" ? duration(time.self) : undefined,
      "本行执行（含隐藏辅助函数）":
        modern && lengthOf(node.active) !== time.self ? duration(lengthOf(node.active)) : undefined,
      子调用覆盖: time.calls ? duration(time.calls) : undefined,
      子树执行并集: modern && node.children.length ? duration(lengthOf(folded(node))) : undefined,
      异步等待: modern && time.waiting ? duration(time.waiting) : undefined,
      "Yield 暂停": span.pauses.length
        ? duration(time.paused) + " · " + (span.yields ?? span.pauses.length) + " 次"
        : undefined,
      执行父节点: doc.spans[span.parent]?.name,
      触发来源: doc.spans[span.trigger]?.name || span.route,
      路由配置: span.profile,
      路由完成: span.routed != null ? "+" + duration(span.routed) : undefined,
      分发完成: span.dispatched != null ? "+" + duration(span.dispatched) : undefined,
      结束原因: span.reason,
      "Trace ID": doc.info.trace,
      "会话 ID": doc.info.session,
    };
    for (const [name, value] of Object.entries(fields))
      if (value != null) panel.append(tree(name, value));
    if (span.decision) panel.append(tree("退出时的分支条件", span.decision));
    if (span.pauses.length)
      panel.append(
        tree(
          "暂停区间",
          span.pauses.map(
            (p) => duration(p.start) + " → " + (p.end == null ? "…" : duration(p.end)),
          ),
        ),
      );
  } else if (tab === "模型与工具") showOperations(doc, span, panel);
  else if (tab === "Messages") messages(doc, span, panel, redraw);
  else if (tab === "异常") panel.append(code(span.error));
  else if (tab === "参数变化") {
    const changes = [];
    diff(pool[span.args], pool[span.argsAfter], "", changes);
    for (const [name, before, after] of changes)
      panel.append(tree(name, { Before: before, After: after }));
  } else if (tab === "参数与返回值") {
    if (span.hook) panel.append(tree("钩子", span.hook), tree("优先级", span.priority));
    if (span.args != null) panel.append(tree("调用参数", pool[span.args]));
    if (span.kind === "handler" && span.before != null) {
      const e = tree("event · AstrMessageEvent", pool[span.before]);
      e.open = false;
      panel.append(e);
    }
    for (const [i, out] of span.outputs.entries()) {
      panel.append(
        tree(
          out.op + " #" + (i + 1) + " · " + out.type + " · +" + duration(out.at),
          pool[out.value],
        ),
      );
    }
    if (!span.outputs.length)
      panel.append(
        el("p", "muted", doc.info.mode === "basic" ? "该事件仅记录耗时。" : "暂无输出。"),
      );
  } else snapshots(doc, span, panel, redraw, comparison);
  panel.scrollTop = position;
}

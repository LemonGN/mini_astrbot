import { el } from "./ui.js";

// A timestamp alone cannot distinguish a function returning and another
// starting in the same microsecond. Resolve the original endpoint directly.
export function eventSnapshot(doc, point) {
  if (!point) return { reason: "当前没有可选的时间点" };
  const span = doc.spans[point.id];
  const start = point.edge === "start";
  const ref = start ? span.before : span.after;
  const value = ref == null ? null : doc.pool[ref];
  const time = "+" + point.at / 1000 + " ms";
  const source = span.name + (start ? " · 开始" : " · 结束");
  const result = { time, source, label: time + " · " + source };
  if (value && typeof value === "object") result.value = value;
  else if (doc.info.mode === "basic") result.reason = "仅耗时模式没有记录事件快照";
  else if (!start && span.end == null) result.reason = "调用仍在运行，尚无结束快照";
  else result.reason = typeof value === "string" ? value : "此时间点没有事件快照";
  return result;
}

function heading(label, snapshot) {
  const cell = el("div", "compare-title");
  cell.append(el("strong", "", label), el("span", "", snapshot?.time ?? "未设置"));
  const text = snapshot?.reason || snapshot?.source || "点击「设为基准」固定当前快照";
  cell.append(el("small", "", text));
  cell.title = snapshot?.label ?? text;
  return cell;
}

export function comparisonHeading({ base, current }) {
  const row = el("div", "compare-header");
  row.append(heading("基准", base), heading("当前", current));
  return row;
}

const isObject = (v) => v !== null && typeof v === "object";
const get = (v, key) => (isObject(v) && Object.hasOwn(v, key) ? v[key] : undefined);
const labels = { new: "新增", removed: "删除", edited: "改动" };

// Pair keys once so both sides share indentation, expansion and row height.
// Missing keys are distinct from JSON null, false and empty strings.
function fields(a, b, compare, counts) {
  const keys = new Set();
  for (const value of [a, b]) {
    if (isObject(value)) for (const key of Object.keys(value)) keys.add(key);
  }
  return Array.from(keys, (key) => {
    const left = get(a, key);
    const right = get(b, key);
    const sameContainer =
      isObject(left) && isObject(right) && Array.isArray(left) === Array.isArray(right);
    // A newly added or deleted object counts as one change, even when expanded.
    const children =
      isObject(left) || isObject(right)
        ? fields(left, right, compare, sameContainer ? counts : null)
        : [];
    let change = "";
    if (compare && left !== right) {
      if (left === undefined) change = "new";
      else if (right === undefined) change = "removed";
      else if (!sameContainer || children.some((c) => c.change)) change = "edited";
      if (change && !sameContainer && counts) counts[change]++;
    }
    return { key, left, right, change, children };
  });
}

function cell(name, value, missing, change) {
  const box = el("div", "compare-cell");
  if (value === undefined) {
    box.append(el("span", "subtle", missing ? "—" : ""));
    return box;
  }
  const key = el("b", "", name);
  if (change) key.title = labels[change];
  let text;
  if (isObject(value)) {
    const n = Object.keys(value).length;
    text = Array.isArray(value) ? "[" + n + "]" : "{" + n + "}";
  } else {
    text = typeof value === "string" && value !== "" ? value : JSON.stringify(value);
  }
  box.append(key, el("span", "", text));
  return box;
}

export function objectComparison(panel, comparison) {
  const a = comparison.base?.value;
  const b = comparison.current?.value;
  const compare = Boolean(a && b);
  const counts = { new: 0, edited: 0, removed: 0 };
  const rows = fields(a, b, compare, counts);
  if (compare) {
    const summary = el("div", "change-counts");
    for (const [kind, count] of Object.entries(counts)) {
      if (!count) continue;
      const tag = el("span", "", labels[kind] + " " + count);
      tag.dataset.change = kind;
      summary.append(tag);
    }
    if (!summary.childElementCount) summary.textContent = "字段相同";
    panel.querySelector(".compare-title:last-child").append(summary);
  }
  const expanded = comparison.expanded;
  const box = el("div", "compare-tree");
  function append(parent, items, path) {
    for (const item of items) {
      const { key, left, right, children, change } = item;
      const line = el(children.length ? "summary" : "div", "compare-line");
      line.style.setProperty("--depth", Math.min(10, path.length));
      if (change) line.dataset.change = change;
      line.append(cell(key, left, compare, change), cell(key, right, compare, change));
      if (!children.length) {
        parent.append(line);
        continue;
      }
      const group = el("details", "compare-branch");
      const next = [...path, key];
      const id = JSON.stringify(next);
      group.append(line);
      const fill = () => {
        if (group.open && group.childElementCount === 1) append(group, children, next);
      };
      group.open = expanded.get(id) ?? change === "edited";
      fill();
      group.ontoggle = () => {
        if (!group.isConnected) return;
        expanded.set(id, group.open);
        fill();
      };
      parent.append(group);
    }
  }
  append(box, rows, []);
  panel.append(box);
  if (!rows.length && compare) panel.append(el("p", "muted", "两个快照均为空对象。"));
}

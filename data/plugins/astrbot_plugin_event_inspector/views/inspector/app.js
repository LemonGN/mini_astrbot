import { $, el, button, labels, stamp, duration, relations } from "./ui.js";
import { showDetails, resetDetails, comparing } from "./details.js";
import { eventSnapshot } from "./comparison.js";
import { buildTree, intervals, lengthOf } from "./timeline.js";
import { bindNavigation, gestures } from "./navigation.js";

const api = window.AstrBotPluginView;
let current,
  version,
  selected,
  active,
  mode,
  pending = false,
  requesting = null;
let saved = [],
  running = [],
  loading = 0,
  refreshId = 0,
  pageSize = 60;
let zoom = 1;
const collapsed = new Set();
const timeline = $("timeline");
const comparison = { base: null, current: null, expanded: new Map() };
const navigation = bindNavigation(
  timeline,
  (factor, x) => scale(zoom * factor, undefined, x),
  (point) => {
    const snapshot = eventSnapshot(current, point);
    comparison.current = snapshot;
    $("pin").disabled = !snapshot.value;
    $("pin").title = snapshot.reason || "将 " + snapshot.label + " 设为基准";
    if (comparing(comparison)) renderDetails();
  },
);

function renderDetails() {
  showDetails(current, nodes[nodeId], jump, comparison);
}

function setBaseline(snapshot) {
  comparison.base = snapshot;
  $("unpin").hidden = !snapshot;
  $("unpin").textContent = snapshot ? "基准 " + snapshot.time + " ×" : "";
  $("unpin").title = snapshot ? snapshot.label + " · 点击清除基准" : "";
}

$("pin").onclick = () => {
  if (!comparison.current?.value) return;
  setBaseline(comparison.current);
  renderDetails();
};
$("unpin").onclick = () => {
  setBaseline(null);
  renderDetails();
};

function notify(message) {
  $("warning").hidden = !message;
  $("warning").textContent = message;
}

function options(id, rows, heading) {
  const box = $(id),
    previous = box.value,
    counts = new Map();
  for (const row of rows) {
    const v = row[id] || "";
    counts.set(v, (counts.get(v) || 0) + 1);
  }
  const choices = [[heading, ""]];
  for (const [key, n] of [...counts].sort((x, y) => y[1] - x[1] || x[0].localeCompare(y[0]))) {
    const name = key || (id === "group" ? "私聊" : "未知");
    choices.push([name + " (" + n + ")", "=" + key]);
  }
  const signature = JSON.stringify(choices);
  if (box.dataset.signature !== signature) {
    box.replaceChildren(...choices.map(([name, value]) => new Option(name, value)));
    box.dataset.signature = signature;
    box.value = previous;
    if (box.selectedIndex < 0) box.value = "";
  }
  box.title = box.selectedOptions[0].text;
}

function renderList() {
  const events = [...running, ...saved];
  $("count").textContent = events.length;
  options("user", events, "全部用户 ID");
  options("group", events, "全部群组 ID");
  options("platform", events, "全部平台");
  const needle = $("search").value.trim().toLowerCase();
  const flag = $("filter").value;
  const results = events.filter((row) => {
    if (["user", "group", "platform"].some((k) => $(k).value && $(k).value !== "=" + row[k]))
      return false;
    if (flag === "hooks" && !row.hooks?.length) return false;
    if (
      flag &&
      flag !== "hooks" &&
      (["llm", "tools"].includes(flag) ? !row[flag] : row.state !== flag)
    )
      return false;
    return (
      !needle ||
      [
        row.message,
        row.user,
        row.group,
        row.nickname,
        row.session,
        row.trace,
        ...row.handlers,
        ...(row.plugins || []),
        ...(row.hooks || []),
      ].some((t) => t.toLowerCase().includes(needle))
    );
  });
  const sort = $("sort").value;
  results.sort((a, b) => b[sort] - a[sort] || b.time - a.time);
  $("matches").textContent = results.length + " 条记录";
  const list = $("events");
  const oldScroll = list.scrollTop;
  const fragment = document.createDocumentFragment();
  for (const row of results.slice(0, pageSize)) {
    const card = button("", "event-card", () => choose(row.id));
    card.dataset.id = row.id;
    const top = el("div", "line");
    top.append(
      el("span", "state " + row.state, labels[row.state]),
      el("time", "", stamp(row.time)),
      el("span", "spacer"),
      el("span", "elapsed", duration(row.duration)),
    );
    const msg = el("strong", "", row.message || "（空消息）");
    const ids = el(
      "div",
      "ids",
      (row.nickname || "用户") +
        " · " +
        (row.user || "未知") +
        (row.group ? "  /  群 " + row.group : "  /  私聊"),
    );
    card.title = msg.textContent + "\n" + ids.textContent;
    card.append(top, msg, ids);
    fragment.append(card);
  }
  if (results.length > pageSize)
    fragment.append(
      button("加载更多", "more", () => {
        pageSize += 60;
        renderList();
      }),
    );
  if (!results.length)
    fragment.append(el("p", "muted", events.length ? "没有符合条件的事件" : "还没有追踪记录"));
  list.replaceChildren(fragment);
  list.scrollTop = oldScroll;
  if (!results.length) {
    loading++;
    current = selected = null;
    $("trace").hidden = true;
    $("empty").hidden = false;
    $("empty-title").textContent = events.length
      ? "没有匹配的事件"
      : active
        ? "正在等待消息"
        : "开始记录消息事件";
    $("empty-hint").textContent = events.length
      ? "试试其他关键词或重置筛选条件。"
      : active
        ? "下一条出队的消息将显示在这里。"
        : "点击右上角「开始追踪」，在这里查看每条消息经过的阶段和耗时。";
  } else if (!results.some((r) => r.id === selected)) {
    choose(results[0].id);
  } else {
    highlight();
    if ((!current || current.info.state === "running") && requesting !== selected)
      loadDetail(selected);
  }
}

function highlight() {
  for (const card of $("events").querySelectorAll(".event-card")) {
    card.setAttribute("aria-current", String(card.dataset.id === selected));
  }
}

function choose(key) {
  if (selected === key && current) return;
  if ($("trace").classList.contains("maximized")) $("maximize").click();
  selected = key;
  current = null;
  collapsed.clear();
  zoom = 1;
  resetDetails();
  $("trace").hidden = true;
  $("empty").hidden = false;
  $("empty-title").textContent = "正在读取事件…";
  $("empty-hint").textContent = "";
  highlight();
  loadDetail(key);
}

async function loadDetail(key) {
  const token = ++loading;
  requesting = key;
  try {
    const doc = await api.apiGet("event/" + key);
    if (token !== loading || selected !== key) return;
    const first = !current;
    current = doc;
    if (first) {
      nodeId = 0;
      setBaseline(null);
      comparison.current = null;
      comparison.expanded.clear();
      $("pin").disabled = true;
      navigation.reset();
    }
    const { info } = doc;
    $("trace").hidden = false;
    $("empty").hidden = true;
    $("subject").textContent = info.message || "（空消息）";
    $("subject").title = info.message;
    $("total").textContent = duration(info.duration);
    $("meta").replaceChildren(
      el("span", "state " + info.state, labels[info.state]),
      el("span", "", stamp(info.time)),
      el("span", "", info.platform),
    );
    for (const [key, title] of [
      ["user", "用户 "],
      ["group", "群组 "],
    ]) {
      const filter = button(
        info[key] ? title + info[key] : key === "group" ? "私聊" : "未知用户",
        "link",
        () => {
          $(key).value = "=" + info[key];
          renderList();
        },
      );
      filter.title = "仅查看该" + title.trim();
      $("meta").append(filter);
    }
    if (info.limited) $("meta").append(el("span", "error", "记录已截断"));
    $("helpers").disabled = !doc.spans.some((s) => s.helper);
    $("legend").classList.toggle("legacy", info.schema !== 2);
    $("hint").textContent =
      info.schema === 2 ? "折叠后显示子树执行并集" : "旧记录 · 执行区间按耗时推算";
    redrawTree();
  } catch (e) {
    if (token === loading) {
      $("empty-title").textContent = "读取失败";
      $("empty-hint").textContent = e.message;
      notify(e.message);
    }
  } finally {
    if (token === loading) requesting = null;
  }
}

let nodeId = 0,
  nodes;

function redrawTree(target = nodeId, reveal = false) {
  if (!current) return;
  nodes = buildTree(current, $("helpers").checked, $("layout").value === "logical");
  const selected = nodes[target].owner;
  if (reveal) {
    for (let n = selected.parent; n; n = n.parent) collapsed.delete(n.span.id);
  }
  if (nodeId !== selected.span.id) resetDetails(null, comparison);
  nodeId = selected.span.id;
  draw();
  renderDetails();
}

function jump(id, at) {
  if (nodes[id].hidden) $("helpers").checked = true;
  if ($("trace").classList.contains("maximized")) $("maximize").click();
  redrawTree(id, true);
  const row = nodes[id].row;
  const viewport = timeline.clientWidth - row.querySelector(".names").offsetWidth;
  timeline.scrollTop = row.offsetTop - (timeline.clientHeight - row.offsetHeight) / 2;
  const track = row.querySelector(".track");
  const x = ((at ?? nodes[id].span.start) * track.clientWidth) / Math.max(current.info.duration, 1);
  if (x < timeline.scrollLeft || x > timeline.scrollLeft + viewport)
    timeline.scrollLeft = x - viewport / 2;
  row.querySelector(".label").focus({ preventScroll: true });
}

function pick(id, pause) {
  nodeId = id;
  for (const row of timeline.querySelectorAll(".row"))
    row.classList.toggle("picked", +row.dataset.id === id);
  resetDetails(pause, comparison);
  renderDetails();
  drawLinks(nodes[id]);
}

function svg(tag, attributes) {
  const elem = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) elem.setAttribute(name, value);
  return elem;
}

function visible(node) {
  while (node && !node.row) node = node.parent;
  return node;
}

// Keep arrows inside the shared time scale. Only show relations for the
// hovered or selected row, pointing to the nearest visible folded ancestor.
function drawLinks(node) {
  const overlay = timeline.querySelector(".relations");
  if (!overlay) return;
  overlay.replaceChildren();
  if (!node?.links.length) return;
  const width = overlay.clientWidth;
  const x = (at) =>
    Math.max(4, Math.min(width - 4, (width * at) / Math.max(current.info.duration, 1)));
  const y = (n) => n.row.offsetTop + n.row.offsetHeight / 2;
  for (const { source, target, link } of node.links) {
    const a = visible(source);
    const b = visible(target);
    if (!a || !b || a === b) continue;
    const sx = x(link.at ?? source.end);
    const tx = x(link.received ?? target.span.start);
    const from = y(a),
      to = y(b),
      mid = (from + to) / 2;
    const arrow = from < to ? -6 : 6;
    overlay.append(
      svg("path", { d: `M${sx} ${from} C${sx} ${mid} ${tx} ${mid} ${tx} ${to}` }),
      svg("circle", { cx: sx, cy: from, r: 2.8 }),
      svg("polygon", {
        points: `${tx},${to} ${tx - 4},${to + arrow} ${tx + 4},${to + arrow}`,
      }),
    );
  }
}

const intervalNames = { active: "执行", pause: "yield 暂停", wait: "异步等待", child: "子调用" };
function paint(bar, node, closed) {
  const blocks = intervals(node, closed);
  const start = node.span.start,
    len = Math.max(1, node.end - start);
  for (const [type, ranges] of Object.entries(blocks)) {
    // A streaming turn can yield thousands of short intervals. Paint a
    // single clipped layer in this case to keep zoom and polling cheap.
    if (ranges.length > 96) {
      const layer = el("i", "segment dense " + type);
      const points = ranges.map(([a, b]) => {
        const x = ((a - start) * 100) / len,
          y = ((b - start) * 100) / len;
        return `${x}% 0,${x}% 100%,${y}% 100%,${y}% 0`;
      });
      layer.style.clipPath = "polygon(" + points.join(",") + ")";
      layer.title =
        intervalNames[type] + " " + duration(lengthOf(ranges)) + " · " + ranges.length + " 段";
      bar.append(layer);
      continue;
    }
    for (const [a, b] of ranges) {
      const part = el("i", "segment " + type);
      part.style.left = ((a - start) * 100) / len + "%";
      part.style.width = ((b - a) * 100) / len + "%";
      part.title =
        intervalNames[type] + " " + duration(b - a) + " · +" + duration(a) + " → +" + duration(b);
      bar.append(part);
    }
  }
  return lengthOf(blocks.active);
}

function draw() {
  if (!current || !nodes || !timeline.clientWidth) return;
  const scroll = [timeline.scrollLeft, timeline.scrollTop];
  const total = Math.max(1, current.info.duration);
  const chart = el("div", "chart");
  const boundaries = [];
  const base = Math.min(432, Math.max(158, Math.round(timeline.clientWidth * 0.47)));
  chart.style.setProperty("--tree", base + "px");
  const ruler = el("div", "ruler");
  const col = el("div", "names");
  col.title = gestures;
  const readout = el("output", "time-readout");
  readout.setAttribute("aria-label", "选定时间");
  col.append(el("span", "", "调用"), readout, el("span", "spacer"), el("span", "", "总耗时"));
  const ticks = el("div", "ticks");
  ticks.title = gestures;
  ruler.append(col, ticks);
  chart.append(ruler);
  const numbers = new Map();
  const counts = new Map();
  for (const node of nodes) {
    node.row = null;
    if (node.hidden) continue;
    const s = node.span;
    const number = (counts.get(s.name) || 0) + 1;
    numbers.set(s.id, number);
    counts.set(s.name, number);
  }
  function add(node, prefix, last) {
    const { span: s, children, end } = node;
    const closed = children.length && collapsed.has(s.id);
    const n = numbers.get(s.id);
    const row = el("div", "row" + (s.id === nodeId ? " picked" : ""));
    node.row = row;
    row.dataset.id = s.id;
    row.dataset.kind = s.kind;
    row.dataset.state = s.state;
    if (s.task) row.dataset.task = s.task;
    if (s.helper) row.classList.add("framework");
    if (node.taskRoot) row.classList.add("task-root");
    row.onclick = (e) => {
      // Hidden scheduler calls can paint a thin solid segment over a pause.
      // Resolve the clicked time, regardless of which layer was hit.
      const bar = e.target.closest(".bar");
      if (!bar || closed || !s.pauses.length) return pick(s.id);
      const rect = bar.getBoundingClientRect();
      const time = s.start + ((e.clientX - rect.left) * (end - s.start)) / rect.width;
      const point = s.pauses.find((p) => p.start <= time && time <= (p.end ?? end));
      pick(s.id, point);
    };
    row.onpointerenter = () => drawLinks(node.links.length ? node : nodes[nodeId]);
    const name = el("div", "names");
    if (s.id) name.append(el("span", "guide", prefix + (last ? "└" : "├")));
    function toggleFold(e) {
      e.stopPropagation();
      const fromLabel = e.currentTarget.classList.contains("label");
      if (fromLabel) pick(s.id);
      if (closed) collapsed.delete(s.id);
      else collapsed.add(s.id);
      draw();
      if (e.detail === 0)
        node.row.querySelector(fromLabel ? ".label" : ".fold").focus({ preventScroll: true });
    }
    if (children.length) {
      const toggle = button(closed ? "▸" : "▾", "fold", toggleFold);
      toggle.setAttribute("aria-label", (closed ? "展开 " : "收起 ") + s.name);
      toggle.setAttribute("aria-expanded", String(!closed));
      name.append(toggle);
    } else name.append(el("span", "leaf"));
    if (node.taskRoot) {
      const task = el("span", "task", "T" + s.task);
      task.title = "Task #" + s.task;
      name.append(task);
    }
    const suffix =
      s.round != null ? " · 第 " + s.round + " 轮" : counts.get(s.name) > 1 ? " #" + n : "";
    const title = (s.kind === "hook" ? "钩子 · " : "") + s.name + suffix;
    const label = el("button", "label", title);
    if (children.length) {
      label.onclick = toggleFold;
      label.setAttribute("aria-expanded", String(!closed));
    }
    label.title = [
      title,
      s.task ? "Task #" + s.task : null,
      s.plugin,
      s.hook,
      s.route,
      current.spans[s.yieldOwner]?.name,
      s.yieldIndex != null ? "yield #" + s.yieldIndex : null,
      s.empty ? "无结果" : null,
      children.length ? (closed ? "点击选中并展开" : "点击选中并折叠") : null,
    ]
      .filter(Boolean)
      .join(" · ");
    name.append(label);
    if (s.empty || s.hook || s.yieldIndex != null) {
      const tag = el("span", "tag", s.empty ? "空" : s.hook ? "Hook" : "Y" + s.yieldIndex);
      tag.title = label.title;
      name.append(tag);
    }
    if (node.links.length) {
      const badge = button("↗", "link relation-link", (e) => {
        e.stopPropagation();
        pick(s.id);
        $("tabs").firstElementChild.click();
      });
      badge.title =
        "查看关联 · " +
        [...new Set(node.links.map((e) => e.link.label || relations[e.link.kind]))].join(" / ");
      badge.setAttribute("aria-label", badge.title);
      name.append(badge);
    }
    name.append(el("span", "elapsed", duration(end - s.start)));
    const track = el("div", "track");
    const bar = el("div", "bar");
    boundaries.push({ bar, id: s.id, start: s.start, end, closed });
    bar.style.left = (100 * s.start) / total + "%";
    bar.style.width = (100 * (end - s.start)) / total + "%";
    const work = paint(bar, node, closed);
    track.title =
      title +
      " · " +
      labels[s.state] +
      "\n" +
      duration(s.start) +
      " → " +
      duration(end) +
      (closed ? " · 子树执行 " : " · 本行执行 ") +
      duration(work) +
      "\n双击放大该段 · " +
      gestures;
    track.ondblclick = () =>
      scale(
        Math.min(200, Math.max(1, (0.78 * total) / Math.max(1, end - s.start))),
        (s.start + end) / (2 * total),
      );
    track.append(bar);
    row.append(name, track);
    chart.append(row);
    if (!closed)
      children.forEach((c, i) =>
        add(c, prefix + (!s.id ? "" : last ? "  " : "│ "), i === children.length - 1),
      );
  }
  add(nodes[0], "", true);
  chart.append(svg("svg", { class: "relations", "aria-hidden": "true" }));
  chart.append(el("div", "time-cursor"));
  chart.onpointerleave = () => drawLinks(nodes[nodeId]);
  timeline.replaceChildren(chart);
  sizeAxis(chart, base);
  timeline.scrollTo(...scroll);
  navigation.update(chart, boundaries, total);
  drawTicks();
  drawLinks(nodes[nodeId]);
}

function sizeAxis(chart, base) {
  const width = Math.round(Math.max(100, timeline.clientWidth - base) * zoom);
  chart.style.width = base + width + "px";
  $("fit").textContent = Math.round(zoom * 100) + "%";
  return width;
}

function drawTicks() {
  const ticks = timeline.querySelector(".ticks");
  if (!current || !ticks || !ticks.clientWidth) return;
  const width = ticks.clientWidth;
  const total = Math.max(1, current.info.duration);
  const divisions = Math.min(total, Math.max(1, Math.floor(width / 100)));
  // The full ruler can be hundreds of viewports wide when zoomed in.
  const step = width / divisions;
  const first = Math.max(0, Math.floor(timeline.scrollLeft / step) - 1);
  const last = Math.min(divisions, Math.ceil((timeline.scrollLeft + timeline.clientWidth) / step));
  const range = [divisions, first, last].join("-");
  if (ticks.dataset.range === range) return;
  ticks.dataset.range = range;
  ticks.closest(".chart").style.setProperty("--grid", 100 / divisions + "%");
  const [unit, suffix] = total >= 1e6 ? [1e6, " s"] : total >= 1000 ? [1000, " ms"] : [1, " μs"];
  const precision = unit === 1 ? 0 : Math.max(2, Math.ceil(Math.log10((unit * divisions) / total)));
  const fragment = document.createDocumentFragment();
  for (let i = first; i <= last; i++) {
    const time = (i * total) / (divisions * unit);
    const tick = el("span", "", i ? +time.toFixed(precision) + suffix : "0");
    tick.style.left = (i * 100) / divisions + "%";
    if (i === 0) tick.className = "start";
    if (i === divisions) tick.className = "end";
    fragment.append(tick);
  }
  ticks.replaceChildren(fragment);
}

function scale(value, center, pointerX) {
  const chart = timeline.querySelector(".chart");
  if (!chart || !current) return;
  const base = chart.querySelector(".names").offsetWidth;
  const x = pointerX ?? (timeline.clientWidth - base) / 2;
  const width = chart.querySelector(".ticks").getBoundingClientRect().width;
  const anchor = center ?? (timeline.scrollLeft + x) / width;
  zoom = Math.min(200, Math.max(1, value));
  const nextWidth = sizeAxis(chart, base);
  timeline.scrollLeft = anchor * nextWidth - x;
  drawTicks();
  drawLinks(nodes[nodeId]);
}

timeline.addEventListener("scroll", drawTicks);

function sync(result) {
  const needsRender =
    result.events || running.length || result.running.length || active !== result.enabled;
  active = result.enabled;
  mode = result.mode;
  version = result.version;
  saved = result.events ?? saved;
  running = result.running;
  $("mode").value = mode;
  $("status").textContent = active
    ? "追踪中"
    : running.length
      ? "已停止 · 等待在途事件结束"
      : "已停止";
  $("status").classList.toggle("live", active);
  $("capture").textContent = active ? "停止追踪" : "开始追踪";
  $("capture").classList.toggle("stop", active);
  $("capture").disabled = $("clear").disabled = false;
  notify(result.skipped ? "有 " + result.skipped + " 条事件因容量或存储错误未能保存。" : "");
  if (needsRender || (selected && !current && !requesting)) renderList();
}

async function refresh(action, body) {
  if (pending) return;
  const id = ++refreshId;
  if (action) {
    pending = true;
    $("capture").disabled = $("clear").disabled = $("mode").disabled = true;
  }
  try {
    const result = action
      ? await api.apiPost(action, body)
      : await api.apiGet("state", version ? { version } : {});
    if (id === refreshId) sync(result);
  } catch (e) {
    if (id === refreshId) {
      notify("连接失败 · " + e.message);
      if (mode) $("mode").value = mode;
    }
  } finally {
    if (action) {
      pending = false;
      $("capture").disabled = $("clear").disabled = $("mode").disabled = false;
    }
  }
}

$("capture").onclick = () => refresh("capture", { enabled: !active, mode: $("mode").value });
$("mode").onchange = () => refresh("capture", { enabled: !!active, mode: $("mode").value });
$("clear").onclick = () => $("confirm").showModal();
$("confirm").onclose = () => {
  if ($("confirm").returnValue === "clear") refresh("clear", { confirm: true });
  $("confirm").returnValue = "";
};
const filters = ["user", "group", "platform", "filter", "search", "sort"];
for (const k of filters)
  $(k).oninput = () => {
    pageSize = 60;
    $("events").scrollTop = 0;
    renderList();
  };
$("reset").onclick = () => {
  for (const k of filters) $(k).value = k === "sort" ? "time" : "";
  renderList();
};
$("layout").onchange = () => {
  collapsed.clear();
  redrawTree();
};
$("helpers").onchange = () => redrawTree();
$("expand").onclick = () => {
  collapsed.clear();
  draw();
};
$("collapse").onclick = () => {
  for (const node of nodes) {
    if (node.span.id && node.children.length) collapsed.add(node.span.id);
  }
  pick(0);
  draw();
};
$("fit").onclick = () => scale(1, 0, 0);
$("in").onclick = () => scale(zoom * 2);
$("out").onclick = () => scale(zoom / 2);
$("maximize").onclick = () => {
  const large = !$("trace").classList.contains("maximized");
  navigation.maximize(large);
  $("trace").classList.toggle("maximized", large);
  const controls = $("pin").parentElement;
  const anchor = large ? $("maximize") : $("out").parentElement;
  anchor.before(controls);
  $("maximize").textContent = large ? "还原面板" : "放大面板";
};
function resize(height) {
  $("trace").style.setProperty(
    "--detail",
    Math.max(150, Math.min($("trace").clientHeight - 220, height)) + "px",
  );
}
$("divider").onpointerdown = (e) => $("divider").setPointerCapture(e.pointerId);
$("divider").onpointermove = (e) => {
  if ($("divider").hasPointerCapture(e.pointerId))
    resize($("trace").getBoundingClientRect().bottom - e.clientY);
};
$("divider").onkeydown = (e) => {
  if (["ArrowUp", "ArrowDown"].includes(e.key))
    resize($("details").clientHeight + (e.key === "ArrowUp" ? 25 : -25));
};
new ResizeObserver(draw).observe(timeline);
async function poll() {
  if (!document.hidden) await refresh();
  setTimeout(poll, active || running.length ? 1200 : 4000);
}
try {
  await api.ready();
  poll();
} catch (e) {
  notify("请从 AstrBot WebUI 的插件页面打开事件追踪。");
}

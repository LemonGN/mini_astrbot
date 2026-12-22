// Time ranges use offsets in μs. Open ranges stop at this refresh's timestamp.
function union(ranges, start, end) {
  const merged = [];
  for (const [a, b] of [...ranges].sort(([a], [b]) => a - b)) {
    const left = Math.max(start, a);
    const right = Math.min(end, b ?? end);
    if (left >= right) continue;
    const last = merged.at(-1);
    if (last && left <= last[1]) last[1] = Math.max(last[1], right);
    else merged.push([left, right]);
  }
  return merged;
}

function invert(ranges, start, end) {
  const gaps = [];
  let cursor = start;
  for (const [a, b] of union(ranges, start, end)) {
    if (cursor < a) gaps.push([cursor, a]);
    cursor = b;
  }
  if (cursor < end) gaps.push([cursor, end]);
  return gaps;
}

export const lengthOf = (ranges) => ranges.reduce((sum, [a, b]) => sum + b - a, 0);

// Timing always follows execution, independently of how rows are grouped.
// Only pre-v2 records need to infer self time by subtracting children.
export function buildTree(doc, helpers, logical) {
  const nodes = doc.spans.map((span) => ({
    span,
    end: span.end ?? doc.info.duration,
    hidden: Boolean(span.helper && !helpers),
    children: [],
    calls: [],
    active: [],
    waits: [],
    pauses: [],
    links: [],
  }));
  for (const node of nodes) {
    const s = node.span;
    const parent = nodes[s.parent];
    if (parent) parent.calls.push([s.start, node.end]);
    node.owner = node.hidden ? parent.owner : node;
    const trigger = nodes[s.trigger];
    // Task roots are always independent. Even a causal link between
    // tasks must never extend a caller's lifetime or change its costs.
    const display = logical && trigger && trigger.span.task === s.task ? trigger : parent;
    if (!node.hidden && display) {
      node.parent = display.owner;
      node.parent.children.push(node);
    }
  }
  for (const node of nodes) {
    const { span: s, owner, end, calls } = node;
    const pauses = union(
      s.pauses.map((p) => [p.start, p.end]),
      s.start,
      end,
    );
    const waits = union(s.waits || [], s.start, end);
    const active = s.active
      ? union(s.active, s.start, end)
      : invert([...calls, ...pauses], s.start, end);
    node.costs = {
      total: end - s.start,
      self: lengthOf(active),
      paused: lengthOf(pauses),
      waiting: lengthOf(waits),
      calls: lengthOf(union(calls, s.start, end)),
    };
    // Helpers disappear only from the display. Their own time is charged to
    // the visible caller once, with raw per-function costs left untouched.
    owner.active.push(...active);
    owner.pauses.push(...pauses);
    owner.waits.push(...waits);
    if (s.taskRoot && node.hidden && owner === nodes[0]) {
      const promoted = owner.children.find((n) => n.span.task === s.task);
      if (promoted) node.owner = promoted;
    }
  }
  for (const node of nodes) {
    if (node.hidden) continue;
    const { span: s, end, parent } = node;
    for (const field of ["active", "waits", "pauses"]) {
      node[field] = union(node[field], s.start, end);
    }
    if (parent === nodes[0] && s.task != null)
      node.taskRoot = nodes.find((n) => n.span.taskRoot && n.span.task === s.task)?.span || s;
    node.children.sort((a, b) => a.span.start - b.span.start || a.span.id - b.span.id);
  }
  for (const link of doc.links || []) {
    const source = nodes[link.source]?.owner;
    const target = nodes[link.target]?.owner;
    if (!source || !target || source === target) continue;
    const edge = { link, source, target };
    source.links.push(edge);
    target.links.push(edge);
  }
  return nodes;
}

// Compute from all descendants, including grandchildren hidden by other
// folds. Never depend on the DOM or the descendant rows' open/closed state.
export function folded(node) {
  const ranges = [];
  function visit(row) {
    ranges.push(...row.active);
    for (const child of row.children) visit(child);
  }
  visit(node);
  return union(ranges, node.span.start, node.end);
}

export function intervals(node, closed) {
  const { span, end, waits, pauses, children } = node;
  const active = closed ? folded(node) : node.active;
  // On a folded row, only work and inactivity matter. On an open row
  // paint explicit waits and yields over the nested calls they explain.
  if (closed) return { active };
  const child = union(
    children.map((n) => [n.span.start, n.end]),
    span.start,
    end,
  );
  return { child, wait: waits, pause: pauses, active };
}

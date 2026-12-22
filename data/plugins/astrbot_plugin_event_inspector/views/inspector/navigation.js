export const gestures =
  "左侧滚轮上下滚动 · 右侧滚轮缩放时间轴 · Shift + 滚轮横移 · 中键拖动视图\n点击时间条定位到开始 · 拖动或按 ← → 在可见起止点间移动";

function boundary(row, edge) {
  return { id: row.id, edge, at: row[edge] };
}

// Points are in event time, independent of zoom or the CSS minimum bar width.
function nearestBoundary(points, time, direction = 0) {
  let best = null;
  let distance = Infinity;
  for (const point of points) {
    if (direction && (point.at - time) * direction <= 0) continue;
    const delta = Math.abs(point.at - time);
    if (delta < distance || (delta === distance && point.at < best.at)) {
      best = point;
      distance = delta;
    }
  }
  return best;
}

export function bindNavigation(view, zoomBy, onChange) {
  let chart, rows, total, ticks, readout, cursor, drag;
  let selected, panelPoints;
  let resetScroll = false;

  function mark(point) {
    const changed =
      point?.id !== selected?.id || point?.edge !== selected?.edge || point?.at !== selected?.at;
    selected = point;
    chart.classList.toggle("marked", point !== null);
    readout.hidden = point === null;
    if (changed) onChange(point);
    if (point === null) return;
    const position = (100 * point.at) / total + "%";
    cursor.style.setProperty("--at", position);
    ticks.style.setProperty("--at", position);
    readout.value = "+" + point.at / 1000 + " ms";
    readout.title = "距事件开始 " + point.at + " μs · ← → 切换时间点";
  }

  // Only collect on a new gesture. A running event can replace the entire
  // chart while dragging, so never reuse screen coordinates across redraws.
  function visiblePoints(axis) {
    const box = view.getBoundingClientRect();
    const bottom = box.top + view.clientHeight;
    const left = chart.querySelector(".names").getBoundingClientRect().right;
    const right = box.left + view.clientWidth;
    const points = [];
    for (const row of rows) {
      if (row.closed) continue;
      const rect = row.bar.getBoundingClientRect();
      if (rect.top >= bottom) break;
      if (rect.bottom <= axis.bottom) continue;
      for (const edge of ["start", "end"]) {
        const x = axis.left + (row[edge] / total) * axis.width;
        if (left <= x && x <= right) points.push(boundary(row, edge));
      }
    }
    return points;
  }

  function seek(clientX) {
    const axis = ticks.getBoundingClientRect();
    if (!axis.width) return;
    const points = drag ? (drag.points ??= visiblePoints(axis)) : visiblePoints(axis);
    const point = nearestBoundary(points, ((clientX - axis.left) * total) / axis.width);
    if (point && point.at !== selected?.at) mark(point);
  }

  function wheel(e) {
    if (!chart) return;
    if (e.ctrlKey) {
      e.preventDefault();
      return;
    }
    // Let the shared scroll container handle vertical scrolling over the tree.
    if (!e.shiftKey && (!e.deltaY || !onAxis(e))) return;
    e.preventDefault();
    const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? view.clientWidth : 1;
    if (e.shiftKey) {
      // Some browsers already map Shift + wheel to deltaX.
      view.scrollLeft += (e.deltaY || e.deltaX) * unit;
    } else {
      const left = chart.querySelector(".names").getBoundingClientRect().right;
      const delta = Math.max(-400, Math.min(400, e.deltaY * unit));
      zoomBy(2 ** (-delta / 400), Math.max(0, e.clientX - left));
    }
    if (drag) drag.points = null;
  }
  view.addEventListener("wheel", wheel, { passive: false });
  view.addEventListener("scroll", () => {
    if (drag) drag.points = null;
  });

  function onAxis(e) {
    return (
      e.target.closest(".chart") &&
      !e.target.closest(".names") &&
      e.clientX >= chart.querySelector(".names").getBoundingClientRect().right
    );
  }

  view.addEventListener("pointerdown", (e) => {
    if (drag || !chart || e.pointerType === "touch") return;
    const pan = e.button === 1;
    if (!pan && (e.button !== 0 || !onAxis(e))) return;
    drag = {
      id: e.pointerId,
      pan,
      x: e.clientX,
      y: e.clientY,
      left: view.scrollLeft,
      top: view.scrollTop,
    };
    if (pan) {
      e.preventDefault();
      view.classList.add("panning");
      view.setPointerCapture(e.pointerId);
    }
  });
  view.addEventListener("auxclick", (e) => {
    if (e.button === 1) e.preventDefault();
  });
  view.addEventListener("pointermove", (e) => {
    if (drag?.id !== e.pointerId) return;
    const dx = e.clientX - drag.x;
    const dy = e.clientY - drag.y;
    if (drag.pan) {
      view.scrollTo(drag.left - dx, drag.top - dy);
      return;
    }
    // Leave ordinary clicks on the row (including yield snapshots). Once a
    // drag starts, capture on the stable viewport so no row receives a click.
    if (!drag.moved) {
      if (Math.abs(dx) < 3) return;
      drag.moved = true;
      view.setPointerCapture(e.pointerId);
      view.classList.add("seeking");
    }
    seek(e.clientX);
  });
  function stop() {
    drag = null;
    view.classList.remove("panning", "seeking");
  }
  for (const type of ["pointerup", "pointercancel", "lostpointercapture", "pointerleave"]) {
    view.addEventListener(type, (e) => {
      if (drag?.id === e.pointerId && !view.hasPointerCapture(e.pointerId)) stop();
    });
  }
  window.addEventListener("blur", stop);
  view.addEventListener("click", (e) => {
    if (e.button !== 0 || !onAxis(e)) return;
    const bar = e.target.closest(".bar");
    if (!bar) return seek(e.clientX);
    const row = rows.find((item) => item.bar === bar);
    if (!row) return;
    // An explicit click refers to that exact call, even with coincident
    // timestamps or when only part of a zoomed bar is in view.
    const point = boundary(row, "start");
    point.folded = row.closed;
    mark(point);
    const x = (ticks.clientWidth * point.at) / total;
    if (x < view.scrollLeft) view.scrollLeft = x - 16;
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    if (
      e.defaultPrevented ||
      e.isComposing ||
      e.ctrlKey ||
      e.altKey ||
      e.metaKey ||
      e.shiftKey ||
      !chart ||
      view.closest("[hidden]") ||
      (!view.clientWidth && !panelPoints) ||
      drag ||
      e.target.isContentEditable ||
      e.target.closest("input:not([type=checkbox]), select, textarea, dialog, [role=textbox]")
    )
      return;
    e.preventDefault();
    const direction = e.key === "ArrowRight" ? 1 : -1;
    const at = selected?.at ?? (direction > 0 ? -1 : total + 1);
    const points = panelPoints ?? visiblePoints(ticks.getBoundingClientRect());
    const point = nearestBoundary(points, at, direction);
    if (point) mark(point);
  });

  return {
    maximize(large) {
      // Keep the same stepping range when the details panel covers the chart.
      panelPoints = large ? visiblePoints(ticks.getBoundingClientRect()) : null;
    },
    reset() {
      stop();
      selected = null;
      panelPoints = null;
      resetScroll = true;
    },
    update(element, boundaries, duration) {
      chart = element;
      rows = boundaries;
      total = duration;
      ticks = chart.querySelector(".ticks");
      readout = chart.querySelector(".time-readout");
      cursor = chart.querySelector(".time-cursor");
      if (resetScroll) view.scrollTo(0, 0);
      resetScroll = false;
      if (drag) drag.points = null;
      // Panning keeps the selected event time. Re-snap only if the endpoint
      // vanished after a fold, a layout change or a live refresh.
      const row = selected && rows.find((r) => r.id === selected.id);
      if (row && (!row.closed || selected.folded)) {
        mark({ ...boundary(row, selected.edge), folded: row.closed });
      } else {
        mark(nearestBoundary(visiblePoints(ticks.getBoundingClientRect()), selected?.at ?? 0));
      }
    },
  };
}

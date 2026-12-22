export const $ = (id) => document.getElementById(id);
export function el(tag, cls, text) {
  const element = document.createElement(tag);
  if (cls) element.className = cls;
  if (text != null) element.textContent = text;
  return element;
}
export function button(text, cls, action) {
  const b = el("button", cls, text);
  b.onclick = action;
  return b;
}
export function select(options, value, label, action) {
  const input = el("select");
  for (const [id, name] of options) input.add(new Option(name, id));
  input.value = String(value);
  input.setAttribute("aria-label", label);
  input.onchange = () => action(input.value);
  return input;
}
export const labels = {
  running: "处理中",
  ok: "完成",
  stopped: "已拦截",
  error: "异常",
  cancelled: "已取消",
  closed: "已关闭",
  rejected: "已拒绝",
};
export function duration(us) {
  if (us < 1000) return Math.round(us) + " μs";
  if (us < 1000000) return +(us / 1000).toFixed(us < 10000 ? 2 : 1) + " ms";
  return +(us / 1000000).toFixed(3) + " s";
}
export function stamp(epoch) {
  return new Date(epoch * 1000).toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}
export const kinds = {
  event: "消息事件",
  bus: "分发",
  pipeline: "管道",
  stage: "阶段",
  handler: "插件处理器",
  turn: "Agent",
  runner: "Runner",
  step: "轮次",
  llm: "模型请求",
  tool: "工具调用",
  helper: "框架辅助函数",
  producer: "Agent 步骤执行",
  send: "平台发送",
};

export const relations = { task: "任务", output: "输出", request: "请求" };

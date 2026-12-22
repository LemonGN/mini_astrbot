// 【第三次调整】新增插件实验、注册目录和目标会话选择，保留原有收发与并发实验。
import { lessons, filterLabels, hookLabels } from "./learning.js";

const sessions = new Map();
const requests = new Map();
const clientId = crypto.randomUUID();
const connection = document.querySelector("#connection");
const experimentButton = document.querySelector("#experiment-button");
const pageError = document.querySelector("#page-error");
// 【第三次调整】读取服务端嵌入的注册快照，不在前端写死插件目录。
const catalog = JSON.parse(document.querySelector("#learning-catalog").textContent);
const learningSession = document.querySelector("#learning-session");
const learningStatus = document.querySelector("#learning-status");
let submittingScenario = false;
let cursor = 0;
let sequence = 0;
let groupCount = 0;
let connected = false;

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function messageImage(url, description) {
  const image = element("img", "message-image");
  image.alt = description;
  image.referrerPolicy = "no-referrer";
  image.src = url;
  return image;
}

function refreshStats() {
  const active = [...requests.values()].filter((item) => !item.finished);
  document.querySelector("#session-count").textContent = sessions.size;
  document.querySelector("#pending-count").textContent = active.length;
  document.querySelector("#completed-count").textContent = requests.size - active.length;
  experimentButton.disabled = !connected || active.length > 0 || submittingScenario;
  // 【第三次调整】提交实验期间或示例插件未加载时，统一禁用相应运行按钮。
  document.querySelectorAll("[data-run-lesson]").forEach((button) => {
    button.disabled = !connected || active.length > 0 || submittingScenario || button.dataset.available !== "true";
  });
  for (const session of sessions.values()) {
    const count = active.filter((item) => item.sessionId === session.id).length;
    session.state.textContent = count ? `${count} 条处理中` : "空闲";
    session.card.querySelectorAll("button").forEach((button) => { button.disabled = !connected; });
  }
}

function addLog(item, update) {
  document.querySelector("#empty-timeline").hidden = true;
  const row = element("tr", update.error ? "failed" : update.type);
  const labels = { queued: "已入队", reply: "收到回复", completed: "已完成", error: "发送失败" };
  // 【第三次调整】停止标志改显示为已停止传播，不再一律误认为忽略了空消息。
  const label = update.error ? `失败：${update.error}` : (update.stopped ? "已停止传播" : labels[update.type]);
  // 【第四次调整】完成通知携带阶段轨迹，在状态列保留实际顺序并提供展开入口。
  for (const value of [`${(update.elapsed_ms ?? 0).toFixed(1)} ms`, item.sessionId, item.text]) {
    row.append(element("td", "", value));
  }
  const status = element("td", "", label);
  if (update.stages?.length) {
    const trace = element("details", "");
    const list = element("ol", "");
    for (const stage of update.stages) list.append(element("li", "", stage));
    trace.append(element("summary", "", "阶段轨迹"), list);
    status.append(trace);
  }
  row.append(status);
  document.querySelector("#timeline-body").append(row);
  const container = document.querySelector(".timeline-wrap");
  container.scrollTop = container.scrollHeight;
}

async function sendMessage(sessionId, text, image) {
  if (!connected || (!text.trim() && !image)) return false;
  const session = sessions.get(sessionId);
  session.messages.querySelector(".session-empty")?.remove();
  const group = element("div", "request-group");
  const member = session.member?.value;
  const mention = session.mention?.checked;
  const label = member ? `${catalog.group_members[member]} · ${mention ? "@机器人 " : ""}` : "";
  const bubble = element("div", "user-message", label + text);
  if (image) bubble.append(messageImage(URL.createObjectURL(image), image.name));
  group.append(bubble);
  const badge = element("span", "request-status", "正在提交…");
  group.append(badge);
  session.messages.append(group);
  session.messages.scrollTop = session.messages.scrollHeight;
  const requestId = `${clientId}-${++sequence}`;
  const item = { sessionId, text: [label + text, image && `[图片] ${image.name}`].filter(Boolean).join(" "), group, badge, finished: false };
  requests.set(requestId, item);
  refreshStats();
  try {
    const fields = { client_id: clientId, request_id: requestId, session_id: sessionId, text };
    if (member) {
      fields.group_member = member;
      fields.mention_bot = mention ? "1" : "0";
    }
    const request = { method: "POST" };
    if (image) {
      const form = new FormData();
      for (const [key, value] of Object.entries(fields)) form.append(key, value);
      form.append("image", image);
      request.body = form;
    } else {
      request.headers = { "Content-Type": "application/json" };
      request.body = JSON.stringify(fields);
    }
    const response = await fetch("/api/messages", request);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "消息提交失败");
    return true;
  } catch (error) {
    item.finished = true;
    badge.textContent = `发送失败：${error.message}`;
    badge.className = "request-status failed";
    addLog(item, { type: "error", error: error.message });
    refreshStats();
    return false;
  }
}

function addSession(id, isGroup = false) {
  const card = element("article", "session");
  const header = element("header", "session-header");
  const title = element("div", "session-title");
  const name = `${isGroup ? "群聊" : "会话"} ${id}`;
  const umo = `web:${isGroup ? "GroupMessage" : "FriendMessage"}:${id}`;
  title.append(element("h3", "", name), element("small", "", umo));
  const state = element("span", "session-state", "空闲");
  header.append(element("span", "session-avatar", id), title, state);
  const messages = element("div", "messages");
  messages.setAttribute("role", "log");
  messages.setAttribute("aria-label", `会话 ${id} 的消息`);
  const empty = element("div", "session-empty");
  const hint = isGroup
    ? "切换成员模拟群聊。勾选 @机器人 再发送，才会触发默认模型回复。\n斜杠命令可直接发送。"
    : "从上方选择插件实验，或试试下方快捷命令。\n也可以输入普通消息，与当前模型聊天。";
  empty.append(element("span", "", "↗"), element("p", "", hint));
  messages.append(empty);
  const form = element("form", "composer");
  let member, mention;
  if (isGroup) {
    const controls = element("div", "group-controls");
    const speaker = element("label", "session-picker", "发言人");
    member = element("select", "");
    for (const [key, nickname] of Object.entries(catalog.group_members)) {
      member.add(new Option(nickname, key));
    }
    speaker.append(member);
    const wake = element("label", "session-picker");
    mention = element("input", "");
    mention.type = "checkbox";
    wake.append(mention, "@机器人");
    const settings = element("small", "", `群聊上下文${catalog.group_context ? "已开启" : "已关闭"} · 消息存档${catalog.group_history ? "已开启" : "已关闭"}`);
    settings.title = "在 data/cmd_config.json 的 provider_ltm_settings 中设置，重启后生效";
    controls.append(speaker, wake, settings);
    form.append(controls);
  }
  const shortcuts = element("div", "shortcuts");
  // 【第三次调整】快捷入口加入已加载示例插件的命令，与实验卡片共用数据。
  const imageCommand = catalog.plugins.some((plugin) => plugin.name === "image_reply") ? ["/image"] : [];
  for (const command of ["/helloworld", ...imageCommand, ...lessons.filter((lesson) => catalog.plugins.some((plugin) => plugin.name === lesson.plugin)).map((lesson) => lesson.commands[0]), "/sid", "/reset", "/help"]) {
    const shortcut = element("button", "shortcut", command);
    shortcut.type = "button";
    shortcut.addEventListener("click", () => sendMessage(id, command));
    shortcuts.append(shortcut);
  }
  const inputRow = element("div", "input-row");
  const input = element("textarea", "");
  input.rows = 2;
  input.maxLength = 4000;
  input.placeholder = "输入消息，Enter 发送，Shift+Enter 换行";
  input.setAttribute("aria-label", `向会话 ${id} 发送消息`);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  const send = element("button", "button primary send", "发送 ↑");
  send.type = "submit";
  const fileInput = element("input", "");
  fileInput.type = "file";
  fileInput.accept = "image/png,image/jpeg,image/gif,image/webp";
  fileInput.hidden = true;
  const attach = element("button", "button secondary attach", "选图");
  attach.type = "button";
  attach.setAttribute("aria-label", "选择图片附件");
  attach.addEventListener("click", () => fileInput.click());
  const attachment = element("div", "attachment");
  const attachmentName = element("span", "");
  const remove = element("button", "button quiet", "移除");
  remove.type = "button";
  remove.addEventListener("click", () => {
    fileInput.value = "";
    attachment.hidden = true;
    attach.focus();
  });
  const attachmentError = element("p", "attachment-error");
  attachmentError.setAttribute("role", "status");
  attachment.hidden = true;
  attachment.append(attachmentName, remove);
  fileInput.addEventListener("change", () => {
    const image = fileInput.files[0];
    attachmentError.textContent = "";
    if (image && image.size > catalog.max_image_bytes) {
      attachmentError.textContent = `单张图片不能超过 ${catalog.max_image_bytes / 1024 ** 2} MiB。`;
      fileInput.value = "";
    }
    attachment.hidden = !fileInput.files.length;
    attachmentName.textContent = fileInput.files[0]?.name ?? "";
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const image = fileInput.files[0];
    if (!connected || (!input.value.trim() && !image)) return;
    if (image && input.value.trimStart().startsWith("/")) {
      attachmentError.textContent = "图片可以配普通消息发送。请单独提交斜杠命令。";
      return;
    }
    sendMessage(id, input.value, image);
    input.value = "";
    fileInput.value = "";
    attachment.hidden = true;
    attachmentError.textContent = "";
    input.focus();
  });
  inputRow.append(input, fileInput, attach, send);
  form.append(shortcuts, attachment, attachmentError, inputRow);
  card.append(header, messages, form);
  document.querySelector("#sessions").append(card);
  sessions.set(id, { id, card, messages, state, input, member, mention });
  // 【第三次调整】新建会话同步进入实验目标选择框。
  const option = element("option", "", name);
  option.value = id;
  learningSession.append(option);
  refreshStats();
}

async function poll() {
  try {
    const response = await fetch(`/api/updates?client_id=${clientId}&after=${cursor}`, { cache: "no-store" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "服务连接失败");
    for (const update of data.updates) {
      const item = requests.get(update.request_id);
      if (!item) continue;
      if (update.type === "queued") {
        item.badge.textContent = "已入队，等待处理或回复…";
      } else if (update.type === "reply") {
        const bubble = element("div", "bot-message", update.parts ? undefined : update.text);
        for (const part of update.parts ?? []) {
          bubble.append(part.type === "image" ? messageImage(part.url, "机器人发送的图片") : `${part.text} `);
        }
        item.group.append(bubble);
        item.badge.textContent = "回复中…";
        const session = sessions.get(item.sessionId);
        session.messages.scrollTop = session.messages.scrollHeight;
      } else if (update.type === "completed") {
        item.finished = true;
        item.badge.className = `request-status ${update.error ? "failed" : "done"}`;
        // 【第三次调整】会话内的完成提示同步区分正常完成、停止传播和失败。
        const state = update.stopped ? "已停止传播" : "已完成";
        item.badge.textContent = update.error ? `失败：${update.error}` : `${state} · ${update.elapsed_ms.toFixed(1)} ms`;
      }
      addLog(item, update);
    }
    cursor = data.cursor;
    connected = true;
    connection.textContent = "本地服务已连接";
    connection.className = "connection online";
    pageError.hidden = true;
  } catch (error) {
    connected = false;
    connection.textContent = "连接中断，正在重试";
    connection.className = "connection";
    pageError.textContent = "暂时无法连接本地服务。请确认启动程序的终端仍在运行；连接恢复后会继续读取时间线。";
    pageError.hidden = false;
  }
  refreshStats();
  setTimeout(poll, connected ? 150 : 1500);
}

document.querySelector("#add-session").addEventListener("click", () => addSession(`S${sessions.size + 1}`));
document.querySelector("#add-group").addEventListener("click", () => {
  const id = `G${++groupCount}`;
  addSession(id, true);
  learningSession.value = id;
  sessions.get(id).input.focus();
});
document.querySelector("#clear-timeline").addEventListener("click", () => {
  document.querySelector("#timeline-body").replaceChildren();
  document.querySelector("#empty-timeline").hidden = false;
});
experimentButton.addEventListener("click", async () => {
  // 只等待入队，不等待完成；既保持提交顺序，也让不同会话能交错处理。
  // 【第三次调整】并发实验增加提交状态保护，仍只等待入队而不等待处理完成。
  if (experimentButton.disabled) return;
  submittingScenario = true;
  refreshStats();
  try {
    if (!await sendMessage("A", "/helloworld")) return;
    if (!await sendMessage("A", "/sid")) return;
    await sendMessage("B", "/sid");
  } finally {
    submittingScenario = false;
    refreshStats();
  }
});

// 统一处理实验卡片与插件目录的填入操作，填入不会触发模型请求或修改配置。
// 【第三次调整】统一处理填入命令：只编辑输入框，不提交模型请求或配置命令。
document.querySelector("main").addEventListener("click", (event) => {
  const button = event.target.closest("[data-fill-command]");
  if (!button || button.disabled) return;
  const session = sessions.get(learningSession.value);
  session.input.value = button.dataset.fillCommand;
  session.input.focus();
  session.card.scrollIntoView({ block: "nearest" });
  learningStatus.textContent = `已填入会话 ${session.id}，修改参数后点击发送。`;
});

// 【第三次调整】新增四个学习实验，显示当前模型、预期现象、源码位置和运行入口。
function renderLearning() {
  document.querySelector("#model-notice").textContent = `当前模型：${catalog.model ?? catalog.provider}。模型与工具实验会请求当前配置的模型。`;
  for (const lesson of lessons) {
    const available = catalog.plugins.some((plugin) => plugin.name === lesson.plugin);
    const card = element("article", "lesson");
    card.dataset.lesson = lesson.id;
    const heading = element("div", "lesson-heading");
    heading.append(element("span", "lesson-label", lesson.label));
    heading.append(element("span", "lesson-mode", lesson.usesModel ? "模型请求" : "纯插件"));
    card.append(heading, element("h3", "", lesson.title), element("p", "lesson-description", lesson.description));
    const commands = element("div", "lesson-commands");
    for (const command of lesson.commands) commands.append(element("code", "", command));
    const expected = element("p", "lesson-expected", lesson.expected);
    const source = element("small", "lesson-source", `源码：data/plugins/${lesson.source}`);
    const actions = element("div", "lesson-actions");
    const fill = element("button", "button secondary", "填入会话");
    fill.type = "button";
    fill.disabled = !available;
    fill.dataset.fillCommand = lesson.commands[0];
    const run = element("button", "button primary", available ? "运行示例 ↗" : "插件未加载");
    run.type = "button";
    run.dataset.runLesson = lesson.id;
    run.dataset.available = String(available);
    run.disabled = true;
    run.addEventListener("click", async () => {
      if (run.disabled) return;
      const target = learningSession.value;
      submittingScenario = true;
      learningStatus.textContent = `正在向会话 ${target} 提交「${lesson.title}」，请在会话和时间线查看结果。`;
      refreshStats();
      try {
        for (const command of lesson.commands) {
          if (!await sendMessage(target, command)) {
            learningStatus.textContent = "示例提交中断，请查看会话中的失败提示。";
            break;
          }
        }
      } finally {
        submittingScenario = false;
        refreshStats();
      }
    });
    actions.append(fill, run);
    card.append(commands, expected, source, actions);
    document.querySelector("#lessons").append(card);
  }
}

// 【第三次调整】新增实际插件目录，展示命令、参数、过滤器、钩子与模型工具。
function renderCatalog() {
  document.querySelector("#plugin-count").textContent = catalog.plugins.length;
  document.querySelector("#browser-identity").textContent = `${catalog.sender_id} · ${catalog.is_admin ? "管理员" : "普通成员"}`;
  if (!catalog.plugins.length) {
    document.querySelector("#plugin-catalog").append(element("p", "workspace-note", "本次启动没有可展示的插件声明。"));
  }
  for (const plugin of catalog.plugins) {
    const details = element("details", "plugin");
    const summary = element("summary", "plugin-heading");
    const name = element("span", "plugin-name", plugin.name);
    name.append(element("small", "", plugin.version ? `v${plugin.version}` : "内置插件"));
    summary.append(name, element("span", "plugin-counts", `${plugin.commands.length} 命令 · ${plugin.listeners.length} 监听 · ${plugin.hooks.length} 钩子 · ${plugin.tools.length} 工具`));
    const content = element("div", "plugin-content");
    if (plugin.desc) content.append(element("p", "plugin-description", plugin.desc));
    if (plugin.configurable) content.append(element("p", "plugin-config", "支持 _conf_schema.json 与 save_config()，具体配置入口由插件提供。"));
    for (const command of plugin.commands) {
      const row = element("div", "catalog-command");
      row.append(element("code", "command-usage", command.usage));
      if (command.names.length > 1) row.append(element("small", "command-aliases", `别名：${command.names.slice(1).join("、")}`));
      const filters = command.filters.map((name) => filterLabels[name] || `自定义：${name}`);
      row.append(element("small", "command-filters", `${filters.join(" + ")} · 优先级 ${command.priority}`));
      const fill = element("button", "button quiet", "填入用法");
      fill.type = "button";
      fill.dataset.fillCommand = command.usage;
      row.append(fill);
      content.append(row);
    }
    for (const listener of plugin.listeners) {
      content.append(element("p", "catalog-listener", `监听器 ${listener.handler} · ${listener.filters.map((name) => filterLabels[name] || `自定义：${name}`).join(" + ")} · 优先级 ${listener.priority}`));
    }
    if (plugin.hooks.length) {
      const hooks = element("ul", "catalog-hooks");
      for (const hook of plugin.hooks) hooks.append(element("li", "", hookLabels[hook] || hook));
      content.append(hooks);
    }
    for (const tool of plugin.tools) {
      const row = element("div", "catalog-tool");
      row.append(element("strong", "", `工具 · ${tool.name}`), element("p", "", tool.description));
      content.append(row);
    }
    details.append(summary, content);
    document.querySelector("#plugin-catalog").append(details);
  }
}

renderLearning();
renderCatalog();
addSession("A");
addSession("B");
poll();

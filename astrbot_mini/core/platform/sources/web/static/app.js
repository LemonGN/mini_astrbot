const sessions = new Map();
const requests = new Map();
const clientId = crypto.randomUUID();
const connection = document.querySelector("#connection");
const experimentButton = document.querySelector("#experiment-button");
const pageError = document.querySelector("#page-error");
let cursor = 0;
let sequence = 0;
let connected = false;

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function refreshStats() {
  const active = [...requests.values()].filter((item) => !item.finished);
  document.querySelector("#session-count").textContent = sessions.size;
  document.querySelector("#pending-count").textContent = active.length;
  document.querySelector("#completed-count").textContent = requests.size - active.length;
  experimentButton.disabled = !connected || active.length > 0;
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
  const label = update.error ? `失败：${update.error}` : (update.stopped ? "已忽略空消息" : labels[update.type]);
  for (const value of [`${(update.elapsed_ms ?? 0).toFixed(1)} ms`, item.sessionId, item.text, label]) {
    row.append(element("td", "", value));
  }
  document.querySelector("#timeline-body").append(row);
  const container = document.querySelector(".timeline-wrap");
  container.scrollTop = container.scrollHeight;
}

async function sendMessage(sessionId, text) {
  if (!connected || !text.trim()) return false;
  const session = sessions.get(sessionId);
  session.messages.querySelector(".session-empty")?.remove();
  const group = element("div", "request-group");
  group.append(element("div", "user-message", text));
  const badge = element("span", "request-status", "正在提交…");
  group.append(badge);
  session.messages.append(group);
  session.messages.scrollTop = session.messages.scrollHeight;
  const requestId = `${clientId}-${++sequence}`;
  const item = { sessionId, text, group, badge, finished: false };
  requests.set(requestId, item);
  refreshStats();
  try {
    const response = await fetch("/api/messages", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ client_id: clientId, request_id: requestId, session_id: sessionId, text }),
    });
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

function addSession(id) {
  const card = element("article", "session");
  const header = element("header", "session-header");
  const title = element("div", "session-title");
  title.append(element("h3", "", `会话 ${id}`), element("small", "", `web:FriendMessage:${id}`));
  const state = element("span", "session-state", "空闲");
  header.append(element("span", "session-avatar", id), title, state);
  const messages = element("div", "messages");
  messages.setAttribute("role", "log");
  messages.setAttribute("aria-label", `会话 ${id} 的消息`);
  const empty = element("div", "session-empty");
  empty.append(element("span", "", "↗"), element("p", "", "试试 /helloworld，观察三条回复。\n也可以输入普通消息，与当前模型聊天。"));
  messages.append(empty);
  const form = element("form", "composer");
  const shortcuts = element("div", "shortcuts");
  for (const command of ["/helloworld", "/sid", "/reset"]) {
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
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!connected || !input.value.trim()) return;
    sendMessage(id, input.value);
    input.value = "";
    input.focus();
  });
  inputRow.append(input, send);
  form.append(shortcuts, inputRow);
  card.append(header, messages, form);
  document.querySelector("#sessions").append(card);
  sessions.set(id, { id, card, messages, state });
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
        item.group.append(element("div", "bot-message", update.text));
        item.badge.textContent = "回复中…";
        const session = sessions.get(item.sessionId);
        session.messages.scrollTop = session.messages.scrollHeight;
      } else if (update.type === "completed") {
        item.finished = true;
        item.badge.className = `request-status ${update.error ? "failed" : "done"}`;
        item.badge.textContent = update.error ? `失败：${update.error}` : `已完成 · ${update.elapsed_ms.toFixed(1)} ms`;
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
document.querySelector("#clear-timeline").addEventListener("click", () => {
  document.querySelector("#timeline-body").replaceChildren();
  document.querySelector("#empty-timeline").hidden = false;
});
experimentButton.addEventListener("click", async () => {
  // Await acceptance, not completion, so same-session submission order is stable.
  if (!await sendMessage("A", "/helloworld")) return;
  if (!await sendMessage("A", "/sid")) return;
  await sendMessage("B", "/sid");
});
addSession("A");
addSession("B");
poll();

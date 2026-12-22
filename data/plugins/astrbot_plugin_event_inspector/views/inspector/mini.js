// Supply the original inspector page with the Mini Flask transport.
async function request(path, options) {
  const response = await fetch("./api/" + path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || response.statusText);
  return data;
}

window.AstrBotPluginView = {
  ready: () => Promise.resolve(),
  apiGet(path, params) {
    const query = new URLSearchParams(params).toString();
    return request(query ? path + "?" + query : path);
  },
  apiPost(path, body) {
    return request(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  },
};

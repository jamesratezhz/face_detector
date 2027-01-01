"use strict";

const el = (id) => document.getElementById(id);

const state = {
  serverId: null,
  revision: -1,
  listening: false,
  starting: false,
  localDirty: false,
  notesKey: "",
  saveTimer: null,
};

function setStatus(text, kind) {
  el("status-text").textContent = text;
  const dot = el("status-dot");
  dot.className = "dot" + (kind && kind !== "idle" ? " " + kind : "");
}

function updateListenButton() {
  const btn = el("listen");
  if (state.starting) {
    btn.textContent = "Starting…";
    btn.disabled = true;
    btn.className = "btn primary";
  } else if (state.listening) {
    btn.textContent = "■ Stop Listening";
    btn.disabled = false;
    btn.className = "btn danger";
  } else {
    btn.textContent = "● Start Listening";
    btn.disabled = false;
    btn.className = "btn primary";
  }
}

function syncSelect(select, options, value) {
  const key = options.join("|");
  if (select.dataset.key !== key) {
    select.innerHTML = "";
    for (const option of options) {
      const node = document.createElement("option");
      node.value = option;
      node.textContent = option;
      select.appendChild(node);
    }
    select.dataset.key = key;
  }
  if (value && select.value !== value) {
    select.value = value;
  }
}

function syncDeviceSelect(devices, selected) {
  const select = el("device");
  const key = JSON.stringify(devices);
  if (select.dataset.key !== key) {
    select.innerHTML = "";
    const def = document.createElement("option");
    def.value = "";
    def.textContent = "System default";
    select.appendChild(def);
    for (const device of devices) {
      const node = document.createElement("option");
      node.value = String(device.id);
      node.textContent = device.id + ": " + device.name;
      select.appendChild(node);
    }
    select.dataset.key = key;
  }
  const want = selected === null || selected === undefined ? "" : String(selected);
  if (select.value !== want) {
    select.value = want;
  }
}

function renderNotes(notes, current) {
  const list = el("notes");
  list.innerHTML = "";
  if (!notes.length) {
    const empty = document.createElement("li");
    empty.className = "empty";
    empty.textContent = "No saved notes yet";
    list.appendChild(empty);
    return;
  }
  for (const note of notes) {
    const item = document.createElement("li");
    if (note.id === current) {
      item.classList.add("active");
    }

    const title = document.createElement("span");
    title.className = "title";
    title.textContent = note.title;

    const meta = document.createElement("span");
    meta.className = "meta";
    const time = document.createElement("span");
    time.textContent = note.modified;
    const del = document.createElement("button");
    del.type = "button";
    del.className = "del";
    del.textContent = "Delete";
    del.addEventListener("click", (event) => {
      event.stopPropagation();
      deleteNote(note.id);
    });
    meta.appendChild(time);
    meta.appendChild(del);

    item.appendChild(title);
    item.appendChild(meta);
    item.addEventListener("click", () => openNote(note.id));
    list.appendChild(item);
  }
}

function applyState(data) {
  if (data.server_id !== state.serverId) {
    state.serverId = data.server_id;
    state.revision = -1;
    state.notesKey = "";
  }
  if (data.revision < state.revision) {
    return;
  }
  state.revision = data.revision;

  state.listening = Boolean(data.listening);
  state.starting = Boolean(data.starting);

  syncSelect(el("engine"), data.engines, data.engine);
  syncDeviceSelect(data.devices, data.device);
  setStatus(data.status.text, data.status.state);
  updateListenButton();

  const editor = el("editor");
  editor.readOnly = state.listening || state.starting;
  if (!state.localDirty && editor.value !== data.text) {
    editor.value = data.text;
    editor.scrollTop = editor.scrollHeight;
  }

  const notesKey = JSON.stringify(data.notes) + "|" + data.current;
  if (notesKey !== state.notesKey) {
    state.notesKey = notesKey;
    renderNotes(data.notes, data.current);
  }
}

async function request(url, body) {
  const options = { cache: "no-store" };
  if (body !== undefined) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  const response = await fetch(url, options);
  if (!response.ok) {
    throw new Error("HTTP " + response.status);
  }
  return response.json();
}

async function post(url, body) {
  try {
    const data = await request(url, body || {});
    applyState(data);
    return data;
  } catch (error) {
    setStatus("Request failed — is the server running?", "error");
    return null;
  }
}

async function sendText() {
  const text = el("editor").value;
  try {
    const data = await request("api/note/text", { text });
    state.localDirty = false;
    applyState(data);
  } catch (error) {
    // Keep localDirty set so the next edit retries.
  }
}

async function flushText() {
  if (!state.localDirty) {
    return;
  }
  clearTimeout(state.saveTimer);
  await sendText();
}

async function openNote(id) {
  await flushText();
  await post("api/note/open", { id });
}

async function deleteNote(id) {
  if (!window.confirm("Delete this note?")) {
    return;
  }
  await post("api/note/delete", { id });
}

async function poll() {
  try {
    const data = await request("api/state");
    applyState(data);
  } catch (error) {
    setStatus("Connection lost — retrying…", "error");
  } finally {
    window.setTimeout(poll, 500);
  }
}

el("listen").addEventListener("click", async () => {
  if (state.listening || state.starting) {
    await post("api/listen/stop");
    return;
  }
  const deviceValue = el("device").value;
  await post("api/listen/start", {
    engine: el("engine").value,
    device: deviceValue === "" ? null : Number(deviceValue),
  });
});

el("save").addEventListener("click", async () => {
  await flushText();
  await post("api/note/save");
});

el("new-note").addEventListener("click", async () => {
  await flushText();
  await post("api/note/new");
});

el("engine").addEventListener("change", () => {
  post("api/settings", { engine: el("engine").value });
});

el("device").addEventListener("change", () => {
  const value = el("device").value;
  post("api/settings", { device: value === "" ? null : Number(value) });
});

el("editor").addEventListener("input", () => {
  state.localDirty = true;
  clearTimeout(state.saveTimer);
  state.saveTimer = window.setTimeout(sendText, 400);
});

poll();

"use strict";

const el = (id) => document.getElementById(id);
const { TARGET_RATE, FRAME_SAMPLES, Resampler, BrowserVAD, floatToPcm16 } = window.VoiceAudio;

const state = {
  serverId: null,
  revision: -1,
  listening: false,
  starting: false,
  localCapturing: false,
  localDirty: false,
  notesKey: "",
  saveTimer: null,
};

let capture = null;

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

async function refreshDevices() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) {
    return;
  }
  try {
    const devices = await navigator.mediaDevices.enumerateDevices();
    const inputs = devices.filter((device) => device.kind === "audioinput");
    const select = el("device");
    const current = select.value;
    select.innerHTML = "";
    const def = document.createElement("option");
    def.value = "";
    def.textContent = "Default microphone";
    select.appendChild(def);
    inputs.forEach((device, index) => {
      const node = document.createElement("option");
      node.value = device.deviceId;
      node.textContent = device.label || "Microphone " + (index + 1);
      select.appendChild(node);
    });
    if (current && Array.from(select.options).some((option) => option.value === current)) {
      select.value = current;
    }
  } catch (error) {
    // Device labels are unavailable until microphone permission is granted.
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
  if (state.localCapturing && !state.listening) {
    stopCapture();
    state.localCapturing = false;
  }

  syncSelect(el("engine"), data.engines, data.engine);
  setStatus(data.status.text, data.status.state);
  updateListenButton();

  const editor = el("editor");
  editor.readOnly = state.listening;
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

async function startCapture() {
  if (!window.isSecureContext) {
    throw new Error("Microphone requires HTTPS (or localhost).");
  }
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    throw new Error("This browser does not support microphone capture.");
  }

  const deviceId = el("device").value;
  const constraints = {
    audio: {
      channelCount: 1,
      echoCancellation: true,
      noiseSuppression: true,
    },
  };
  if (deviceId) {
    constraints.audio.deviceId = { exact: deviceId };
  }
  const stream = await navigator.mediaDevices.getUserMedia(constraints);

  let context;
  try {
    context = new AudioContext({ sampleRate: TARGET_RATE });
  } catch (error) {
    context = new AudioContext();
  }
  if (context.state === "suspended") {
    await context.resume();
  }
  const resampler =
    context.sampleRate === TARGET_RATE ? null : new Resampler(context.sampleRate, TARGET_RATE);
  const source = context.createMediaStreamSource(stream);
  const processor = context.createScriptProcessor(4096, 1, 1);
  const sink = context.createGain();
  sink.gain.value = 0;
  source.connect(processor);
  processor.connect(sink);
  sink.connect(context.destination);

  const vad = new BrowserVAD();
  const queue = [];
  let sending = false;
  let carry = new Float32Array(0);

  const sendLoop = async () => {
    if (sending) {
      return;
    }
    sending = true;
    while (queue.length) {
      const pcm = queue.shift();
      try {
        await fetch("api/transcribe", {
          method: "POST",
          headers: {
            "Content-Type": "application/octet-stream",
            "X-Sample-Rate": String(TARGET_RATE),
          },
          body: pcm,
        });
      } catch (error) {
        // The poll loop reports connection problems.
      }
    }
    sending = false;
  };

  processor.onaudioprocess = (event) => {
    const input = event.inputBuffer.getChannelData(0);
    const samples = resampler ? resampler.process(input) : input;
    const combined = new Float32Array(carry.length + samples.length);
    combined.set(carry, 0);
    combined.set(samples, carry.length);
    let offset = 0;
    while (offset + FRAME_SAMPLES <= combined.length) {
      const frame = combined.slice(offset, offset + FRAME_SAMPLES);
      offset += FRAME_SAMPLES;
      const segment = vad.feed(frame);
      if (segment) {
        queue.push(floatToPcm16(segment));
        sendLoop();
      }
    }
    carry = combined.slice(offset);
  };

  capture = { stream, context, source, processor, sink };
  refreshDevices();
}

function stopCapture() {
  if (!capture) {
    return;
  }
  const { stream, context, source, processor, sink } = capture;
  capture = null;
  try {
    processor.onaudioprocess = null;
  } catch (error) {
    // ignore
  }
  try {
    processor.disconnect();
  } catch (error) {
    // ignore
  }
  try {
    source.disconnect();
  } catch (error) {
    // ignore
  }
  try {
    sink.disconnect();
  } catch (error) {
    // ignore
  }
  try {
    stream.getTracks().forEach((track) => track.stop());
  } catch (error) {
    // ignore
  }
  try {
    context.close();
  } catch (error) {
    // ignore
  }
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
    stopCapture();
    state.localCapturing = false;
    await post("api/listen/stop");
    return;
  }
  if (!window.isSecureContext) {
    setStatus("Microphone needs HTTPS — open this page via https:// or localhost", "error");
    return;
  }
  state.starting = true;
  updateListenButton();
  await post("api/listen/start", { engine: el("engine").value });
  try {
    await startCapture();
    state.localCapturing = true;
  } catch (error) {
    stopCapture();
    state.localCapturing = false;
    await post("api/listen/stop");
    setStatus("Microphone error: " + (error.message || error), "error");
  } finally {
    state.starting = false;
    updateListenButton();
  }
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

el("device").addEventListener("change", async () => {
  if (!state.localCapturing) {
    return;
  }
  stopCapture();
  try {
    await startCapture();
  } catch (error) {
    state.localCapturing = false;
    await post("api/listen/stop");
    setStatus("Microphone error: " + (error.message || error), "error");
  }
});

el("editor").addEventListener("input", () => {
  state.localDirty = true;
  clearTimeout(state.saveTimer);
  state.saveTimer = window.setTimeout(sendText, 400);
});

window.addEventListener("beforeunload", () => {
  if (state.localCapturing) {
    navigator.sendBeacon(
      "api/listen/stop",
      new Blob([JSON.stringify({})], { type: "application/json" })
    );
  }
});

if (!window.isSecureContext) {
  el("secure-warning").hidden = false;
}
refreshDevices();
if (navigator.mediaDevices && navigator.mediaDevices.addEventListener) {
  navigator.mediaDevices.addEventListener("devicechange", refreshDevices);
}
poll();

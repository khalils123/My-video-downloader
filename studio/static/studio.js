"use strict";
const $ = (id) => document.getElementById(id);
const csrf = document.querySelector("meta[name=csrf]").content;
let active = null,
  current = null,
  selected = null,
  polling = false,
  dirty = false;
const busy = [
  "queued",
  "analyzing",
  "export_queued",
  "exporting",
  "preview_queued",
  "previewing",
];
function message(text, error = false) {
  $("message").textContent = text;
  $("message").classList.toggle("error", error);
}
async function api(path, data) {
  const res = await fetch("/studio/api/" + path, {
    method: data === undefined ? "GET" : "POST",
    headers:
      data === undefined
        ? {}
        : { "Content-Type": "application/json", "X-CSRF-Token": csrf },
    body: data === undefined ? undefined : JSON.stringify(data),
  });
  if (res.status === 401) {
    location.href = "/studio/login";
    throw Error("Please sign in.");
  }
  const value = await res.json();
  if (!res.ok) throw Error(value.error || "Request failed.");
  return value;
}
const handle = (fn) => async (e) => {
  if (e) e.preventDefault();
  try {
    await fn(e);
  } catch (err) {
    message(err.message, true);
  }
};
function element(tag, text, cls) {
  const el = document.createElement(tag);
  el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
async function history() {
  const data = await api("projects");
  $("history").replaceChildren();
  for (const p of data.projects) {
    const b = element("button", p.name);
    b.append(element("span", p.status.replaceAll("_", " ")));
    b.onclick = handle(() => openProject(p.id));
    $("history").append(b);
  }
}
async function openProject(id, force = true) {
  active = id;
  const p = await api("projects/" + id);
  if (active !== id) return;
  if (force || !current || current.updated !== p.updated) {
    current = p;
    render();
  }
}
function render() {
  dirty = false;
  const p = current;
  $("welcome").hidden = true;
  $("project").hidden = false;
  $("project-name").textContent = p.name;
  $("project-state").textContent =
    p.status.replaceAll("_", " ") + " · " + Math.round(p.progress || 0) + "%";
  $("job-progress").value = p.progress || 0;
  $("retry").hidden = p.status !== "error";
  $("delete-project").disabled = busy.includes(p.status);
  $("editor-area").hidden = !p.info || p.status === "expired";
  if (p.error) message(p.error, true);
  else message("");
  $("clips").replaceChildren();
  for (const c of p.clips) {
    const card = element("article", "", "clip-card");
    card.classList.toggle("selected", c.id === selected);
    const label = element("label", "");
    const check = document.createElement("input");
    check.type = "checkbox";
    check.checked = true;
    check.value = c.id;
    check.name = "clip-select";
    label.append(check, document.createTextNode(" Include in export"));
    const b = element("button", c.title || "Untitled clip");
    b.onclick = () => selectClip(c.id);
    card.append(
      label,
      b,
      element(
        "p",
        `${c.start.toFixed(1)}–${c.end.toFixed(1)}s · ${c.export ? "Export ready" : c.preview ? "Preview ready" : "Needs preview"}`,
      ),
    );
    card.append(element("p", c.metadata_method || "Manual metadata"));
    $("clips").append(card);
  }
  for (const id of [
    "preview-all",
    "export-all",
    "add-clip",
    "render-preview",
    "save-transcript",
    "import-transcript",
  ])
    $(id).disabled = busy.includes(p.status);
  $("clip-form")
    .querySelectorAll("input,select,textarea,button")
    .forEach((el) => (el.disabled = busy.includes(p.status)));
  $("bundle").hidden = !p.bundle;
  $("bundle").href = `/studio/media/${p.id}/reels.zip`;
  $("segment").replaceChildren();
  (p.transcript?.segments || []).forEach((s, i) => {
    const o = element(
      "option",
      `${s.start.toFixed(1)}s · ${s.text.slice(0, 70)}`,
    );
    o.value = i;
    $("segment").append(o);
  });
  showSegment();
  setupTimeline(p);
  if (p.clips.length)
    selectClip(
      p.clips.some((c) => c.id === selected) ? selected : p.clips[0].id,
    );
}
function selectClip(id) {
  if (dirty && id !== selected && !confirm("Discard unsaved clip changes?"))
    return;
  dirty = false;
  selected = id;
  const c = current.clips.find((c) => c.id === id);
  $("clip-id").value = c.id;
  for (const key of ["title", "description", "resolution", "crop"])
    $(key).value = c[key];
  $("start").value = formatTime(c.start);
  $("end").value = formatTime(c.end);
  for (const key of ["aspect", "quality", "mode"])
    $(key).value =
      c[key] || { aspect: "9:16", quality: "compressed", mode: "precise" }[key];
  syncRange();
  $("brand-text").value = c.brand;
  $("hashtags").value = c.hashtags.join(" ");
  for (const key of ["captions", "silence", "tracking"])
    $(key).checked = c[key];
  const file = c.preview?.file || "source";
  $("preview").src = `/studio/media/${active}/${file}`;
  $("preview-label").textContent = c.preview
    ? "Rendered preview · review before export"
    : "Source video · render to review framing and captions";
  $("play-range").hidden = !!c.preview;
  $("download-clip").hidden = !c.export;
  $("download-clip").href = c.export
    ? `/studio/media/${active}/${c.export.file}?download=1`
    : "#";
  document
    .querySelectorAll(".clip-card")
    .forEach((el, i) =>
      el.classList.toggle("selected", current.clips[i].id === id),
    );
}
function clipData() {
  return {
    id: $("clip-id").value || undefined,
    start: parseTime($("start").value),
    end: parseTime($("end").value),
    aspect: $("aspect").value,
    quality: $("quality").value,
    mode: $("mode").value,
    title: $("title").value,
    description: $("description").value,
    hashtags: $("hashtags").value.split(/\s+/).filter(Boolean),
    resolution: Number($("resolution").value),
    crop: Number($("crop").value),
    brand: $("brand-text").value,
    captions: $("captions").checked,
    silence: $("silence").checked,
    tracking: $("tracking").checked,
  };
}
async function saveClip() {
  const data = clipData();
  const result = await api(`projects/${active}/clips`, data);
  if (!data.id) selected = result.clips[result.clips.length - 1].id;
  await openProject(active);
  message("Changes saved. Render a fresh preview before export.");
}
function selectedClips() {
  return [...document.querySelectorAll("input[name=clip-select]:checked")].map(
    (x) => x.value,
  );
}
async function run(action, ids) {
  if (dirty)
    throw Error("Save your clip changes before rendering or exporting.");
  await api(`projects/${active}/${action}`, { clips: ids });
  await openProject(active);
  message("Queued. You can leave this page while processing continues.");
}
function showSegment() {
  const s = current?.transcript?.segments[Number($("segment").value)];
  $("segment-text").value = s?.text || "";
}
$("clip-form").onsubmit = handle(saveClip);
$("clip-form").addEventListener("input", () => {
  dirty = true;
  message("Unsaved clip changes. Save before rendering or exporting.");
});
$("render-preview").onclick = handle(async () => {
  await saveClip();
  await run("preview", [selected]);
});
$("preview-all").onclick = handle(() => run("preview", selectedClips()));
$("export-all").onclick = handle(() => run("export", selectedClips()));
$("add-clip").onclick = () => {
  if (!current?.info) return;
  dirty = true;
  $("clip-id").value = "";
  $("start").value = formatTime(0);
  $("end").value = formatTime(Math.min(45, current.info.duration));
  syncRange();
  $("title").value = "New clip";
  $("description").value = "";
  $("hashtags").value = "";
  message("Set the range and save to add your manual clip.");
  $("clip-form").scrollIntoView({ behavior: "smooth" });
};
$("segment").onchange = showSegment;
$("save-transcript").onclick = handle(async () => {
  await api(`projects/${active}/transcript`, {
    index: Number($("segment").value),
    text: $("segment-text").value,
  });
  await openProject(active);
  message("Caption correction saved. Render new previews.");
});
$("import-transcript").onclick = handle(async () => {
  if (current.transcript && !confirm("Replace this transcript and invalidate its previews?"))
    return;
  await api(`projects/${active}/transcript/import`, { srt: $("reviewed-srt").value });
  $("reviewed-srt").value = "";
  await openProject(active);
  message("Reviewed captions imported. Render new previews.");
});
$("retry").onclick = handle(() => run("retry", []));
$("delete-project").onclick = handle(async () => {
  if (!confirm("Delete this project and its media permanently?")) return;
  await api(`projects/${active}/delete`, {});
  active = current = null;
  $("project").hidden = true;
  $("welcome").hidden = false;
  await history();
});
$("logout").onclick = handle(async () => {
  await api("logout", {});
  location.href = "/studio/login";
});
$("new-project").onclick = () => {
  active = current = null;
  $("project").hidden = true;
  $("welcome").hidden = false;
  message("");
};
$("play-range").onclick = handle(async () => {
  $("preview").currentTime = parseTime($("start").value);
  await $("preview").play();
});
$("preview").ontimeupdate = () => {
  if (
    !$("play-range").hidden &&
    $("preview").currentTime >= parseTime($("end").value)
  )
    $("preview").pause();
};
$("upload").onsubmit = handle(async () => {
  const file = $("video").files[0];
  if (!file) throw Error("Choose a video first.");
  const button = $("upload").querySelector("button");
  button.disabled = true;
  $("upload-progress").hidden = false;
  try {
    const result = await new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/studio/api/projects");
      xhr.setRequestHeader("X-CSRF-Token", csrf);
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable)
          $("upload-progress").value = (100 * e.loaded) / e.total;
      };
      xhr.onerror = () => reject(Error("Upload interrupted. Please retry."));
      xhr.onload = () => {
        try {
          const data = JSON.parse(xhr.responseText);
          xhr.status < 300
            ? resolve(data)
            : reject(Error(data.error || "Upload failed."));
        } catch {
          reject(Error("Upload failed. Check the server upload limit."));
        }
      };
      const data = new FormData();
      data.append("file", file);
      data.append("mode", $("workflow").value);
      xhr.send(data);
    });
    await openProject(result.id);
    await history();
    if (result.duplicate)
      message(
        "This exact video is already in your history. Opened the existing project.",
      );
  } finally {
    button.disabled = false;
  }
});
async function poll() {
  if (polling) return;
  polling = true;
  try {
    await history();
    if (active && (!current || busy.includes(current.status))) {
      const state = await api(`projects/${active}/status`);
      if (!busy.includes(state.status)) await openProject(active, false);
      else {
        $("job-progress").value = state.progress || 0;
        $("project-state").textContent =
          state.status.replaceAll("_", " ") +
          " · " +
          Math.round(state.progress || 0) +
          "%";
      }
    }
  } catch (err) {
    message(err.message, true);
  } finally {
    polling = false;
    setTimeout(poll, document.hidden ? 15000 : 4000);
  }
}
poll();

function formatTime(t) {
  const ms = Math.round(Math.max(0, t) * 1000);
  return `${String(Math.floor(ms / 3600000)).padStart(2, "0")}:${String(Math.floor(ms / 60000) % 60).padStart(2, "0")}:${String(Math.floor(ms / 1000) % 60).padStart(2, "0")}.${String(ms % 1000).padStart(3, "0")}`;
}
function parseTime(text) {
  if (!text.includes(":")) return Number(text);
  const parts = text.split(":");
  if (parts.length !== 3 || Number(parts[1]) >= 60 || Number(parts[2]) >= 60)
    throw Error("Use HH:MM:SS.mmm");
  return Number(parts[0]) * 3600 + Number(parts[1]) * 60 + Number(parts[2]);
}
function syncRange() {
  try {
    const a = parseTime($("start").value),
      b = parseTime($("end").value);
    $("trim-start").value = a;
    $("trim-end").value = b;
    $("range-label").textContent =
      `${formatTime(a)} → ${formatTime(b)} · ${(b - a).toFixed(3)}s`;
  } catch {}
}
function setupTimeline(p) {
  if (!p.info) return;
  const player = $("source-player");
  const url = `/studio/media/${p.id}/source`;
  if (player.getAttribute("src") !== url) player.src = url;
  for (const id of ["trim-start", "trim-end"]) {
    $(id).max = p.info.duration;
    $(id).disabled = busy.includes(p.status);
  }
  for (const id of ["set-start", "set-end", "suggest"])
    $(id).disabled = busy.includes(p.status);
  $("sentences").replaceChildren();
  for (const sentence of p.sentences || []) {
    const button = element(
      "button",
      `${formatTime(sentence.start)} · ${sentence.text}`,
      "sentence",
    );
    button.onclick = () => {
      $("add-clip").click();
      $("start").value = formatTime(sentence.start);
      $("end").value = formatTime(sentence.end);
      syncRange();
      player.currentTime = sentence.start;
    };
    $("sentences").append(button);
  }
  if (!p.clips.length) {
    $("add-clip").click();
    dirty = false;
    for (const id of ["captions", "silence", "tracking"]) $(id).checked = false;
  }
}
for (const side of ["start", "end"]) {
  $("trim-" + side).oninput = () => {
    const t = Number($("trim-" + side).value);
    $("" + side).value = formatTime(t);
    dirty = true;
    syncRange();
  };
  $(side).addEventListener("input", syncRange);
  $("set-" + side).onclick = () => {
    $(side).value = formatTime($("source-player").currentTime);
    dirty = true;
    syncRange();
  };
}
for (const [id, delta] of [
  ["frame-back", -1],
  ["frame-next", 1],
])
  $(id).onclick = () => {
    $("source-player").pause();
    $("source-player").currentTime = Math.max(
      0,
      Math.min(
        current.info.duration,
        $("source-player").currentTime + delta / (current.info.fps || 30),
      ),
    );
  };
$("source-preview").onclick = handle(async () => {
  $("source-player").currentTime = parseTime($("start").value);
  await $("source-player").play();
});
$("source-player").ontimeupdate = () => {
  if ($("source-player").currentTime >= parseTime($("end").value))
    $("source-player").pause();
};
$("mode").onchange = () => {
  if ($("mode").value === "lossless") {
    $("aspect").value = "source";
    $("quality").value = "original";
    for (const key of ["captions", "silence", "tracking"])
      $(key).checked = false;
    $("brand-text").value = "";
  }
  dirty = true;
};
$("suggest").onclick = handle(async () => {
  await api(`projects/${active}/preferences`, {
    min_seconds: Number($("min-duration").value),
    max_seconds: Number($("max-duration").value),
    count: Number($("clip-count").value),
    topic: $("topic").value,
  });
  dirty = false;
  await run("analyze", []);
});

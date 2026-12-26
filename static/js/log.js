import { del, get } from "./api.js";
import { t } from "./i18n.js";
import { $, attempt, esc, setHTML, toast } from "./ui.js";

const BAD = /error|traceback|exception|failed|stderr/i;
let root, timer, follow = true, lines = [];

function render() {
    const box = $("#lines", root);
    setHTML(box, lines.length ? lines.map((line) => (BAD.test(line) ? `<span class="bad">${esc(line)}</span>` : esc(line))).join("\n")
        : t("Nothing yet. What the bot does is written here after Start."));
    if (follow) box.scrollTop = box.scrollHeight;
}

async function load() {
    clearTimeout(timer);
    const mine = root;
    const data = await get("/api/runtime/logs").catch(() => null);
    if (!mine.isConnected) return;
    if (data) { lines = data.logs || []; render(); }
    timer = setTimeout(load, 1500);
}

const ACTIONS = {
    async copy() { await navigator.clipboard.writeText(lines.join("\n")); toast("Log copied."); },
    save() {
        const link = document.createElement("a");
        link.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/plain" }));
        link.download = "questpilot-log.txt";
        link.click();
        URL.revokeObjectURL(link.href);
    },
    async clear() { await del("/api/runtime/logs"); lines = []; render(); },
};

export function show(element) {
    root = element;
    root.innerHTML = `<div class="section-head"><h1>${t("Log")}</h1><div class="actions"><label class="check"><input id="follow" type="checkbox" ${follow ? "checked" : ""}>${t("Follow the last line")}</label>
        <button class="btn small" data-log="copy">${t("Copy")}</button><button class="btn small" data-log="save">${t("Save as text")}</button><button class="btn small" data-log="clear">${t("Clear")}</button></div></div>
        <pre id="lines" class="log" tabindex="0"></pre>`;
    $("#follow", root).addEventListener("change", (event) => { follow = event.target.checked; render(); });
    root.addEventListener("click", (event) => {
        const action = event.target.closest("[data-log]")?.dataset.log;
        if (action) attempt(ACTIONS[action]);
    });
    load();
}

export function leave() {
    clearTimeout(timer);
}

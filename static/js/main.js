import { get } from "./api.js";
import { t } from "./i18n.js";
import { $, dialog, esc, setHTML, toast } from "./ui.js";
import * as quests from "./quests.js";
import * as brawlers from "./brawlers.js";
import * as coach from "./coach.js";
import * as history from "./history.js";
import * as log from "./log.js";
import * as settings from "./settings.js";

const VIEWS = { quests, brawlers, coach, history, log, settings };
const LABELS = { quests: "Quests", brawlers: "Brawlers", coach: "Coach", history: "History", log: "Log", settings: "Settings" };
const STATES = { running: "Running", pausing: "Pausing after this match", paused: "Paused", stopping: "Stopping", error: "Stopped by an error", idle: "Stopped" };
export const store = {};
let current;

function route() {
    const name = location.hash.slice(1).split("/")[0];
    const next = Object.hasOwn(VIEWS, name) ? name : "quests";
    VIEWS[current]?.leave?.();
    current = next;
    $("#nav").innerHTML = Object.entries(LABELS).map(([key, label]) =>
        `<a href="#${key}" ${key === next ? 'aria-current="page"' : ""}>${t(label)}</a>`).join("");
    document.title = `${t(LABELS[next])} · QuestPilot`;
    const view = $("#view");
    const fresh = document.createElement("main");
    fresh.id = "view";
    fresh.tabIndex = -1;
    view.replaceWith(fresh);
    VIEWS[next].show(fresh, store);
    scrollTo(0, 0);
}

export function refresh() {
    const state = store.runtime.state;
    const label = $("#runState");
    label.textContent = t(STATES[state] || state);
    label.toggleAttribute("data-on", store.runtime.is_running);
    VIEWS[current]?.update?.(store);
}

export async function poll() {
    const before = store.runtime.state;
    const [runtime, quest, past, queue] = await Promise.all([
        get("/api/runtime/status"), get("/api/quests"), get("/api/history"), get("/api/queue")]);
    Object.assign(store, { runtime: runtime.runtime, quests: quest.snapshot, history: past, queue: queue.items, offline: false });
    if (store.runtime.state === "error" && before !== "error") toast(store.runtime.last_error || "Stopped by an error");
    refresh();
}

async function loop() {
    try {
        await poll();
    } catch (_) {
        store.offline = true;
        $("#runState").textContent = t("QuestPilot is not answering");
    }
    setTimeout(loop, 2000);
}

async function askStats() {
    const { post } = await import("./api.js");
    dialog(t("Anonymous user count"), `
        <p class="lead">${t("Once a day this sends a random install ID and the version to the PylaAI project, which QuestPilot is based on, so it can count its users. No player tag, account or token is sent.")}</p>
        <div class="actions"><button class="btn" data-stats="no" data-close>${t("Don't send")}</button><button class="btn" data-stats="yes" data-close>${t("Send")}</button></div>`,
    (box) => box.addEventListener("click", (event) => {
        const choice = event.target.dataset.stats;
        if (choice) post("/api/privacy-choices", { usage_stats: choice === "yes" }).then((r) => { store.settings.general.usage_stats = r.usage_stats; });
    }));
}

async function start() {
    try {
        const data = await get("/api/bootstrap");
        Object.assign(store, { runtime: data.runtime, queue: data.queue, history: data.history, settings: data.settings, playstyles: data.playstyles, brawlers: data.brawlers });
        store.quests = (await get("/api/quests")).snapshot;
        const upstream = `<a href="https://github.com/PylaAI/PylaAI" target="_blank" rel="noreferrer">PylaAI ${data.app.version}</a>`;
        const license = '<a href="https://creativecommons.org/licenses/by-nc/4.0/" target="_blank" rel="noreferrer">CC BY-NC 4.0</a>';
        setHTML($("#credits"), t("QuestPilot is a modified version of {upstream}, licensed {license}. Not affiliated with Supercell.", { upstream, license }));
        addEventListener("hashchange", () => { route(); refresh(); });
        route();
        refresh();
        if (data.privacy_prompt?.show) askStats();
        setTimeout(loop, 2000);
    } catch (error) {
        setHTML($("#view"), `<div class="empty"><h1>${t("QuestPilot could not load")}</h1><p>${t("Reload the page. If it happens again, restart QuestPilot.")}</p><p class="error">${esc(error.message)}</p></div>`);
    }
}

start();

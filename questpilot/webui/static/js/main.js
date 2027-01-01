import { get, post, put } from "./api.js";
import { language, t, useLanguage } from "./i18n.js";
import { $, dialog, esc, setHTML, toast } from "./ui.js";
import * as quests from "./quests.js";
import * as brawlers from "./brawlers.js";
import * as coach from "./coach.js";
import * as history from "./history.js";
import * as log from "./log.js";
import * as settings from "./settings.js";
import { offerTuning } from "./tuning.js";
import { openQuickStart } from "./quickstart.js";

const VIEWS = { quests, brawlers, coach, history, log, settings };
const LABELS = { quests: "Dashboard", brawlers: "Brawlers", coach: "Coach", history: "History", log: "Log", settings: "Settings" };
const icons = {
    quests: "M3 3h7v10H3z M14 3h7v6h-7z M3 17h7v4H3z M14 13h7v8h-7z",
    brawlers: "M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M4 21a8 7 0 0 1 16 0",
    coach: "M4 20v-8 M9 20V5 M14 20v-6 M19 20V9",
    history: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 7v5l4 2",
    log: "M4 6h16 M4 12h16 M4 18h10",
    settings: "M3 7h4m4 0h10 M3 17h10m4 0h4 M9 5a2 2 0 1 0 0 4 2 2 0 1 0 0-4 M15 15a2 2 0 1 0 0 4 2 2 0 1 0 0-4",
};
const STATES = { running: "Running", pausing: "Pausing after this match", paused: "Paused", waiting: "On a break", stopping: "Stopping", error: "Stopped by an error", idle: "Stopped" };
export const store = {};
let current;

export function showUpdate({ latest, notes, status, progress, error, installable }) {
    const bar = $("#update");
    bar.hidden = !latest;
    if (!latest) return;
    const text = { downloading: t("Downloading QuestPilot {version}: {n}%", { version: latest, n: progress }), installing: t("Installing QuestPilot {version}. It opens again by itself.", { version: latest }), error: t(error) }[status]
        || t("QuestPilot {version} is available.", { version: latest });
    const idle = status === "idle" || status === "error";
    setHTML(bar, `<span>${esc(text)}</span>${idle ? `<a href="${esc(notes)}" target="_blank" rel="noreferrer">${t("What's new")}</a>${installable ? `<button class="btn small" data-update>${t(status === "error" ? "Try again" : "Update")}</button>` : ""}` : ""}`);
}

function showDiscord({ url }) {
    const link = $("#discord");
    link.href = url;
    link.title = t("QuestPilot on Discord");
    link.setAttribute("aria-label", link.title);
    link.hidden = false;
    setHTML($("#community"), `<span class="discord-logo"><img src="/static/discord-white.svg" width="40" height="30" alt=""></span>
        <div><h2>${t("Join the QuestPilot Discord")}</h2><p>${t("Get help with the setup, report bugs, suggest ideas and hear about new versions.")}</p></div>
        <a class="btn" href="${esc(url)}" target="_blank" rel="noreferrer">${t("Join the server")}</a>`);
}

function route() {
    const name = location.hash.slice(1).split("/")[0];
    const next = Object.hasOwn(VIEWS, name) ? name : "quests";
    VIEWS[current]?.leave?.();
    current = next;
    const previous = $("#nav [aria-current]")?.offsetTop;
    $("#nav").innerHTML = Object.entries(LABELS).map(([key, label]) =>
        `<a href="#${key}" ${key === next ? 'aria-current="page"' : ""}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${icons[key]}"/></svg>${t(label)}</a>`).join("");
    const active = $("#nav [aria-current]");
    if (previous != null) active.style.setProperty("--travel", `${previous - active.offsetTop}px`);
    $("#community").hidden = next !== "quests";
    document.title = `${t(LABELS[next])} · QuestPilot`;
    const view = $("#view");
    const fresh = document.createElement("main");
    fresh.id = "view";
    fresh.tabIndex = -1;
    view.replaceWith(fresh);
    VIEWS[next].show(fresh, store);
    if (matchMedia("(prefers-reduced-motion: no-preference)").matches) {
        fresh.querySelectorAll(".bar span").forEach((fill, index) => {
            fill.animate([{ transform: "scaleX(0)" }, { transform: "scaleX(1)" }], {
                duration: 540, delay: 90 + Math.min(index, 10) * 30, easing: "cubic-bezier(.2,.8,.2,1)", fill: "backwards",
            });
        });
    }
    scrollTo(0, 0);
}

export function refresh() {
    const state = store.runtime.state;
    const label = $("#runState");
    const text = t(STATES[state] || state);
    if (label.textContent !== text) label.textContent = text;
    label.dataset.state = state;
    label.toggleAttribute("data-on", store.runtime.is_running);
    VIEWS[current]?.update?.(store);
}

export async function poll() {
    const before = store.runtime.state;
    const [runtime, quest, past, queue, update, modes] = await Promise.all([
        get("/api/runtime/status"), get("/api/quests"), get("/api/history"), get("/api/queue"), get("/api/update"), get("/api/modes")]);
    Object.assign(store, { runtime: runtime.runtime, quests: quest.snapshot, history: past, queue: queue.items, modes: modes.modes, offline: false });
    if (store.runtime.state === "error" && before !== "error") toast(store.runtime.last_error || "Stopped by an error");
    store.version = update.update.version;
    showUpdate(update.update);
    refresh();
}

async function loop() {
    try {
        await poll();
    } catch (_) {
        store.offline = true;
        $("#runState").dataset.state = "error";
        $("#runState").textContent = t("QuestPilot is not answering");
    }
    setTimeout(loop, 2000);
}

function askStats() {
    return new Promise((done) => dialog(t("Anonymous user count"), `
        <p class="lead">${t("Once a day this sends a random install ID and the version to the PylaAI project, which QuestPilot is based on, so it can count its users. No player tag, account or token is sent.")}</p>
        <div class="actions"><button class="btn" data-stats="no" data-close>${t("Don't send")}</button><button class="btn" data-stats="yes" data-close>${t("Send")}</button></div>`,
    (box) => box.addEventListener("click", (event) => {
        const choice = event.target.dataset.stats;
        if (choice) post("/api/privacy-choices", { usage_stats: choice === "yes" }).then((r) => { store.settings.general.usage_stats = r.usage_stats; });
    })).addEventListener("close", done));
}

async function start() {
    try {
        const data = await get("/api/bootstrap");
        if (data.settings.general.language) {
            useLanguage(data.settings.general.language);
        } else {
            data.settings.general = await put("/api/settings/general", { language }).catch(() => data.settings.general);
            useLanguage(data.settings.general.language);
        }
        Object.assign(store, { runtime: data.runtime, queue: data.queue, history: data.history, settings: data.settings, playstyles: data.playstyles, brawlers: data.brawlers });
        store.quests = (await get("/api/quests")).snapshot;
        store.modes = (await get("/api/modes")).modes;
        store.version = (await get("/api/update")).update.version;
        const upstream = `<a href="https://github.com/PylaAI/PylaAI" target="_blank" rel="noreferrer">PylaAI ${data.app.version}</a>`;
        const license = '<a href="https://creativecommons.org/licenses/by-nc/4.0/" target="_blank" rel="noreferrer">CC BY-NC 4.0</a>';
        setHTML($("#credits"), t("QuestPilot is a modified version of {upstream}, licensed {license}. Not affiliated with Supercell.", { upstream, license }));
        showDiscord(data.links.discord);
        $("#nav").setAttribute("aria-label", t("Main"));
        $("#support span").textContent = t("Support");
        $("#support").title = t("Support my work on Ko-fi. It is optional and unlocks nothing.");
        $("#guide span").textContent = t("Quick start");
        $("#guide").title = t("Where everything is");
        $("#guide").addEventListener("click", (event) => {
            event.preventDefault();
            openQuickStart();
        });
        $("#update").addEventListener("click", async (event) => {
            if (!event.target.closest("[data-update]")) return;
            try {
                showUpdate((await post("/api/update/install")).update);
            } catch (error) {
                toast(error.message);
            }
        });
        addEventListener("hashchange", () => { route(); refresh(); });
        route();
        refresh();
        setTimeout(loop, 2000);
        if (data.quickstart?.show) await openQuickStart({ markSeen: true });
        if (data.privacy_prompt?.show) await askStats();
        if (!store.runtime.is_running && (await get("/api/pc-tuning").catch(() => null))?.ask) offerTuning(store);
    } catch (error) {
        setHTML($("#view"), `<div class="empty"><h1>${t("QuestPilot could not load")}</h1><p>${t("Reload the page. If it happens again, restart QuestPilot.")}</p><p class="error">${esc(error.message)}</p></div>`);
    }
}

start();

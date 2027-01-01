import { get, post, put } from "./api.js";
import { language, number, plural, t } from "./i18n.js";
import { $, attempt, bar, esc, portrait, setHTML, title } from "./ui.js";

const PARAMS = {
    position: ["Watch every enemy in fights", "Watch only the nearest enemy in fights"],
    retreat: ["Retreat sooner", "Retreat later"],
    alone: ["Wait for teammates when alone against more enemies", "Fight on when alone against more enemies"],
    distance: ["Fight from farther away", "Fight from closer"],
    ball: ["Finish the fight before going for the ball", "Leave the fight sooner to go for the ball"],
    far_shots: ["Shoot at far enemies even with little ammo", "With little ammo, save the shots for close enemies"],
};
const ROLES = { "Damage Dealer": "Damage dealers", Marksman: "Marksmen", Controller: "Controllers", Tank: "Tanks", Support: "Supports", Artillery: "Artillery", Assassin: "Assassins" };
const OBJECTIVES = { win: "when playing to win", damage: "when playing for damage", defeat: "when playing to defeat enemies", heal: "when playing to heal" };
const MODES = { BRAWLBALL: "Brawl Ball", GEMGRAB: "Gem Grab", HEIST: "Heist", HOTZONE: "Hot Zone", KNOCKOUT: "Knockout", BOUNTY: "Bounty" };
let root, timer, data;

const change = (item) => t(PARAMS[item.param][item.to > item.from ? 0 : 1]);
const where = (item) => `${t(ROLES[item.role] || item.role)}, ${t(OBJECTIVES[item.objective])}`;
const percent = (value) => `${Math.round(value * 100)}%`;

function suggestion(item) {
    const text = t(item.text, { name: title(item.brawler), rate: number(item.rate), others: number(item.others) });
    const button = item.applied || item.applicable ? `<button class="btn small" data-apply="${esc(item.id)}" data-on="${item.applied ? "" : "1"}">${t(item.applied ? "Undo" : "Apply")}</button>` : "";
    return `<li class="advice">${portrait(item.brawler)}<div><p>${text}</p>
        <p class="muted">${t(item.applied ? "Applied: the bot takes it into account when it chooses the brawler." : item.sure ? "The matches played are enough to be fairly sure." : "First sign: more matches are needed to be sure.")}</p></div>${button}</li>`;
}

function trial(item) {
    const done = Math.min(item.usual, item.changed);
    return `<li class="trial"><div><p class="quest-title">${change(item)}</p><p class="muted">${where(item)}${["position", "alone", "far_shots"].includes(item.param) ? "" : `: ${t("{to} instead of {from} of the original value", { to: percent(item.to), from: percent(item.from) })}`}</p></div>
        <div class="progress">${bar(done, item.goal, change(item))}<span class="num">${t("{a} matches with the change, {b} without", { a: item.changed, b: item.usual })}</span></div></li>`;
}

function outcome(item) {
    const when = new Date(item.time * 1000).toLocaleString(language, { dateStyle: "medium", timeStyle: "short" });
    return `<li class="trial"><div><p class="quest-title">${change(item)}</p><p class="muted">${where(item)}</p></div>
        <div><p>${t(item.decision === "adopted" ? "Kept: it did better" : "Dropped: it did not do better")}</p><p class="muted">${plural(item.matches, "{n} match", "{n} matches")}, ${when}</p></div></li>`;
}

function table(rows) {
    const cell = (value) => `<td class="right num">${value === null ? "–" : number(value)}</td>`;
    return `<table class="table"><thead><tr><th>${t("Brawler")}</th><th class="right">${t("Matches")}</th><th class="right">${t("Enemies defeated")}</th><th class="right">${t("Times defeated")}</th><th class="right extra">${t("Damage")}</th><th class="right extra">${t("Healing")}</th></tr></thead><tbody>${rows.map((row) =>
        `<tr><td><div class="who">${portrait(row.brawler)}<span>${title(row.brawler)}</span></div></td><td class="right num">${row.matches}</td>${cell(row.kills)}${cell(row.deaths)}${cell(row.damage).replace("right", "right extra")}${cell(row.healing).replace("right", "right extra")}</tr>`).join("")}</tbody></table>`;
}

function body() {
    if (!data) return "";
    const section = (heading, html, note = "") => `<section class="section"><div class="section-head"><h2>${t(heading)}</h2>${note ? `<p class="muted">${note}</p>` : ""}</div>${html}</section>`;
    const parts = [];
    const active = data.suggestions.filter(item => item.applied);
    const pending = data.suggestions.filter(item => !item.applied && item.applicable);
    const observations = data.suggestions.filter(item => !item.applied && !item.applicable);
    const list = items => `<ul>${items.map(suggestion).join("")}</ul>`;
    if (active.length) parts.push(section(t("Applied suggestions ({n})", { n: active.length }), list(active)));
    if (pending.length) parts.push(section("Suggestions", list(pending)));
    if (!data.suggestions.length) parts.push(section("Suggestions", `<p class="empty">${t("None yet. The coach compares your brawlers and needs about ten matches with each.")}</p>`));
    if (observations.length) parts.push(`<details class="section observations">
        <summary>${t("Observations ({n})", { n: observations.length })}</summary>
        <p class="muted">${t("These statistics do not change how the bot plays. There is nothing to undo.")}</p>
        ${list(observations)}</details>`);
    if (data.enabled) {
        parts.push(section("Being tried", data.trials.length ? `<ul>${data.trials.map(trial).join("")}</ul>`
            : `<p class="empty">${t("The first change is tried from the next match.")}</p>`,
        t("A change is kept only if it does clearly better after {n} matches with it and as many without.", { n: 30 })));
    }
    if (data.changes.length) parts.push(section("What it found out", `<ul>${data.changes.slice(0, 12).map(outcome).join("")}</ul>`));
    if (data.online.enabled) parts.push(section("Online statistics", `<p>${data.online.modes.length
        ? `${t("Win rates of other players: {modes}.", { modes: esc(data.online.modes.map((mode) => t(MODES[mode])).join(", ")) })} <span class="muted">${t("Read on {date}, from BrawlPick and BrawlAPI. They help to choose who does each quest, together with your own results.", { date: new Date(data.online.updated * 1000).toLocaleDateString(language, { dateStyle: "medium" }) })}</span>`
        : t("Not read yet. The bot reads them the first time it chooses a brawler.")}</p>`));
    if (data.brawlers.length) parts.push(section("Average of each match", table(data.brawlers), t("From the results screen of {n} matches.", { n: data.with_statistics })));
    return `<h1>${t("Coach")}</h1><p class="lead">${t("It learns from the matches you play: it suggests which brawlers to use and tries small changes to how the bot fights. It never edits the code.")}</p>
        <div class="actions coach-switch"><button class="btn" data-tuning="${data.enabled ? "" : "1"}">${t(data.enabled ? "Stop trying changes" : "Let it try changes")}</button>
        <span class="muted">${t(data.enabled ? "Stopping goes back to the original play style. What it learned is not lost." : "The bot uses the original play style.")}</span></div>${parts.join("")}`;
}

async function load() {
    clearTimeout(timer);
    const mine = root;
    const fresh = await get("/api/coach").catch(() => null);
    if (mine !== root || !root?.isConnected) return;
    if (fresh) data = fresh.report;
    const expanded = $(".observations", root)?.open;
    setHTML(root, body());
    const observations = $(".observations", root);
    if (expanded && observations) observations.open = true;
    timer = setTimeout(load, 10000);
}

export function show(element, store) {
    root = element;
    setHTML(root, body());
    root.addEventListener("click", async (event) => {
        const button = event.target.closest("[data-apply], [data-tuning]");
        if (!button) return;
        button.disabled = true;
        const { apply, on, tuning } = button.dataset;
        await attempt(async () => {
            if (apply) await post("/api/coach/apply", { id: apply, on: Boolean(on) });
            else store.settings.bot = await put("/api/settings/bot", { coach_tuning: Boolean(tuning) });
        });
        root.lastHTML = null;
        await load();
    });
    load();
}

export function leave() {
    clearTimeout(timer);
    root = null;
}

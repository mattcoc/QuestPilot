import { get } from "./api.js";
import { language, number, plural, t } from "./i18n.js";
import { $, attempt, bar, esc, portrait, setHTML, signed, title } from "./ui.js";

const RESULTS = { victory: "Win", defeat: "Loss", draw: "Draw" };
let root, open = null, range = { start_date: "", end_date: "" }, filtered = null;

const when = (value) => (value ? new Date(value).toLocaleString(language, { dateStyle: "medium", timeStyle: "short" }) : "");

function chart(item) {
    const values = item.trophy_points.map((p) => p.value);
    if (values.length < 2) return `<p class="muted">${t("The chart appears after two matches.")}</p>`;
    const low = Math.min(...values), high = Math.max(...values);
    const points = values.map((v, i) => `${(i / (values.length - 1)) * 600},${140 - ((v - low) / (high - low || 1)) * 130}`).join(" ");
    return `<h3>${t("Trophies match after match: from {first} to {last}", { first: number(values[0]), last: number(values.at(-1)) })}</h3>
        <svg class="chart" viewBox="0 0 600 150" preserveAspectRatio="none" role="img" aria-label="${t("Lowest {low}, highest {high}", { low, high })}"><polyline points="${points}"/></svg>
        <p class="muted">${t("Lowest {low}, highest {high}", { low: number(low), high: number(high) })}. ${t("Best win streak: {n}", { n: item.best_win_streak })}.</p>`;
}

function detail(item) {
    return `<tr><td colspan="5"><div class="detail"><div>${chart(item)}</div><div><h3>${t("Last matches")}</h3><ul class="recent">${item.recent_matches.map((m) =>
        `<li><span>${t(RESULTS[m.result] || m.result)}</span><span class="num">${signed(m.trophy_delta)}</span><span class="muted">${esc(when(m.date_sort))}</span></li>`).join("")}</ul></div></div></td></tr>`;
}

function body(data) {
    const { summary, items } = data;
    if (!items.length) {
        const picked = range.start_date || range.end_date;
        return `<div class="empty"><h2>${t(picked ? "No matches in these dates" : "No matches yet")}</h2><p>${t(picked ? "Choose other dates or show everything." : "Every match the bot finishes is listed here.")}</p></div>`;
    }
    const delta = items.reduce((sum, item) => sum + item.trophy_delta, 0);
    const rows = [...items].sort((a, b) => b.last_played_sort.localeCompare(a.last_played_sort)).map((item) => `<tr>
        <td><button type="button" data-open="${esc(item.brawler)}" aria-expanded="${open === item.brawler}">${portrait(item.brawler)}<span>${title(item.brawler)}</span></button></td>
        <td><div class="rate"><span class="num">${Math.round(item.win_rate)}%</span>${bar(item.win_rate, 100, t("Win rate"))}</div></td>
        <td class="right num">${item.total_matches}</td><td class="right num">${signed(item.trophy_delta)}</td>
        <td class="right muted extra">${esc(when(item.last_played_sort))}</td></tr>${open === item.brawler ? detail(item) : ""}`).join("");
    return `<h2>${t("{wins} wins out of {matches}, {trophies} trophies", { wins: summary.wins, matches: plural(summary.total_matches, "{n} match", "{n} matches"), trophies: signed(delta) })}</h2>
        <table class="table"><thead><tr><th>${t("Brawler")}</th><th>${t("Win rate")}</th><th class="right">${t("Matches")}</th><th class="right">${t("Trophies")}</th><th class="right extra">${t("Last played")}</th></tr></thead><tbody>${rows}</tbody></table>`;
}

async function load() {
    if (!range.start_date && !range.end_date) { filtered = null; return; }
    filtered = await get(`/api/history?${new URLSearchParams(range)}`);
}

export function show(element, store) {
    root = element;
    root.innerHTML = `<h1>${t("History")}</h1><form class="filters"><label class="field">${t("From")}<input type="date" name="start_date" value="${range.start_date}"></label>
        <label class="field">${t("To")}<input type="date" name="end_date" value="${range.end_date}"></label><button class="btn" type="reset">${t("Show everything")}</button></form><div id="matches"></div>`;
    const form = $("form", root);
    const apply = async () => {
        range = { start_date: form.elements.start_date.value, end_date: form.elements.end_date.value };
        await attempt(load);
        update(store);
    };
    form.addEventListener("change", apply);
    form.addEventListener("reset", (event) => {
        event.preventDefault();
        form.elements.start_date.value = form.elements.end_date.value = "";
        apply();
    });
    root.addEventListener("click", (event) => {
        const name = event.target.closest("[data-open]")?.dataset.open;
        if (!name) return;
        open = open === name ? null : name;
        update(store);
        [...root.querySelectorAll("[data-open]")].find((b) => b.dataset.open === name)?.focus();
    });
    update(store);
}

export function update(store) {
    setHTML($("#matches", root), body(filtered || store.history));
}

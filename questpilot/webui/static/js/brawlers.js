import { del, get, post, put, upload } from "./api.js";
import { number, plural, t } from "./i18n.js";
import { goalText } from "./quests.js";
import { $, $$, attempt, confirmBox, dialog, esc, iconButton, portrait, setHTML, title, toast } from "./ui.js";

const ORDER = { in_order: "In the order below", lowest_to_highest: "Fewest trophies first", highest_to_lowest: "Most trophies first" };
let root, search = "";

function queueHTML(store) {
    const sorted = store.settings.general.play_order !== "in_order";
    if (!store.queue.length) {
        return `<div class="empty"><h3>${t("The list is empty")}</h3><p>${t("Pick a brawler from the grid. One is enough to start.")}</p></div>`;
    }
    return `<ul>${store.queue.map((item, i) => {
        const own = item.playstyle && store.playstyles.items.find((style) => style.filename === item.playstyle);
        const goal = goalText(item) + (own ? ` · ${esc(own.name)}` : "");
        const at = `data-brawler="${esc(item.brawler)}"`;
        return `<li class="queue-row"><span class="num">${i + 1}</span>${portrait(item.brawler)}
            <div><strong>${title(item.brawler)}</strong><span class="muted">${goal}</span></div>
            <div class="row-actions">
                ${sorted ? "" : iconButton("up", t("Move {name} up", { name: title(item.brawler) }), `${at} data-do="up" ${i ? "" : "disabled"}`)
                + iconButton("down", t("Move {name} down", { name: title(item.brawler) }), `${at} data-do="down" ${i < store.queue.length - 1 ? "" : "disabled"}`)}
                ${iconButton("edit", t("Edit {name}", { name: title(item.brawler) }), `${at} data-do="edit"`)}
                ${iconButton("remove", t("Remove {name}", { name: title(item.brawler) }), `${at} data-do="remove"`)}
            </div></li>`;
    }).join("")}</ul>`;
}

function pickerHTML(store) {
    const chosen = new Set(store.queue.map((item) => item.brawler.toLowerCase()));
    const shown = store.brawlers.map((b) => b.name).filter((name) => name.toLowerCase().includes(search.trim().toLowerCase()));
    if (!shown.length) return `<p class="lead">${t("No brawler matches “{text}”.", { text: esc(search) })}</p>`;
    return shown.map((name) => `<button class="pick" type="button" data-pick="${esc(name)}" aria-pressed="${chosen.has(name.toLowerCase())}">
        <img class="portrait" src="/api/assets/brawlers/${encodeURIComponent(name)}" width="60" height="60" alt="" loading="lazy"><span>${title(name)}</span></button>`).join("");
}

function edit(store, name) {
    const item = store.queue.find((entry) => entry.brawler.toLowerCase() === name.toLowerCase());
    const values = item || { type: "trophies", push_until: store.settings.general.default_trophy_target, trophies: 0, wins: 0, win_streak: 0, automatically_pick: true };
    const input = (key, label) => `<label class="field">${t(label)}<input type="number" min="0" name="${key}" value="${values[key] ?? 0}" required></label>`;
    dialog(title(name), `<form>
        <label class="field">${t("Goal")}<select name="type"><option value="trophies">${t("Reach a number of trophies")}</option><option value="wins" ${values.type === "wins" ? "selected" : ""}>${t("Win a number of matches")}</option><option value="win_streak" ${values.type === "win_streak" ? "selected" : ""}>${t("Win a number of matches in a row")}</option></select></label>
        <div class="pair">${input("push_until", "Stop at")}${input("win_streak", "Current win streak")}</div>
        <div class="pair">${input("trophies", "Trophies now")}${input("wins", "Wins already made")}</div>
        <label class="field">${t("Play style")}<select name="playstyle"><option value="">${t("The common one")}</option>${store.playstyles.items.map((style) => `<option value="${esc(style.filename)}" ${style.filename === values.playstyle ? "selected" : ""}>${esc(style.name)}</option>`).join("")}</select></label>
        <label class="check"><input type="checkbox" name="automatically_pick" ${values.automatically_pick ? "checked" : ""}><span>${t("Select it in the game automatically. Turn off only if it is already selected.")}</span></label>
        <div class="actions"><button class="btn" type="button" data-close>${t("Cancel")}</button><button class="btn" type="submit">${t(item ? "Save" : "Add to the list")}</button></div></form>`,
    (box) => $("form", box).addEventListener("submit", async (event) => {
        event.preventDefault();
        const form = event.target;
        const payload = { brawler: item?.brawler || name, type: form.elements.type.value, playstyle: form.elements.playstyle.value, automatically_pick: form.elements.automatically_pick.checked };
        for (const key of ["push_until", "win_streak", "trophies", "wins"]) payload[key] = Number(form.elements[key].value);
        const result = await attempt(() => post("/api/queue", payload));
        if (!result) return;
        store.queue = result.items;
        box.close();
        update(store);
    }));
}

async function act(store, action, name) {
    if (action === "edit") return edit(store, name);
    let result;
    if (action === "remove") result = await del(`/api/queue/${encodeURIComponent(name)}`);
    if (action === "clear") {
        if (!await confirmBox(t("Empty the list?"), t("All the brawlers and their goals are removed."), t("Empty the list"))) return;
        result = await del("/api/queue");
    }
    if (action === "sync" || action === "fill") {
        result = await post("/api/queue/account", { add: action === "fill" });
        toast(result.added ? plural(result.added, "{n} brawler added.", "{n} brawlers added.") : action === "fill" ? "Every brawler you own is already in the list or above the goal." : "Trophies updated.");
    }
    if (action === "up" || action === "down") {
        const order = store.queue.map((item) => item.brawler);
        const i = order.indexOf(name), j = i + (action === "up" ? -1 : 1);
        [order[i], order[j]] = [order[j], order[i]];
        result = await post("/api/queue/reorder", { order });
    }
    if (result) store.queue = result.items;
    update(store);
    if (action === "up" || action === "down") {
        const buttons = $$("[data-do]", root).filter((b) => b.dataset.brawler === name && !b.disabled);
        (buttons.find((b) => b.dataset.do === action) || buttons[0])?.focus();
    }
}

export function show(element, store) {
    root = element;
    search = "";
    root.innerHTML = `<h1>${t("Brawlers")}</h1><p class="lead">${t(store.settings.bot.do_quests ? "For quests that name a brawler, the bot picks it by itself. This list is for everything else: the first one also does the quests open to any brawler." : "The bot plays these brawlers one at a time, each until its goal.")}</p>
        <p id="locked" class="notice" hidden>${t("The bot is running: changes to the list count from the next lobby.")}</p>
        <div class="columns section"><section><div class="section-head"><h2>${t("Your list")}</h2><span id="count" class="muted"></span></div>
            <label class="field">${t("Play them")}<select id="order">${Object.entries(ORDER).map(([value, label]) => `<option value="${value}" ${store.settings.general.play_order === value ? "selected" : ""}>${t(label)}</option>`).join("")}</select></label>
            <div id="queue" style="margin-top:16px"></div>
            <div class="actions" style="margin-top:20px"><button class="btn small" data-do="import">${t("Import from a file")}</button><button class="btn small" data-do="clear">${t("Empty the list")}</button><input id="file" type="file" accept=".json" hidden></div></section>
        <section><div class="section-head"><h2>${t("From your account")}</h2></div>
            <p class="lead">${t("Reads your real trophies from the official Brawl Stars API. It needs your player tag and an API key, in Settings, Brawl Stars account.")}</p>
            <div class="actions" style="margin:16px 0 40px"><button class="btn small" data-do="sync">${t("Update the trophies")}</button><button class="btn small" data-do="fill">${t("Add every brawler below {n} trophies", { n: number(store.settings.general.default_trophy_target) })}</button></div>
            <div class="section-head"><h2>${t("Add a brawler")}</h2></div><label class="field">${t("Search")}<input id="search" type="search" autocomplete="off"></label><div id="picker" class="picker"></div></section></div>`;
    root.addEventListener("click", (event) => {
        const button = event.target.closest("[data-do], [data-pick]");
        if (!button || button.disabled) return;
        if (button.dataset.pick) edit(store, button.dataset.pick);
        else if (button.dataset.do === "import") $("#file", root).click();
        else attempt(() => act(store, button.dataset.do, button.dataset.brawler));
    });
    $("#search", root).addEventListener("input", (event) => { search = event.target.value; update(store); });
    $("#file", root).addEventListener("change", async (event) => {
        const file = event.target.files[0];
        event.target.value = "";
        const result = file && await attempt(() => upload("/api/queue/import", file));
        if (result) { store.queue = result.items; update(store); }
    });
    $("#order", root).addEventListener("change", (event) => attempt(async () => {
        store.settings.general = await put("/api/settings/general", { play_order: event.target.value });
        store.queue = (await get("/api/queue")).items;
        update(store);
    }));
    update(store);
}

export function update(store) {
    const locked = store.runtime.is_running;
    $("#locked", root).hidden = !locked;
    $("#count", root).textContent = plural(store.queue.length, "{n} brawler", "{n} brawlers");
    $("#order", root).disabled = locked;
    $('[data-do="clear"]', root).disabled = locked || !store.queue.length;
    $('[data-do="sync"]', root).disabled = !store.queue.length;
    setHTML($("#queue", root), queueHTML(store));
    setHTML($("#picker", root), pickerHTML(store));
}

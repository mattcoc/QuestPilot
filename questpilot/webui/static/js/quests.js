import { get, post, put } from "./api.js";
import { language, list, number, plural, t } from "./i18n.js";
import { $, attempt, bar, esc, portrait, setHTML, signed, title, toast } from "./ui.js";
import { poll } from "./main.js";

const GROUPS = {
    mode: ["Other game mode", "The bot stays in the mode selected in the lobby, or cannot play this one."],
    social: ["Ranked, in a team or with friends", "The bot plays alone and does not enter Ranked."],
    pass: ["Needs the Brawl Pass", "These count only once the pass is bought."],
    unreadable: ["Not understood", "The text on the screen could not be read well enough to be sure."],
    done: ["Completed", ""],
};
const opened = new Set();
let root, shotTimer, shotUrl;

export function questTitle(quest) {
    const n = number(quest.goal);
    const verbs = { win: "Win {n} battles", play: "Play {n} battles", damage: "Deal {n} damage", defeat: "Defeat {n} enemies", trophies: "Gain {n} trophies", heal: "Heal {n} health", again: "Use Play Again {n} times" };
    if (!verbs[quest.kind]) return esc(quest.title);
    let text = t(verbs[quest.kind], { n });
    if (quest.brawlers.length) text += ` ${t("with {names}", { names: list(quest.brawlers.map(title)) })}`;
    if (quest.modes.length) text += ` ${t("in {modes}", { modes: list(quest.modes) })}`;
    if (quest.place) text += ` ${t({ ranked: "in Ranked", team: "in a team", friends: "with friends", club: "with the club" }[quest.place] || quest.place)}`;
    return text;
}

function duration(from) {
    const s = Math.max(0, Math.floor(Date.now() / 1000 - from));
    return [Math.floor(s / 3600), Math.floor(s / 60) % 60, s % 60].map((v) => String(v).padStart(2, "0")).join(":");
}

function questRow(quest, playing, compact) {
    const count = `${number(quest.current)} / ${number(quest.goal)}`;
    const crew = quest.brawlers.length
        ? quest.brawlers.map((name) => portrait(name, name === playing ? "current" : "")).join("")
        : `<span class="any">${t("Any brawler")}</span>`;
    return `<li class="quest">
        ${compact ? "" : `<div class="crew">${crew}</div>`}
        <div><p class="quest-title">${questTitle(quest)}</p></div>
        <div class="progress">${bar(quest.current, quest.goal, questTitle(quest))}<span class="num">${count}</span></div>
        <span class="quest-xp">${quest.xp ? `${number(quest.xp)} XP` : ""}</span></li>`;
}

const FOCUS = { win: "Playing to win", damage: "Playing for damage", defeat: "Playing to defeat enemies", heal: "Playing to heal" };

const GOALS = { trophies: "{now} of {goal} trophies", wins: "{now} of {goal} wins", win_streak: "{now} of {goal} wins in a row" };

export function goalText(item) {
    return t(GOALS[item.type], { now: number(item.current_value), goal: number(item.push_until) });
}

function goalList(store) {
    const { queue, runtime } = store;
    if (!queue.length) return "";
    return `<div class="section-head"><h2>${t("Your list")}</h2><a href="#brawlers">${t("Change the list")}</a></div>
        <ul>${queue.map((item, i) => `<li class="quest goal" ${runtime.is_running && !i ? 'aria-current="step"' : ""}><div class="crew">${portrait(item.brawler, runtime.is_running && !i ? "current" : "")}</div>
            <div><p class="quest-title">${title(item.brawler)}</p>${item.automatically_pick ? "" : `<p class="muted">${t("Select it yourself in the game: it is not picked automatically.")}</p>`}</div>
            <div class="progress">${bar(item.current_value, item.push_until, goalText(item))}<span class="num">${goalText(item)}<b>${item.push_until ? Math.min(100, Math.floor(100 * item.current_value / item.push_until)) : 0}%</b></span></div></li>`).join("")}</ul>
        <p class="lead">${t("The bot stops when every goal is reached.")}</p>`;
}

function modePicker({ modes, queue, runtime }) {
    if (!modes) return "";
    const { choice, open, best, names, playing } = modes;
    const option = (value, label) => `<option value="${value}" ${value === choice ? "selected" : ""}>${label}</option>`;
    const options = (keys) => keys.map((key) => option(key, names[key])).join("");
    const closed = Object.keys(names).filter((key) => !open.includes(key));
    const labels = best.map((key) => names[key]);
    const hint = choice === "auto"
        ? labels.length && queue.length ? t("For {name}, best first: {modes}.", { name: title(queue[0].brawler), modes: labels.join(", ") }) : t("Picks the mode that suits the brawler.")
        : choice === "lobby" ? t("Stays in the mode you select in the game.")
        : !open.length || open.includes(choice) || playing === choice ? ""
        : runtime.is_running && names[playing] ? t("{mode} is not open: playing {other} until it is.", { mode: names[choice], other: names[playing] })
        : t("{mode} is not open: the bot plays the mode in the lobby until it is.", { mode: names[choice] });
    return `<div class="mode"><label for="mode">${t("Mode for trophies")}</label>
        <select id="mode">${option("auto", t("Automatic, by brawler"))}${option("lobby", t("The one in the lobby"))}
            ${open.length ? `<optgroup label="${t("Open now")}">${options(open)}</optgroup><optgroup label="${t("Not open now")}">${options(closed)}</optgroup>` : `<optgroup label="${t("Modes")}">${options(closed)}</optgroup>`}</select>
        ${hint ? `<p class="muted">${hint}</p>` : ""}</div>`;
}

function now(store) {
    const { runtime, quests: data, queue, history, settings } = store;
    const on = runtime.is_running;
    const readNow = on && data && data.updated_at >= runtime.session_started_at;
    const doQuests = settings.bot.do_quests;
    const name = readNow && doQuests ? data.playing : queue[0]?.brawler;
    const todo = (data?.quests || []).filter((q) => q.status === "todo");
    const mine = todo.filter((q) => !q.brawlers.length || q.brawlers.includes(name));
    let heading, text;
    if (!queue.length) {
        heading = t("No brawler chosen");
        text = t(doQuests ? "Choose at least one: the bot plays it when a quest does not ask for a specific brawler." : "Choose at least one: the bot plays it until its goal.");
    } else if (!on) {
        heading = t("Ready");
        text = doQuests
            ? t(settings.bot.change_mode ? "Open Brawl Stars in the lobby, in English. The bot reads the quests and picks the mode and the brawler for each." : "Open Brawl Stars in the lobby, in English, with the mode you want to play. The bot reads the quests and picks the brawler for each.")
            : t(store.modes?.choice === "lobby" ? "Open Brawl Stars in the lobby, in English, with the mode you want to play. The bot plays your list and changes brawler when a goal is reached." : "Open Brawl Stars in the lobby, in English. The bot plays your list and changes brawler when a goal is reached.");
    } else if (runtime.state === "waiting") {
        heading = t("On a break");
        text = t("Goes on by itself: {time}.", { time: new Date(runtime.break_until * 1000).toLocaleString(language, { weekday: "long", hour: "2-digit", minute: "2-digit" }) });
    } else {
        heading = title(name);
        text = !doQuests ? `${goalText(queue[0])}${store.modes?.choice !== "lobby" && store.modes?.names[store.modes.playing] ? ` · ${store.modes.names[store.modes.playing]}` : ""} · ${t("Playing to win")}`
            : !readNow ? t("The quests are read at the next lobby.")
            : mine.length ? plural(mine.length, "Working on {n} quest", "Working on {n} quests") + (data.mode ? ` · ${data.mode}` : "") + (FOCUS[data.focus] ? ` · ${t(FOCUS[data.focus])}` : "")
            : t("No quest left to do: playing your list.");
    }
    const buttons = !queue.length ? `<a class="btn primary" href="#brawlers">${t("Choose brawlers")}</a>`
        : !on || runtime.state === "paused"
            ? `<button class="btn primary" data-run="start">${t(on ? "Resume" : "Start")}</button>`
            : `<button class="btn primary" title="${t("Pause after this match")}" data-run="pause" ${runtime.state !== "running" ? "disabled" : ""}>${t("Pause after this match")}</button>`;
    const session = history.session_summary;
    return `<div class="now">${queue.length && name ? portrait(name, "big") : ""}<div><h2>${heading}</h2><p class="muted">${text}</p></div></div>
        ${runtime.state === "error" ? `<p class="error">${esc(t(runtime.last_error))}</p>` : ""}
        ${!doQuests || settings.bot.trophies_after_quests ? modePicker(store) : ""}
        <div class="actions">${buttons}
            ${on ? `<button class="btn" data-run="stop" ${runtime.state === "stopping" ? "disabled" : ""}>${t("Stop")}</button>` : ""}
            ${doQuests ? `<label class="check"><input type="checkbox" id="after" ${settings.bot.trophies_after_quests ? "checked" : ""}><span>${t("After the quests, play for trophies")}</span></label>` : ""}
            ${doQuests ? `<label class="check"><input type="checkbox" id="modes" ${settings.bot.change_mode ? "checked" : ""}><span>${t("Change game mode for the quests")}</span></label>` : ""}
            ${runtime.state === "pausing" ? `<span class="pause-note">${t("Waiting for this match to end. No new match will start.")}</span>` : ""}
        </div>
        ${on ? `<div class="session"><span><strong>${number(session.total_matches)}</strong>${t(session.total_matches === 1 ? "match" : "matches")}</span>
            <span><strong>${number(session.wins)}</strong>${t(session.wins === 1 ? "win" : "wins")}</span>
            <span><strong>${signed(session.trophy_delta)}</strong>${t("trophies")}</span>
            <span id="clock"><strong>00:00:00</strong>${t("running time")}</span></div>` : ""}`;
}

function pass(data) {
    if (!data?.pass) return "";
    const { level, xp, goal } = data.pass;
    const gained = level - (data.pass_at_start?.level ?? level);
    return `<div class="pass"><strong>${t("Brawl Pass, level {level}", { level })}${gained > 0 ? ` (${t("+{n} this session", { n: gained })})` : ""}</strong>
        <span class="num">${number(xp)} / ${number(goal)} XP</span>${bar(xp, goal, t("Brawl Pass, level {level}", { level }))}</div>`;
}

function questList(store) {
    const data = store.quests;
    if (!data?.quests?.length) {
        return `<div class="empty"><h2>${t("No quests read yet")}</h2><p>${t("They appear here after Start, as soon as the bot reaches the lobby and opens the Quests screen.")}</p></div>`;
    }
    const playing = store.runtime.is_running && data.updated_at >= store.runtime.session_started_at ? data.playing : null;
    const todo = data.quests.filter((q) => ["todo", "later"].includes(q.status)).sort((a, b) => b.current / b.goal - a.current / a.goal);
    const mine = playing ? todo.filter((q) => q.status === "todo" && (!q.brawlers.length || q.brawlers.includes(playing))) : [];
    const later = todo.filter((q) => q.status === "todo" && !mine.includes(q));
    const modes = todo.filter((q) => q.status === "later");
    const rows = (quests, heading) => (quests.length ? `${mine.length || modes.length ? `<h3 class="group">${heading}</h3>` : ""}<ul>${quests.map((q) => questRow(q, playing)).join("")}</ul>` : "");
    const xp = todo.reduce((sum, q) => sum + (q.xp || 0), 0);
    const time = new Date(data.updated_at * 1000);
    const sameDay = time.toDateString() === new Date().toDateString();
    const read = time.toLocaleString(language, sameDay ? { timeStyle: "short" } : { dateStyle: "medium", timeStyle: "short" });
    const skipped = Object.entries(GROUPS).map(([key, [label, why]]) => {
        const rows = data.quests.filter((q) => q.status === key);
        return rows.length ? `<details class="skipped" data-group="${key}" ${opened.has(key) ? "open" : ""}><summary><strong>${t(label)}</strong><span class="num">${rows.length}</span><span class="muted">${t(why)}</span></summary>
            <ul>${rows.map((q) => questRow(q, null, true)).join("")}</ul></details>` : "";
    }).join("");
    return `<div class="section-head"><h2>${todo.length ? plural(todo.length, "{n} quest to do", "{n} quests to do") : t("Every quest the bot can do is done")}${xp ? ` · ${number(xp)} XP` : ""}</h2>
        <p class="muted">${t("Read at {time}. While running, the progress is updated after every match.", { time: read })}</p></div>
        ${todo.length ? rows(mine, t("Now, with {name}", { name: title(playing || "") })) + rows(later, t(playing ? "Later, with other brawlers" : "In this mode")) + rows(modes, t("Later, when the game offers their mode")) : `<p class="lead">${t(store.settings.bot.trophies_after_quests ? "New quests are looked for every hour while the bot plays your list." : "The bot stops when no quest is left.")}</p>`}
        ${skipped ? `<section class="section"><div class="section-head"><h2>${t("The bot skips these")}</h2></div>${skipped}</section>` : ""}`;
}

async function shot(store) {
    clearTimeout(shotTimer);
    const box = $("#shot", root);
    if (!box?.isConnected) return;
    if (store.runtime.is_running && !document.hidden) {
        const blob = await get("/api/screenshot").catch(() => null);
        if (!box.isConnected) return;
        box.classList.toggle("stale", !blob && !!shotUrl);
        if (blob && store.runtime.is_running) {
            const url = URL.createObjectURL(blob);
            box.innerHTML = `<img src="${url}" alt="${t("The game right now")}">`;
            if (shotUrl) URL.revokeObjectURL(shotUrl);
            shotUrl = url;
        }
    }
    shotTimer = setTimeout(() => shot(store), 3000);
}

async function run(action, store) {
    if (action === "quests" || action === "trophies") {
        const wanted = action === "quests";
        if (store.settings.bot.do_quests === wanted) return;
        store.settings.bot = await put("/api/settings/bot", { do_quests: wanted });
        if (root.isConnected) update(store);
        if (store.runtime.is_running) toast("It changes at the next lobby, after this match.");
    } else await post(`/api/runtime/${action}`);
    await poll();
}

export function show(element, store) {
    root = element;
    root.innerHTML = `<h1>${t("Dashboard")}</h1><div class="flight"><section class="panel">
        <div class="choice" role="group" aria-label="${t("What to play for")}">
            <button type="button" data-run="quests">${t("Quests")}</button>
            <button type="button" data-run="trophies">${t("Trophies")}</button>
        </div><div id="now"></div></section><div class="side"><figure><div class="screen"><div id="shot" class="shot"></div>
        <span class="stale-note">${t("Preview unavailable")}</span>
        <button id="zoom" aria-label="${t("Expand preview")}" title="${t("Expand preview")}" aria-pressed="false"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 10V4h6m4 0h6v6m0 4v6h-6m-4 0H4v-6"/></svg></button></div><figcaption>${t("Game screen")}<span>${t(store.settings.general.device_serial ? "Android device" : "Emulator")}</span></figcaption></figure><div id="pass"></div></div></div><section id="list" class="section"></section>`;
    const zoom = $("#zoom", root);
    const preview = $("figure", root);
    let resize;
    zoom.onclick = () => {
        const from = preview.getBoundingClientRect();
        resize?.cancel();
        const expanded = $(".flight", root).classList.toggle("expanded");
        zoom.setAttribute("aria-pressed", expanded);
        zoom.title = t(expanded ? "Shrink preview" : "Expand preview");
        zoom.setAttribute("aria-label", zoom.title);
        zoom.scrollIntoView({ block: "nearest" });
        if (matchMedia("(prefers-reduced-motion: no-preference)").matches) {
            const to = preview.getBoundingClientRect();
            resize = preview.animate([
                { transform: `translate(${from.left - to.left}px, ${from.top - to.top}px) scale(${from.width / to.width}, ${from.height / to.height})` },
                { transform: "none" },
            ], { duration: 350, easing: "cubic-bezier(.22,1,.36,1)" });
        }
    };
    root.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && $(".expanded", root)) zoom.click();
    });
    root.addEventListener("click", async (event) => {
        const button = event.target.closest("[data-run]");
        if (!button) return;
        button.disabled = true;
        await attempt(() => run(button.dataset.run, store));
        button.disabled = false;
        update(store);
    });
    root.addEventListener("change", (event) => {
        const { id, checked, value } = event.target;
        if (id === "mode") {
            attempt(async () => {
                store.settings.bot = await put("/api/settings/bot", { trophy_mode: value });
                toast(store.runtime.is_running ? "It changes at the next lobby, after this match." : "Saved.");
                await poll();
            }).then(() => $("#mode", root)?.focus());
            return;
        }
        const key = { after: "trophies_after_quests", modes: "change_mode" }[id];
        if (!key) return;
        attempt(async () => {
            store.settings.bot = await put("/api/settings/bot", { [key]: checked });
            toast("Saved.");
        }).then(() => {
            update(store);
            $(`#${id}`, root)?.focus();
        });
    });
    root.addEventListener("toggle", (event) => {
        const key = event.target.dataset?.group;
        if (key) opened[event.target.open ? "add" : "delete"](key);
    }, true);
    update(store);
    shot(store);
}

export function update(store) {
    const doQuests = store.settings.bot.do_quests;
    const choice = $(".choice", root);
    const mode = doQuests ? "quests" : "trophies";
    const switched = choice.dataset.mode && choice.dataset.mode !== mode;
    if (choice.dataset.mode !== mode) {
        choice.dataset.mode = mode;
        for (const button of choice.children) button.setAttribute("aria-pressed", button.dataset.run === mode);
    }
    setHTML($("#now", root), now(store));
    setHTML($("#pass", root), doQuests ? pass(store.quests) : "");
    setHTML($("#list", root), doQuests ? questList(store) : goalList(store));
    if (switched && matchMedia("(prefers-reduced-motion: no-preference)").matches) {
        for (const area of root.querySelectorAll("#now, #pass, #list")) {
            area.getAnimations().forEach(animation => animation.cancel());
            area.animate([
                { opacity: 0, transform: `translateX(${doQuests ? -14 : 14}px)` },
                { opacity: 1, transform: "none" },
            ], { duration: 310, delay: area.id === "list" ? 55 : 0, fill: "backwards", easing: "cubic-bezier(.22,1,.36,1)" });
        }
    }
    const clock = $("#clock strong", root);
    if (clock && store.runtime.session_started_at) clock.textContent = duration(store.runtime.session_started_at);
    const box = $("#shot", root);
    if (!store.runtime.is_running && shotUrl) {
        URL.revokeObjectURL(shotUrl);
        shotUrl = null;
        box.classList.remove("stale");
    }
    if (!store.runtime.is_running || !box.firstChild) setHTML(box, `<p>${t(store.runtime.is_running ? "Waiting for the first image of the game." : "The game screen appears here while the bot is running.")}</p>`);
    else box.lastHTML = null;
}

export function leave() {
    clearTimeout(shotTimer);
    if (shotUrl) URL.revokeObjectURL(shotUrl);
    shotUrl = null;
}

import { get, post, put, del, upload } from "./api.js";
import { language, languages, plural, setLanguage, t } from "./i18n.js";
import { $, $$, attempt, confirmBox, dialog, esc, toast } from "./ui.js";
import { offerTuning } from "./tuning.js";
import { showUpdate } from "./main.js";

const toggle = (section, key, label, help, more) => ({ section, key, label, help, type: "checkbox", ...more });
const num = (section, key, label, help, more) => ({ section, key, label, help, type: "number", ...more });
const text = (section, key, label, help, more) => ({ section, key, label, help, type: "text", ...more });
const choice = (section, key, label, help, options, more) => ({ section, key, label, help, type: "select", options, ...more });
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const daily = { only: "daily" }, cycle = { only: "cycle" }, paused = { only: "pause" };

const PAGES = {
    play: ["Play", [["", [
        toggle("bot", "do_quests", "Do quests", "Reads the quests in the lobby and plays the brawlers they ask for. Off, it only plays your list for trophies. The game must be in English."),
        toggle("bot", "trophies_after_quests", "After the quests, play for trophies", "Goes on with your list and looks for new quests every hour. Off, the bot stops when no quest is left."),
        toggle("bot", "change_mode", "Change game mode for the quests", "Opens the mode menu and plays the mode worth the most quest XP, in Showdown as a Trio when it is open. Off, it stays in the mode selected in the lobby."),
        num("bot", "quest_check_every", "Read the whole quest list after", "How many matches without progress on the results screen. A completed quest always asks for a new reading.", { min: 1 }),
        toggle("bot", "play_the_ball", "Play the ball", "In Brawl Ball, goes for the ball, carries it around the walls and shoots at the goal. Only play styles written for it use this."),
        toggle("bot", "dodge_projectiles", "Dodge projectiles", "Sidesteps fast shots. Uses some more CPU: turn it off if the bot is slow."),
        toggle("bot", "lead_aim", "Aim ahead of moving enemies", "Shoots where the enemy is going instead of where it is. Brawlers that throw over walls keep the automatic aim."),
        toggle("bot", "learned_aim", "Learned aim", "Experimental. A small neural network, trained on recorded matches, guesses where the enemy is going. Needs the option above."),
        toggle("bot", "aim_supers", "Aim the Super", "Turrets go in front, healing goes to the teammate, Piper jumps away and the rest lands on the target. Off, the game aims it."),
        toggle("bot", "avoid_hazards", "Avoid dangerous ground", "Walks around ground that hurts, leaves it at once and goes to healing pads when badly hurt."),
        toggle("bot", "collect_cubes", "Collect power cubes", "In Showdown, breaks the boxes nearby and picks up the cubes when no enemy is close."),
        toggle("bot", "camp_bushes", "Hide in bushes in Showdown", "Stays hidden longer, moves from bush to bush and shoots only at close enemies. Fewer fights, slower quests."),
        toggle("bot", "online_stats", "Use online statistics to choose the brawler", "Once a week reads the win rates of every mode from BrawlPick and the attack ratings from BrawlAPI. Nothing about you is sent. Off, only the role and your own matches count."),
        toggle("bot", "coach_tuning", "Let the coach try changes", "Tries small changes to where the bot stands in fights, when it retreats, its distance and when it goes for the ball. Off, it uses the original play style. Only play styles written for it use this."),
        toggle("bot", "play_again_on_win", "Play again after a win", "Starts another match right after a win."),
        num("bot", "switch_brawler_after_losses", "Change brawler after losses in a row", "The brawler goes to the end of your list and the next one plays. 0 means never. Quest brawlers are not changed.", { min: 0 }),
        toggle("bot", "emotes", "Send emotes", "Now and then, when no enemy is around and more often next to a teammate. Never from a bush."),
        toggle("bot", "spin_when_safe", "Spin when safe", "Walks in small circles while it waits in a bush or next to a teammate, with no enemy around."),
        num("general", "run_for_minutes", "Stop after (minutes)", "0 means no limit.", { min: 0 }),
        num("general", "default_trophy_target", "Default trophy goal", "Used when you add a brawler to the list.", { min: 0 }),
    ]]]],
    schedule: ["Schedule", [["", [
        choice("general", "schedule_mode", "When to play", "Press Start once: the bot then plays and takes breaks by itself. The match in progress is always finished first, for ten minutes at most, and the PC does not go to sleep.", [["off", "Always, until I stop it"], ["daily", "At some hours of the day"], ["cycle", "In turns of play and rest"]]),
        { section: "general", key: "schedule_days", label: "Days", help: "", type: "days", ...daily },
        text("general", "schedule_start", "Starts at", "The time of this PC.", { type: "time", ...daily }),
        num("general", "schedule_hours", "Plays for (hours)", "It can go past midnight.", { min: 0.1, step: 0.1, ...daily }),
        num("general", "schedule_play_minutes", "Plays for (minutes)", "", { min: 1, ...cycle }),
        num("general", "schedule_rest_minutes", "Rests for (minutes)", "", { min: 1, ...cycle }),
        toggle("general", "schedule_pause", "Pause every day", "The bot stops at these hours, whatever is chosen above, and then goes on by itself."),
        text("general", "schedule_pause_from", "Pause from", "The time of this PC.", { type: "time", ...paused }),
        text("general", "schedule_pause_to", "Pause until", "It can go past midnight.", { type: "time", ...paused }),
        choice("general", "schedule_break", "During a break", "Only MuMuPlayer can be closed and opened again by the bot. With another emulator, it closes the game.", [["wait", "Wait in the lobby"], ["close_game", "Close Brawl Stars"], ["close_emulator", "Close MuMuPlayer"]], { only: "daily cycle pause" }),
    ]]]],
    styles: ["Play style", []],
    emulator: ["Emulator", [["", [
        num("general", "emulator_port", "Emulator port", "The ADB port. MuMuPlayer normally uses 16384.", { button: ["devices", "Find"] }),
        text("general", "device_serial", "Tablet or phone", "Plays on a real Android device connected with a USB cable. Empty, it uses the emulator. The screen is set to 16:9 while the bot plays, then goes back.", { button: ["devices", "Find"] }),
        toggle("general", "mumu_capture", "Read the picture straight from MuMuPlayer", "Experimental. Sees the game about 30 ms earlier than the video. If it does not work, the bot goes back to the video by itself. MuMuPlayer only."),
        toggle("general", "restart_emulator_on_adb_crash", "Restart MuMuPlayer when it stops answering", "Only when connecting again did not work, and once every ten minutes at most."),
        choice("general", "cpu_or_gpu", "Run the vision on", "Automatic tries CUDA, then DirectML, then the CPU. Needs a full restart.", [["auto", "Automatic"], ["gpu", "GPU"], ["cpu", "CPU"]]),
        text("general", "max_fps", "Frame limit", "A number, or auto."),
        text("general", "used_threads", "Threads", "A number, or auto."),
        text("general", "brawl_stars_package", "Game package", "Android name used to restart Brawl Stars."),
    ]]]],
    account: ["Brawl Stars account", [["", [
        text("general", "player_tag", "Player tag", "The one under your name in the game, starting with #. Only needed to read your trophies from the official API."),
        text("webhook", "brawl_stars_key", "API key", "Create it at developer.brawlstars.com for your internet address. It stays on this computer and is sent only to the Brawl Stars API.", { type: "password", secret: true }),
    ]]]],
    notify: ["Notifications", [["Telegram", [
        text("webhook", "telegram_token", "Bot token", "From @BotFather. It stays on this computer. The bot takes the QuestPilot name and picture the first time.", { type: "password", secret: true }),
        text("webhook", "telegram_chat_id", "Chat ID", "The only chat the bot writes to and answers. Write /help for the list of commands."),
    ]], ["When to write", [
        num("webhook", "ping_every_x_match", "Every so many matches", "0 turns it off.", { min: 0 }),
        num("webhook", "ping_every_x_minutes", "Every so many minutes", "0 turns it off.", { min: 0 }),
        toggle("webhook", "ping_when_target_is_reached", "When a quest or a goal is completed", "Also every 100 trophies of a brawler played for trophies."),
        toggle("webhook", "ping_when_stuck", "When the bot gets stuck", ""),
    ]], ["Discord", [
        text("webhook", "webhook_url", "Webhook address", "Where notifications are posted.", { type: "password", secret: true }),
        text("webhook", "discord_bot_token", "Bot token", "For the remote commands. Needs a full restart. The bot takes the QuestPilot name and picture the first time, and shows whether it is running, paused or stopped.", { type: "password", secret: true }),
        text("webhook", "discord_id", "Your user ID", "Who gets mentioned and may use the commands."),
        text("webhook", "discord_guild_id", "Server ID", "Where the commands are installed."),
        text("webhook", "discord_client_id", "Application ID", "Shows Playing QuestPilot on your Discord profile, with the brawler and what the bot is doing. Discord must be open."),
    ]]]],
    interface: ["Interface", [["", [
        choice("local", "language", "Language", "", languages),
        choice("local", "style", "Style", "", [["win11", "Windows 11"], ["win10", "Windows 10"], ["win7", "Windows 7"], ["xp", "Windows XP"], ["win98", "Windows 98"], ["mac", "macOS"], ["linux", "Linux"]]),
        choice("local", "theme", "Theme", "", [["default", "Style default"], ["auto", "System"], ["light", "Light"], ["dark", "Dark"]]),
        choice("general", "interface_mode", "Open in", "Needs a full restart. With no window, the interface stays reachable at its address.", [["desktop", "Its own window"], ["browser", "The browser"], ["headless", "No window"]]),
        toggle("general", "auto_load_queue_on_startup", "Remember the brawler list", "Loads the last list when QuestPilot opens."),
        toggle("general", "check_updates", "Look for new versions", "Every six hours, on the QuestPilot page on GitHub. Nothing is installed until you choose to."),
        toggle("general", "usage_stats", "Anonymous user count", "Once a day sends a random install ID and the version to the PylaAI project. No player tag, account or token."),
    ]]]],
    advanced: ["Advanced", [["Detection", [
        num("bot", "entity_detection_confidence", "Player and enemy confidence", "From 0 to 1. Higher means fewer mistakes but more misses.", { step: 0.05 }),
        num("bot", "wall_detection_confidence", "Wall confidence", "From 0 to 1.", { step: 0.05 }),
        num("bot", "state_detection_confidence", "Screen confidence", "From 0 to 1. Used to recognise menus and end screens.", { step: 0.05 }),
        num("bot", "perceived_tile_size", "Tile size (pixels)", "Used for movement and for aiming around walls."),
        num("bot", "super_pixels_minimum", "Super threshold", "Yellow pixels that mean the super is ready."),
        num("bot", "gadget_pixels_minimum", "Gadget threshold", "Green pixels that mean the gadget is ready."),
        num("bot", "hypercharge_pixels_minimum", "Hypercharge threshold", "Purple pixels that mean the hypercharge is ready."),
        num("bot", "idle_pixels_minimum", "Idle threshold", "Gray pixels that mean the game is idle."),
    ]], ["Movement", [
        toggle("bot", "movement_smoothing", "Smooth movement", "Turns the joystick instead of making it jump. Dodging and leaving danger stay immediate."),
        num("bot", "minimum_movement_delay", "Shortest time between moves (s)", "", { step: 0.1 }),
        num("bot", "unstuck_movement_delay", "Free itself after (s)", "How long it can be blocked before it tries another way.", { step: 0.1 }),
        num("bot", "unstuck_movement_hold_time", "Free itself for (s)", "", { step: 0.1 }),
        num("bot", "seconds_to_hold_attack_after_reaching_max", "Hold a full attack for (s)", "Only brawlers that charge their attack.", { step: 0.1 }),
        toggle("debug", "re_apply_movement", "Repeat the same movement", "Keeps sending the joystick even when the target has not changed."),
    ]], ["Checks, in seconds", [
        num("timers", "super", "Super", "", { step: 0.1 }), num("timers", "gadget", "Gadget", "", { step: 0.1 }), num("timers", "hypercharge", "Hypercharge", "", { step: 0.1 }),
        num("timers", "wall_detection", "Walls", "", { step: 0.1 }), num("timers", "state_check", "Which screen is open", "", { step: 0.1 }), num("timers", "idle", "Idle game", "", { step: 0.1 }),
        num("timers", "no_detection_proceed", "Press on when nobody is seen", "", { step: 0.1 }), num("timers", "check_if_brawl_stars_crashed", "Game crashed", "", { step: 0.1 }),
        num("timers", "no_detections_restart", "Restart the game if the brawler is not seen for", ""), num("timers", "frozen_screen_restart", "Restart the game if the screen is frozen for", "0 turns it off."),
    ]], ["Other", [
        num("general", "trophies_multiplier", "Trophy multiplier", "For events that give more trophies.", { min: 1 }),
        toggle("debug", "press_showdown_exit", "Leave Showdown when out", "Turn it off for friendly matches."),
        toggle("debug", "match_logging", "Save match data", "Writes compressed files in match_logs."),
        toggle("debug", "debug_view", "Debug window", "Shows what the bot sees."),
        num("debug", "debug_view_fps", "Debug window frame limit", "", { min: 1 }),
        toggle("debug", "verbose_debug", "Detailed log", ""),
        toggle("debug", "state_finder_debug", "Log the screen recognition", ""),
    ]]]],
};
const RESETS = [["bot", "Play, detection and movement"], ["timers", "Checks"], ["general", "Emulator and interface"], ["debug", "Debug"], ["webhook", "Notifications, tokens and API key included"]];
let root, store, page = "play";

const local = {
    get language() { return language; },
    get style() { return document.documentElement.dataset.style; },
    get theme() { return document.documentElement.dataset.theme || "auto"; },
};

function field(f) {
    const id = `set-${f.section}-${f.key}`;
    const value = f.section === "local" ? local[f.key] : store.settings[f.section][f.key];
    const at = `id="${id}" data-section="${f.section}" data-key="${f.key}" ${f.help ? `aria-describedby="${id}-help"` : ""}`;
    const secret = f.secret && store.settings[f.section]._secret_status?.[f.key];
    let input;
    const { schedule_mode: mode, schedule_pause: pause } = store.settings.general;
    if (f.only && !f.only.includes(mode) && !(pause && f.only.includes("pause"))) return "";
    if (f.type === "days") return `<div class="setting"><div id="${id}"><strong>${t(f.label)}</strong></div><div class="days" role="group" aria-labelledby="${id}">${DAYS.map((day, i) => `<label><input type="checkbox" data-day="${i}" ${value.includes(i) ? "checked" : ""}><span>${t(day)}</span></label>`).join("")}</div></div>`;
    if (f.type === "checkbox") input = `<input type="checkbox" ${at} ${value ? "checked" : ""}>`;
    else if (f.type === "select") input = `<select ${at}>${f.options.map(([v, label]) => `<option value="${v}" ${v === value ? "selected" : ""}>${t(label)}</option>`).join("")}</select>`;
    else input = `<input type="${f.type}" ${at} value="${esc(value ?? "")}" ${f.min !== undefined ? `min="${f.min}"` : ""} step="${f.step || (f.type === "number" ? "any" : "")}" autocomplete="off" ${f.secret ? `placeholder="${esc(secret?.configured ? t("Saved: {masked}", { masked: secret.masked || "•••" }) : t("Not set"))}"` : ""}>`;
    if (f.button) input = `<div class="with-btn">${input}<button class="btn small" data-tool="${f.button[0]}">${t(f.button[1])}</button></div>`;
    if (secret?.configured) input = `<div class="with-btn">${input}<button class="btn small" data-forget="${f.key}" data-label="${esc(f.label)}">${t("Delete")}</button></div>`;
    return `<div class="setting"><div><label for="${id}">${t(f.label)}</label>${f.help ? `<p id="${id}-help">${t(f.help)}</p>` : ""}</div>${input}</div>`;
}

function option(style, o) {
    const id = `opt-${style.filename}-${o.key}`, value = style.values[o.key];
    const at = `id="${esc(id)}" data-option="${o.key}" ${o.help ? `aria-describedby="${esc(id)}-help"` : ""}`;
    const input = o.type === "toggle" ? `<input type="checkbox" ${at} ${value ? "checked" : ""}>`
        : o.type === "choice" ? `<select ${at}>${o.choices.map((c) => `<option value="${esc(c.value)}" ${c.value === value ? "selected" : ""}>${esc(t(c.label))}</option>`).join("")}</select>`
        : `<input type="number" ${at} value="${value}" ${o.min !== null ? `min="${o.min}"` : ""} ${o.max !== null ? `max="${o.max}"` : ""} step="${o.step || "any"}" autocomplete="off">`;
    return `<div class="setting"><div><label for="${esc(id)}">${esc(t(o.label))}${o.unit ? ` (${esc(t(o.unit))})` : ""}</label>${o.help ? `<p id="${esc(id)}-help">${esc(t(o.help))}</p>` : ""}</div>${input}</div>`;
}

function styles() {
    const current = store.playstyles.current;
    return `<h2>${t("Play style")}</h2><p class="lead">${t("How the bot moves and attacks. Choose one written for the brawlers and the mode you play.")}</p><div style="margin-top:16px">${store.playstyles.items.map((s) =>
        `<div class="style-row"><div><strong>${esc(s.name)}</strong> ${s.is_active ? `<span class="flag">${t("In use")}</span>` : ""}<p>${esc(t(s.description))}</p><p>${esc([s.author, s.date].filter(Boolean).join(", "))}</p></div>
        ${s.is_active ? "" : `<div class="actions"><button class="btn small" data-use="${esc(s.filename)}" aria-label="${esc(t("Use {name}", { name: s.name }))}">${t("Use")}</button><button class="btn small" data-drop="${esc(s.filename)}" data-label="${esc(s.name)}" aria-label="${esc(t("Delete {name}", { name: s.name }))}">${t("Delete")}</button></div>`}</div>`).join("")}</div>
        <div class="actions" style="margin-top:20px"><button class="btn" data-tool="style">${t("Add a .pyla file")}</button><input id="styleFile" type="file" accept=".pyla" hidden></div>
        ${current?.options.length ? `<h2>${t("Options of {name}", { name: esc(current.name) })}</h2><p class="lead" style="margin-bottom:16px">${t("They apply from the next lobby.")}</p>${current.options.map((o) => option(current, o)).join("")}` : ""}`;
}

function render() {
    const [, groups] = PAGES[page];
    const extra = page === "emulator" ? `<h2>${t("Settings for this PC")}</h2><p class="lead">${t("Reads the components, tests how fast they run the vision and changes the settings to suit them. The bot must be stopped.")}</p><div class="actions" style="margin-top:16px"><button class="btn" data-tool="tuning">${t("Adapt to this PC")}</button></div>
            <h2>${t("Speed test")}</h2><p class="lead">${t("Measures how long it takes from an action to seeing it on screen. The bot must be stopped.")}</p><div class="actions" style="margin-top:16px"><button class="btn" data-tool="benchmark">${t("Test the emulator")}</button></div>`
        : page === "interface" ? `<h2>${t("Updates")}</h2><p class="lead">${t("This is QuestPilot {version}.", { version: store.version })}</p><div class="actions" style="margin-top:16px"><button class="btn" data-tool="updates">${t("Look for updates")}</button></div>`
        : page === "advanced" ? `<h2>${t("Copy from another folder")}</h2><p class="lead">${t("Takes the settings from an older installation of PylaAI or QuestPilot. The bot must be stopped.")}</p><div class="actions" style="margin-top:16px"><button class="btn" data-tool="import">${t("Copy settings")}</button></div>
            <h2>${t("Back to the initial values")}</h2><div class="actions">${RESETS.map(([key, label]) => `<button class="btn small" data-reset="${key}" data-label="${esc(label)}">${t(label)}</button>`).join("")}</div>` : "";
    root.innerHTML = `<h1>${t("Settings")}</h1><p class="notice" ${store.runtime.is_running ? "" : "hidden"}>${t("Most changes apply the next time the bot is started.")}</p>
        <div class="settings"><nav class="subnav" aria-label="${t("Settings")}">${Object.entries(PAGES).map(([key, [label]]) => `<button type="button" data-page="${key}" ${key === page ? 'aria-current="true"' : ""}>${t(label)}</button>`).join("")}</nav>
        <div>${page === "styles" ? styles() : groups.map(([label, fields]) => `<h2>${t(label || PAGES[page][0])}</h2>${fields.map(field).join("")}`).join("") + extra}</div></div>`;
}

async function saveOption(input) {
    const style = store.playstyles.current, key = input.dataset.option;
    const value = input.type === "checkbox" ? input.checked : input.type === "number" ? input.valueAsNumber : input.value;
    if (input.type === "number" && (Number.isNaN(value) || !input.checkValidity())) {
        input.value = style.values[key];
        toast("That value is not valid: the previous one was kept.");
        return;
    }
    store.playstyles = (await put("/api/playstyles/options", { filename: style.filename, values: { [key]: value } })).playstyles;
    toast("Saved.");
}

async function saveDays() {
    const days = $$("[data-day]:checked", root).map((input) => input.dataset.day).join("");
    try {
        store.settings.general = await put("/api/settings/general", { schedule_days: days });
        toast("Saved.");
    } catch (error) {
        toast(error.message);
        render();
    }
}

async function save(input) {
    const { section, key } = input.dataset;
    const value = input.type === "checkbox" ? input.checked : input.value.trim();
    if (section === "local") {
        if (key === "language") {
            store.settings.general = await put("/api/settings/general", { language: value });
            return setLanguage(store.settings.general.language);
        }
        document.documentElement.dataset[key] = value;
        try {
            localStorage.setItem(key === "style" ? "questpilotStyle" : "questpilotTheme", value);
        } catch {
            toast("Appearance changed for this session only.");
        }
        return;
    }
    if (input.type === "password" && !value) return;
    if (input.type === "number" && (value === "" || !input.checkValidity())) {
        input.value = store.settings[section][key];
        toast("That value is not valid: the previous one was kept.");
        return;
    }
    try {
        store.settings[section] = await put(`/api/settings/${section}`, { [key]: value });
        toast("Saved.");
        if (input.type === "password") render();
        if (key === "schedule_mode" || key === "schedule_pause") {
            render();
            $(`#set-general-${key}`, root).focus();
        }
    } catch (error) {
        toast(error.message);
        render();
    }
}

function devices() {
    dialog(t("Choose where to play"), `<p class="lead" data-status role="status"></p><div class="stack" data-list></div><div class="actions"><button class="btn" data-deep>${t("Search every port")}</button><button class="btn" data-close>${t("Close")}</button></div>`, (box) => {
        const status = $("[data-status]", box), deepButton = $("[data-deep]", box);
        const scan = async (deep) => {
            deepButton.disabled = true;
            status.textContent = t(deep ? "Searching every port. It can take a minute." : "Searching the usual ports.");
            try {
                const found = await (deep ? post("/api/adb/devices/scan", { deep: true }) : get("/api/adb/devices"));
                status.textContent = found.devices.length ? t("Choose the one running Brawl Stars.") : t("Nothing found. Open the emulator, or connect the tablet or phone, turn on ADB or USB debugging and try again.");
                $("[data-list]", box).innerHTML = found.devices.map((d) => d.ready === false ? `<p>${t("{name}: unlock it, allow USB debugging and search again.", { name: esc(d.serial) })}</p>`
                    : `<button class="btn" data-choose="${esc(d.serial)}" data-port="${d.port ?? ""}">${d.port ? `${t("Emulator")} ${esc(d.serial)}` : esc(`${d.name || t("Tablet or phone")} (${d.serial})`)}${d.selected ? ` (${t("In use")})` : ""}</button>`).join("");
            } catch (error) { status.textContent = t(error.message); }
            deepButton.disabled = false;
        };
        deepButton.addEventListener("click", () => scan(true));
        $("[data-list]", box).addEventListener("click", (event) => attempt(async () => {
            const button = event.target.closest("[data-choose]");
            if (!button) return;
            const { port, choose } = button.dataset;
            store.settings.general = await put("/api/settings/general", port ? { emulator_port: port, device_serial: "" } : { device_serial: choose });
            box.close();
            render();
            toast("Saved.");
        }));
        scan(false);
    });
}

async function updates() {
    const button = $('[data-tool="updates"]', root);
    button.disabled = true;
    try {
        const { update } = await post("/api/update/check");
        showUpdate(update);
        toast(update.latest ? t("QuestPilot {version} is available.", { version: update.latest }) : "You have the latest version.");
    } finally {
        button.disabled = false;
    }
}

function importSettings() {
    dialog(t("Copy settings"), `<form><label class="field">${t("Folder")}<input type="text" name="folder" required placeholder="C:\\...\\cfg"></label><p data-status role="status"></p><div class="actions"><button class="btn" type="button" data-close>${t("Close")}</button><button class="btn" type="submit">${t("Copy settings")}</button></div></form>`,
        (box) => $("form", box).addEventListener("submit", async (event) => {
            event.preventDefault();
            const status = $("[data-status]", box);
            try {
                const result = await post("/api/settings/import", { folder_path: event.target.elements.folder.value });
                const fresh = await get("/api/bootstrap");
                store.settings = fresh.settings;
                store.playstyles = fresh.playstyles;
                status.textContent = `${t(result.message)} ${plural(result.skipped, "{n} value skipped.", "{n} values skipped.")}`;
                render();
            } catch (error) { status.textContent = t(error.message); }
        }));
}

function report(job) {
    if (!job) return `<p>${t("Starting…")}</p>`;
    if (job.error) return `<p class="error">${esc(t(job.error))}</p>`;
    if (job.running || !job.result) return `<ul>${(job.progress || []).map((line) => `<li>${esc(line)}</li>`).join("") || `<li>${t("Starting…")}</li>`}</ul>`;
    const r = job.result, ratings = r.verdict?.ratings || {};
    const ms = (v) => `${Math.round(v)} ms`;
    const row = (label, part, value, rating) => part ? `<div class="result"><span>${t(label)}</span><span>${part.ok ? value(part) : esc(part.reason || t("not measured"))}${ratings[rating] ? ` <strong>${t(ratings[rating])}</strong>` : ""}</span></div>` : "";
    return `${row("From an action to seeing it", r.emulator_delay, (p) => ms(p.delay_ms.median), "emulator_delay")}
        ${row("Age of each image", r.frame_age, (p) => ms(p.age_ms.median), "frame_age")}
        ${row("Images received", r.capture, (p) => `${Math.round(p.fps)} fps`, "capture")}
        ${row("Bot work on each image", r.processing, (p) => ms(p.frame_ms), "bot_processing")}
        ${row("Touch", r.input_latency, (p) => ms(p.input_ms.median))}
        ${row("Ping to the game", r.ping, (p) => ms(p.rtt_ms.median))}
        <p>${esc(t(r.verdict?.summary || ""))}</p><ul class="muted">${[...(r.verdict?.notes || []), ...(r.verdict?.tips || [])].map((line) => `<li>${esc(t(line))}</li>`).join("")}</ul>`;
}

function benchmark() {
    const check = (name, label, help) => `<label class="check"><input type="checkbox" name="${name}" checked><span><strong>${t(label)}</strong><br>${t(help)}</span></label>`;
    dialog(t("Test the emulator"), `<p class="lead">${t("Keep Brawl Stars open in the lobby. The Android notification shade opens and closes a few times. It takes about a minute.")}</p>
        <form>${check("frame_age", "Age of each image", "Installs a tiny test app and removes it at the end.")}${check("input_latency", "Touch", "Installs a tiny test app and removes it at the end.")}${check("ping", "Ping to the game", "Nothing is installed.")}
        <div class="actions"><button class="btn" type="button" data-close>${t("Close")}</button><button class="btn" type="submit">${t("Start the test")}</button></div></form><div class="stack" data-report role="status"></div>`,
    (box) => $("form", box).addEventListener("submit", async (event) => {
        event.preventDefault();
        const options = Object.fromEntries($$("input", event.target).map((input) => [input.name, input.checked]));
        const output = $("[data-report]", box);
        $('[type="submit"]', box).remove();
        try {
            let job = (await post("/api/benchmark/start", options)).benchmark;
            while (box.isConnected) {
                output.innerHTML = report(job);
                if (!job?.running) break;
                await new Promise((done) => setTimeout(done, 700));
                job = (await get("/api/benchmark/status")).benchmark;
            }
        } catch (error) { output.innerHTML = `<p class="error">${esc(t(error.message))}</p>`; }
    }));
}

async function click(button) {
    const { page: next, tool, forget, use, drop, reset, label } = button.dataset;
    if (next) {
        page = next;
        render();
        $(`[data-page="${next}"]`, root).focus();
    } else if (tool) {
        return ({ devices, benchmark, updates, tuning: () => offerTuning(store, render), import: importSettings, style: () => $("#styleFile", root).click() })[tool]();
    } else if (forget) {
        if (!await confirmBox(t("Delete “{name}”?", { name: t(label) }), t("You will have to enter it again to use it."), t("Delete"))) return;
        store.settings.webhook = await put("/api/settings/webhook", { [forget]: "", _clear_secrets: [forget] });
        render();
    } else if (use) {
        const result = await put("/api/playstyles/active", { filename: use });
        store.playstyles = result.playstyles || (await get("/api/playstyles"));
        render();
    } else if (drop) {
        if (!await confirmBox(t("Delete “{name}”?", { name: label }), t("The play style file is removed from this computer."), t("Delete"))) return;
        store.playstyles = (await del(`/api/playstyles/${encodeURIComponent(drop)}`)).playstyles;
        render();
    } else if (reset) {
        if (!await confirmBox(t("Go back to the initial values?"), `${t(label)}. ${t("Your current values are lost.")}`, t("Restore"))) return;
        store.settings[reset] = await post(`/api/settings/${reset}/reset`);
        render();
        toast("Saved.");
    }
}

export function show(element, data) {
    root = element;
    store = data;
    const wanted = location.hash.split("/")[1];
    if (Object.hasOwn(PAGES, wanted)) page = wanted;
    render();
    root.addEventListener("click", (event) => {
        const button = event.target.closest("button");
        if (button) attempt(() => click(button));
    });
    root.addEventListener("change", (event) => {
        if (event.target.id === "styleFile") {
            attempt(async () => { store.playstyles = (await upload("/api/playstyles/import", event.target.files[0])).playstyles; render(); });
        } else if (event.target.dataset.option) attempt(() => saveOption(event.target));
        else if (event.target.dataset.day) saveDays();
        else if (event.target.dataset.key) save(event.target);
    });
}

export function update() {
    $(".notice", root).hidden = !store.runtime.is_running;
}

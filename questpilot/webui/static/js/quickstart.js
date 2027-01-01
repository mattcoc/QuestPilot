import { post } from "./api.js";
import { t } from "./i18n.js";
import { dialog, esc } from "./ui.js";

const FIRST = [
    ["Open Brawl Stars and stay in the lobby. The game must be in English."],
    ["Check the emulator port, or choose your tablet or phone.", "settings/emulator", "Emulator"],
    ["Add at least one brawler to your list.", "brawlers", "Brawlers"],
    ["Choose Quests or Trophies and press Start.", "quests", "Dashboard"],
];
const PLACES = [
    ["quests", "Dashboard", "Start, pause and stop the bot. Choose Quests or Trophies and follow the quests, the Brawl Pass and the live game screen."],
    ["brawlers", "Brawlers", "Your list of brawlers and the goal of each: trophies, wins or wins in a row."],
    ["coach", "Coach", "Which brawlers to use more or less, and the small changes the bot is trying."],
    ["history", "History", "Every match, the trophy chart and the win rate of each brawler."],
    ["log", "Log", "What the bot is doing. Copy or save it when you ask for help."],
];
const SETTINGS = [
    ["play", "Play", "What the bot does in a match: quests, aiming, dodging and emotes."],
    ["schedule", "Schedule", "The hours of play and rest."],
    ["styles", "Play style", "How the bot moves and attacks. Choose one written for the brawlers and the mode you play."],
    ["emulator", "Emulator", "Port, tablet or phone, speed test and settings for this PC."],
    ["account", "Brawl Stars account", "Player tag and API key, to read your real trophies."],
    ["notify", "Notifications", "Telegram and Discord messages and remote commands."],
    ["interface", "Interface", "Language, style, theme, updates and how QuestPilot opens."],
    ["advanced", "Advanced", "Detection, movement and checks, copying settings from another folder, and resets."],
];

const link = (target, label) => `<a href="#${target}" data-close>${esc(t(label))}</a>`;
const place = ([target, label, text]) => `<li>${link(target, label)}<span>${esc(t(text))}</span></li>`;

export function openQuickStart({ markSeen = false } = {}) {
    const steps = FIRST.map(([text, target, label]) => `<li><span>${esc(t(text))}</span>${target ? link(target, label) : ""}</li>`).join("");
    const html = `<p class="lead">${esc(t("Where everything is, and what to do first. You can open this page again with the Quick start button."))}</p>
        <h3>${esc(t("First steps"))}</h3><ol class="guide-list steps">${steps}</ol>
        <h3>${esc(t("Where everything is"))}</h3><ul class="guide-list">${PLACES.map(place).join("")}</ul>
        <h3>${esc(t("In Settings"))}</h3><ul class="guide-list">${SETTINGS.map(([page, label, text]) => place([`settings/${page}`, label, text])).join("")}</ul>
        <p class="muted">${esc(t("On every page: what the bot is doing now, the optional Ko-fi link, the Discord server and, when a new version is out, a bar with What's new and Update."))}</p>
        <div class="actions"><button class="btn" data-close>${esc(t("Got it"))}</button></div>`;
    return new Promise((done) => {
        const box = dialog(t("Quick start"), html, (element) => element.classList.add("guide"));
        box.addEventListener("close", () => {
            if (markSeen) post("/api/quickstart/seen").catch(() => {});
            done();
        });
    });
}

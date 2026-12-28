import { get, post, put } from "./api.js";
import { t } from "./i18n.js";
import { $, attempt, dialog, esc, toast } from "./ui.js";

const LABELS = { cpu_or_gpu: "Run the vision on", used_threads: "Threads", wall_detection: "Look for walls every" };
const VALUES = { auto: "Automatic", cpu: "CPU", gpu: "GPU" };
const shown = ({ key }, value) => (key === "wall_detection" ? `${value} s` : t(VALUES[value] || String(value)));
const row = (label, value) => `<div class="result"><span>${t(label)}</span><span>${esc(value)}</span></div>`;

function report({ pc, result, changes }) {
    return `<div>${row("Processor", pc.cpu || t("not found"))}${row("Graphics card", pc.gpus.join(", ") || t("not found"))}${row("Memory", `${pc.ram_gb} GB`)}${row("Images the vision can read", t("about {n} per second", { n: result.fps }))}</div>
        ${result.slow ? `<p class="error">${t("This PC is slow for the bot: it will react late in matches.")}</p>` : ""}
        ${changes.length ? `<div><h3>${t("Changed")}</h3>${changes.map((change) => row(LABELS[change.key], `${shown(change, change.before)} → ${shown(change, change.after)}`)).join("")}</div>` : `<p>${t("The settings already suit this PC: nothing was changed.")}</p>`}`;
}

async function run(box, store, onChange) {
    const output = $("[data-report]", box), actions = $(".actions", box);
    const close = `<button class="btn" data-close>${t("Close")}</button>`;
    $("h2", box).textContent = t("Settings for this PC");
    actions.innerHTML = close;
    output.textContent = t("Testing this PC. It can take up to a minute.");
    try {
        let job = (await post("/api/pc-tuning", { agree: true })).tuning;
        while (job.running) {
            await new Promise((done) => setTimeout(done, 700));
            job = (await get("/api/pc-tuning")).tuning;
        }
        if (job.error) throw new Error(job.error);
        for (const section of ["general", "timers"]) store.settings[section] = await get(`/api/settings/${section}`);
        onChange?.();
        if (!box.open) return toast(job.changes.length ? "Settings adapted to this PC." : "The settings already suit this PC: nothing was changed.");
        output.innerHTML = report(job);
        if (!job.changes.length) return;
        actions.innerHTML = `<button class="btn" data-undo>${t("Undo")}</button>${close}`;
        $("[data-undo]", box).addEventListener("click", () => attempt(async () => {
            for (const { section, key, before } of job.changes) store.settings[section] = await put(`/api/settings/${section}`, { [key]: before });
            onChange?.();
            box.close();
            toast("The previous settings are back.");
        }));
    } catch (error) {
        output.innerHTML = `<p class="error">${esc(t(error.message))}</p>`;
    }
}

export function offerTuning(store, onChange) {
    dialog(t("Adapt QuestPilot to this PC?"), `<div class="stack" data-report role="status"><p class="lead">${t("QuestPilot reads the processor, graphics card and memory, tests them for a few seconds and changes its settings to suit them. Nothing leaves this computer.")}</p>
        <p>${t("If the game runs on this PC too, open it first: the test will be closer to a real match.")}</p></div>
        <div class="actions"><button class="btn" data-no data-close>${t("No thanks")}</button><button class="btn" data-yes>${t("Read and adapt")}</button></div>`,
    (box) => {
        $("[data-no]", box).addEventListener("click", () => attempt(() => post("/api/pc-tuning", { agree: false })));
        $("[data-yes]", box).addEventListener("click", () => run(box, store, onChange));
    });
}

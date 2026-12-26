import { t } from "./i18n.js";

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
export const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
export const signed = (value) => (value > 0 ? `+${value}` : String(value));
export const title = (name) => esc(String(name).replace(/(^|[\s-])\w/g, (c) => c.toUpperCase()));

export function setHTML(element, html) {
    if (element && element.lastHTML !== html) {
        element.lastHTML = html;
        element.innerHTML = html;
    }
}

export const portrait = (name, extra = "") =>
    `<img class="portrait ${extra}" src="/api/assets/brawlers/${encodeURIComponent(name)}" width="48" height="48" alt="${title(name)}" title="${title(name)}">`;

export function bar(current, goal, label) {
    const percent = goal ? Math.min(100, (current / goal) * 100) : 0;
    return `<div class="bar" role="progressbar" aria-label="${esc(label)}" aria-valuenow="${Math.round(percent)}" aria-valuemin="0" aria-valuemax="100"><span style="width:${percent}%"></span></div>`;
}

const ICONS = {
    up: "M12 19V5M6 11l6-6 6 6",
    down: "M12 5v14M6 13l6 6 6-6",
    edit: "M4 20h4L19 9l-4-4L4 16v4Z",
    remove: "M6 6l12 12M18 6 6 18",
};
export const iconButton = (icon, label, attributes = "") =>
    `<button class="icon-btn" type="button" aria-label="${esc(label)}" title="${esc(label)}" ${attributes}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${ICONS[icon]}"/></svg></button>`;

let toastTimer;
export function toast(message) {
    const element = $("#toast");
    element.textContent = t(message);
    element.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { element.hidden = true; }, 5000);
}

export async function attempt(action) {
    try {
        return await action();
    } catch (error) {
        toast(error.message);
        return undefined;
    }
}

export function dialog(heading, html, onReady) {
    const element = document.createElement("dialog");
    element.innerHTML = `<h2>${esc(heading)}</h2>${html}`;
    element.setAttribute("aria-label", heading);
    document.body.append(element);
    element.addEventListener("close", () => element.remove());
    element.addEventListener("click", (event) => {
        if (event.target.closest("[data-close]")) element.close();
    });
    onReady?.(element);
    element.showModal();
    return element;
}

export function confirmBox(heading, text, action) {
    return new Promise((resolve) => {
        let answer = false;
        const box = dialog(heading, `<p class="lead">${esc(text)}</p><div class="actions"><button class="btn" data-close>${t("Cancel")}</button><button class="btn" data-yes>${esc(action)}</button></div>`);
        $("[data-yes]", box).addEventListener("click", () => { answer = true; box.close(); });
        box.addEventListener("close", () => resolve(answer));
    });
}

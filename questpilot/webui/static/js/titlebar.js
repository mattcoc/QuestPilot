import { t } from "./i18n.js";

async function setup() {
    const control = window.pywebview?.api?.window_control;
    if (!control) return;
    const bar = document.getElementById("titlebar");
    const toggle = bar.querySelector('[data-window="toggle"]');
    function label(button, text) {
        button.title = t(text);
        button.setAttribute("aria-label", button.title);
    }
    function sync(maximized) {
        if (typeof maximized !== "boolean") return;
        bar.classList.toggle("maximized", maximized);
        label(toggle, maximized ? "Restore" : "Maximize");
    }
    label(bar.querySelector('[data-window="minimize"]'), "Minimize");
    label(bar.querySelector('[data-window="close"]'), "Close");
    let start;
    bar.addEventListener("mousedown", event => {
        start = event.button === 0 && !event.target.closest(".caption-buttons") ? event : null;
        if (start && event.clientY < 4 && !bar.classList.contains("maximized")) {
            start = null;
            control("resize-top");
        }
    });
    window.addEventListener("mouseup", () => { start = null; });
    window.addEventListener("blur", () => { start = null; });
    window.addEventListener("mousemove", event => {
        if (!start || !(event.buttons & 1)) return;
        if (Math.hypot(event.screenX - start.screenX, event.screenY - start.screenY) < 4) return;
        const grab = start.clientX / innerWidth;
        start = null;
        control("drag", grab);
    });
    bar.addEventListener("dblclick", event => {
        if (!event.target.closest(".caption-buttons")) toggle.click();
    });
    bar.addEventListener("click", async event => {
        const action = event.target.closest("button")?.dataset.window;
        if (action) sync(await control(action));
    });
    const maximized = await control("init");
    if (maximized == null) return;
    sync(maximized);
    bar.hidden = false;
    document.documentElement.classList.add("desktop");
    let timer;
    window.addEventListener("resize", () => {
        clearTimeout(timer);
        timer = setTimeout(async () => sync(await control("state")), 100);
    });
}

if (window.pywebview?.api?.window_control) setup();
else window.addEventListener("pywebviewready", setup, { once: true });

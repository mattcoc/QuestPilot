import { IT, IT_PATTERNS } from "./it.js";

const KEY = "questpilotLanguage";

function stored() {
    try {
        return localStorage.getItem(KEY) || localStorage.getItem("pylaLanguage") || navigator.language.slice(0, 2);
    } catch (_) {
        return "en";
    }
}

export const language = stored() === "it" ? "it" : "en";
document.documentElement.lang = language;

export function setLanguage(value) {
    localStorage.setItem(KEY, value);
    location.reload();
}

export function t(text, values = {}) {
    let result = text;
    if (language === "it") {
        result = IT[text];
        for (const [pattern, replace] of result === undefined ? IT_PATTERNS : []) {
            if (pattern.test(text)) result = text.replace(pattern, replace);
        }
        result ??= text;
    }
    return result.replace(/\{(\w+)\}/g, (all, name) => values[name] ?? all);
}

export const plural = (n, one, many, values = {}) => t(n === 1 ? one : many, { n, ...values });
export const number = (value) => Number(value).toLocaleString(language);
export const list = (items) => new Intl.ListFormat(language, { type: "disjunction" }).format(items);

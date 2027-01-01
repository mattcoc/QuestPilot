import { IT, IT_PATTERNS } from "./it.js";
import { DE } from "./de.js";
import { ES } from "./es.js";
import { PL } from "./pl.js";
import { RU } from "./ru.js";

const KEY = "questpilotLanguage";
const catalogs = { en: {}, it: IT, de: DE, es: ES, pl: PL, ru: RU };
export const languages = [
    ["en", "English"], ["it", "Italiano"], ["ru", "Русский"],
    ["pl", "Polski"], ["de", "Deutsch"], ["es", "Español"],
];
const errorPatterns = [
    [/^This play style can't run: (.*)$/s, "This play style can't run: {reason}", "reason"],
    [/^Imported (\d+) settings\.$/, "Imported {n} settings.", "n"],
    [/^Queue file is not valid JSON.*$/, "Queue file is not valid JSON."],
    [/^QuestPilot cannot (start|pause) while state is .*$/, "QuestPilot is changing state. Try again shortly."],
    [/^QuestPilot exited with code (.*)\.$/, "QuestPilot exited with code {code}.", "code"],
];

function stored() {
    try {
        return localStorage.getItem(KEY) || localStorage.getItem("pylaLanguage") || navigator.language.slice(0, 2);
    } catch (_) {
        return "en";
    }
}

const preferred = stored().toLowerCase().split(/[-_]/)[0];
export let language = Object.hasOwn(catalogs, preferred) ? preferred : "en";
document.documentElement.lang = language;

export function useLanguage(value) {
    if (!Object.hasOwn(catalogs, value)) return;
    language = value;
    document.documentElement.lang = value;
}

export function setLanguage(value) {
    localStorage.setItem(KEY, value);
    location.reload();
}

export function t(text, values = {}) {
    const catalog = catalogs[language];
    let result = Object.hasOwn(catalog, text) ? catalog[text] : undefined;
    if (result === undefined && language === "it") {
        const pattern = IT_PATTERNS.find(([regex]) => regex.test(text));
        if (pattern) result = text.replace(...pattern);
    } else if (result === undefined && language !== "en") {
        for (const [pattern, key, variable] of errorPatterns) {
            const match = pattern.exec(text);
            if (match) return t(key, variable ? { ...values, [variable]: match[1] } : values);
        }
    }
    return (result ?? text).replace(/\{(\w+)\}/g, (all, name) => values[name] ?? all);
}

export function plural(n, one, many, values = {}) {
    const category = new Intl.PluralRules(language).select(n);
    const form = category === "one" ? one : many;
    const localizedForm = `${many} | ${category}`;
    return t(Object.hasOwn(catalogs[language], localizedForm) ? localizedForm : form, { n, ...values });
}
export const number = (value) => Number(value).toLocaleString(language);
export const list = (items) => new Intl.ListFormat(language, { type: "disjunction" }).format(items);

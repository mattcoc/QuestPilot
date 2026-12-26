const TOKEN = document.querySelector('meta[name="ui-token"]').content;

async function request(url, options = {}) {
    const headers = new Headers(options.headers || {});
    headers.set("X-Pyla-UI-Token", TOKEN);
    if (options.json !== undefined) {
        headers.set("Content-Type", "application/json");
        options.body = JSON.stringify(options.json);
    }
    const response = await fetch(url, { ...options, headers, cache: "no-store" });
    if (response.status === 403 && performance.now() > 5000) location.reload();
    if (response.status === 204) return null;
    if (response.headers.get("Content-Type")?.startsWith("image/")) return response.blob();
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.ok === false) throw new Error(data.message || `${response.status} ${url}`);
    return data;
}

export const get = (url) => request(url);
export const post = (url, json) => request(url, { method: "POST", json });
export const put = (url, json) => request(url, { method: "PUT", json });
export const del = (url) => request(url, { method: "DELETE" });
export function upload(url, file) {
    const body = new FormData();
    body.append("file", file);
    return request(url, { method: "POST", body });
}

"use strict";
const byId = id => document.getElementById(id);
const maxFile = 10 * 1024 * 1024;
const maxReport = 16 * 1024 * 1024;
const downloadName = "document-audit.json";
let reportText = null;
let active = false;
function element(tag, text, cls) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
}
function status(text, error = false) {
    byId("status").textContent = text;
    byId("status").classList.toggle("error", error);
}
function clearReport() {
    reportText = null;
    byId("results").hidden = true;
    for (const id of ["summary", "notes", "findings"]) byId(id).replaceChildren();
    byId("verdict").textContent = "";
}
function busy(value) {
    active = value;
    for (const id of ["reference", "candidate", "compare", "clear"]) byId(id).disabled = value;
}
function side(role, data) {
    const div = element("div", undefined, "side");
    div.append(element("h4", role + " · " + data.state));
    div.append(element("p", data.normalized === null ? "No valid normalized value" : String(data.normalized)));
    const details = element("details");
    details.append(element("summary", "Raw evidence (" + data.occurrences.length + ")"));
    const list = element("ul");
    for (const entry of data.occurrences.slice(0, 20)) {
        list.append(element("li", "Page " + entry.page + ": " + entry.raw +
            (entry.truncated ? " [truncated; " + entry.raw_length + " characters]" : "")));
    }
    if (data.occurrences.length > 20) list.append(element("li", "First 20 shown. All bounded evidence is in the JSON report."));
    details.append(list);
    div.append(details);
    return div;
}
function render(data) {
    const verdict = !data.definitive_result ? "Incomplete or incompatible comparison — manual review required"
        : data.review_required ? "Review required — differences found"
        : "No review-required differences in supported fields";
    byId("verdict").textContent = verdict;
    for (const [label, key] of [["Equal", "equal"], ["Changed", "changed"], ["Ambiguous", "ambiguous"],
        ["Invalid", "invalid"], ["Missing", null], ["Fields compared", null]]) {
        let count = key ? data.counts[key] : label === "Missing"
            ? data.counts.missing_reference + data.counts.missing_candidate + data.counts.missing_both
            : data.findings.length;
        const box = element("div", undefined, "metric");
        box.append(element("span", label), element("strong", String(count)));
        byId("summary").append(box);
    }
    const notes = byId("notes");
    notes.append(element("h2", "Review notes"));
    notes.append(element("p", "Document identity: " + (data.compatible === true ? "compatible" : data.compatible === false ? "incompatible" : "unknown")));
    if (data.unchanged_revision_changed_content) notes.append(element("p", "Content changed without a revision change."));
    for (const role of ["reference", "candidate"]) {
        const doc = data[role];
        if (doc.error) notes.append(element("p", role + " extraction failed: " + doc.error));
        if (doc.unreadable_pages.length) notes.append(element("p", role + " unreadable pages: " + doc.unreadable_pages.join(", ")));
    }
    for (const field of data.findings) {
        const article = element("article");
        const heading = element("div", undefined, "finding-head");
        heading.append(element("h3", field.field), element("span", field.status + (field.severity === "informational" ? " · informational" : ""),
            "tag " + (field.severity === "review" ? "review" : field.severity === "none" ? "none" : "info")));
        const sides = element("div", undefined, "sides");
        sides.append(side("Reference", field.reference), side("Candidate", field.candidate));
        article.append(heading, sides);
        byId("findings").append(article);
    }
    byId("results").hidden = false;
}
byId("audit").addEventListener("submit", async event => {
    event.preventDefault();
    if (active) return;
    clearReport();
    const reference = byId("reference").files[0], candidate = byId("candidate").files[0];
    if (!reference || !candidate) { status("Select exactly two PDFs.", true); return; }
    if ([reference, candidate].some(file => file.size < 5 || file.size > maxFile)) {
        status("Each PDF must be between 5 bytes and 10 MiB.", true); return;
    }
    busy(true);
    status("Comparing documents…");
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 50000);
    try {
        const prefix = new Uint8Array(4);
        new DataView(prefix.buffer).setUint32(0, reference.size);
        const response = await fetch("/api/compare", {method:"POST", headers:{"Content-Type":"application/octet-stream"},
            body:new Blob([prefix, reference, candidate]), cache:"no-store", credentials:"same-origin", signal:controller.signal});
        const length = Number(response.headers.get("Content-Length"));
        if (!Number.isSafeInteger(length) || length < 1 || length > maxReport) throw new Error("report size");
        const text = await response.text();
        const data = JSON.parse(text);
        if (!response.ok) { status("Comparison rejected: " + data.error, true); return; }
        if (data.schema_version !== 1 || !Array.isArray(data.findings)) throw new Error("report schema");
        render(data);
        reportText = text;
        status("Comparison finished. Review the report below.");
    } catch (_) {
        clearReport();
        status("Comparison unavailable. No result retained; select the PDFs and try again.", true);
    } finally {
        clearTimeout(timer);
        byId("audit").reset();
        busy(false);
    }
});
byId("clear").addEventListener("click", () => {
    byId("audit").reset();
    clearReport();
    status("Select two PDFs to start.");
});
byId("download").addEventListener("click", () => {
    if (reportText === null) return;
    const url = URL.createObjectURL(new Blob([reportText], {type:"application/json"}));
    const a = element("a");
    a.href = url;
    a.download = downloadName;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
});
window.addEventListener("pagehide", () => { clearReport(); byId("audit").reset(); });

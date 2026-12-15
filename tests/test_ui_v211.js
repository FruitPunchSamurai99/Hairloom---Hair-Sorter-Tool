// DOM smoke test: loads the real index.html + app.js in jsdom,
// then verifies the v2.1.1 fixes end-to-end.
// Run: node tests/test_ui_v211.js   (from the project root)

const fs = require("fs");
const path = require("path");
const { JSDOM } = require("jsdom");

const ROOT = path.resolve(__dirname, "..");
const html = fs.readFileSync(path.join(ROOT, "index.html"), "utf8");
const js = fs.readFileSync(path.join(ROOT, "app.js"), "utf8");

let failures = 0;
function check(name, cond) {
    console.log((cond ? "PASS" : "FAIL") + ": " + name);
    if (!cond) failures++;
}

const dom = new JSDOM(html, {
    url: "http://localhost/",
    runScripts: "outside-only",
    pretendToBeVisual: true,
});
const { window } = dom;
window.HTMLElement.prototype.scrollIntoView = () => {};
window.HTMLElement.prototype.showModal = () => {};
window.HTMLElement.prototype.close = function () { this.open = false; };
window.confirm = () => true;
window.alert = () => {};

// hairs.js stub: 5 demo hairs, thumbnails + back thumbnails like real data
const hairs = [
    { key: "a|1", display_name: "Hair A", mod: "ModA", sex: "F", gender: "Female", color: "#888", thumbnail: "t/a.png", thumbnail_back: "t/a_b.png" },
    { key: "a|2", display_name: "Hair B", mod: "ModA", sex: "F", gender: "Female", color: "#888", thumbnail: "t/b.png", thumbnail_back: "t/b_b.png" },
    { key: "b|1", display_name: "Hair C", mod: "ModB", sex: "M", gender: "Male", color: "#888", thumbnail: "t/c.png", thumbnail_back: "t/c_b.png" },
    { key: "b|2", display_name: "Hair D", mod: "ModB", sex: "M", gender: "Male", color: "#888", thumbnail: "t/d.png", thumbnail_back: "t/d_b.png" },
    { key: "c|1", display_name: "Hair E", mod: "ModC", sex: "F", gender: "Female", color: "#888", thumbnail: "t/e.png", thumbnail_back: "t/e_b.png" },
];
window.HAIRS = hairs;

// jsdom lacks QWebChannel; app.js handles its absence (browser fallback path).
// app.js bootstraps on DOMContentLoaded, which does not fire in outside-only
// scripts mode — so init() is invoked explicitly after eval.
//
// NOTE: app.js declares state & co. with top-level const/let, so they are not
// reachable as window properties from outside eval. The test drives the app
// purely through real DOM events (clicks/keys) — exactly what a user does.
window.eval(js);
window.eval("init();");

const doc = window.document;
const $markedCount = () => doc.getElementById("marked-count").textContent;
const markedCount = () => parseInt($markedCount().replace(/[()]/g, ""), 10) || 0;

// --- render happened, cards have stacked front/back images -----------------
const cards = doc.querySelectorAll(".hair-card");
check("5 cards rendered", cards.length === 5);
const withBack = [...cards].filter(c => c.querySelector("img.back-img"));
check("cards carry back-img overlays (precondition)", withBack.length === 5);

// --- v2.1.1 FIX 1: marked card pins the back overlay off ------------------
// Enter Quick Mark mode via the real sidebar toggle, then click the card.
const quickMarkBtn = doc.querySelector('.mode-toggle button[data-mode="select"]');
quickMarkBtn.click();
const cardA = doc.querySelector('.hair-card[data-key="a|1"]');
cardA.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));

const markedCard = doc.querySelector('.hair-card[data-key="a|1"]');
check("card is marked after quick-mark click", markedCard.classList.contains("marked-for-deletion"));
check("card checkbox shows tick", markedCard.querySelector(".card-checkbox").textContent === "✓");

// CSS fix present and specific enough (marked cards override hover + show-all-back)
const css = fs.readFileSync(path.join(ROOT, "styles.css"), "utf8");
check("CSS fix rule present (marked .back-img opacity 0, transition none)",
    /\.hair-card\.marked-for-deletion \.card-preview img\.back-img\s*\{\s*opacity:\s*0;\s*transition:\s*none;/.test(css));
check("CSS fix overrides the show-all-back selector (comes after it)",
    css.indexOf(".hair-card.marked-for-deletion .card-preview img.back-img") >
    css.indexOf("body.show-all-back .card-preview img.back-img"));

// marked card in the DOM still has the back img in markup (cheap hover flip
// preserved for unmarked), but the stylesheet now keeps it hidden when marked.
check("back img still in DOM for future unmark", !!markedCard.querySelector("img.back-img"));

// unmark restores hoverable state (second click toggles off)
cardA.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
check("card unmarked on second click", !doc.querySelector('.hair-card[data-key="a|1"]').classList.contains("marked-for-deletion"));

// --- v2.1.1 FIX 2: persistent batch buttons in the action bar -------------
const markAll = doc.getElementById("mark-all-btn");
const unmarkAll = doc.getElementById("unmark-all-btn");
check("action bar has Hide All Visible button", !!markAll && /Hide All Visible/.test(markAll.textContent));
check("action bar has Restore All Visible button", !!unmarkAll && /Restore All Visible/.test(unmarkAll.textContent));
check("banner still has its own buttons (Quick Mark mode intact)", !!doc.getElementById("select-all-btn"));

// click Hide All Visible -> every hair in view is marked
doc.querySelector('.mode-toggle button[data-mode="browse"]').click();
markAll.click();
check("Hide All Visible marks all 5", markedCount() === 5);
check("summary updated to 5", /5 hairs marked to hide/.test(doc.getElementById("selection-summary").textContent));
check("Apply ESP enabled with marks", doc.getElementById("apply-esp-btn").disabled === false);

// undo integration: Ctrl+Z semantics via the undo stack
doc.getElementById("undo-btn").click();
check("undo reverts Hide All Visible", markedCount() === 0);

// Restore All Visible: mark 3, then restore -> 0 marked, undo-able
quickMarkBtn.click();
doc.querySelector('.hair-card[data-key="a|1"]').dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
doc.querySelector('.hair-card[data-key="a|2"]').dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
doc.querySelector('.hair-card[data-key="b|1"]').dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
doc.querySelector('.mode-toggle button[data-mode="browse"]').click();
unmarkAll.click();
check("Restore All Visible clears marks", markedCount() === 0);
doc.getElementById("undo-btn").click();
check("undo reverts Restore All Visible (3 back)", markedCount() === 3);

// scope: batch buttons respect the current filter (view = Hidden)
doc.querySelector('.view-toggle button[data-view="marked"]').click();
check("view=Hidden shows the 3 marked hairs", doc.querySelectorAll(".hair-card").length === 3);
doc.querySelector('.view-toggle button[data-view="all"]').click();

// quick-mark banner buttons still work (no regression)
quickMarkBtn.click();
doc.getElementById("select-all-btn").click();
check("banner Hide All Visible still works", markedCount() === 5);
doc.getElementById("deselect-all-btn").click();
check("banner Restore All Visible still works", markedCount() === 0);
doc.querySelector('.mode-toggle button[data-mode="browse"]').click();

// keyboard mode toggle unchanged
check("mode toggle back to browse works", !doc.body.classList.contains("mode-select"));

// localStorage persistence keeps new marks (profiles intact)
doc.querySelector('.mode-toggle button[data-mode="select"]').click();
doc.querySelector('.hair-card[data-key="a|1"]').dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
const saved = JSON.parse(window.localStorage.getItem("hairloomState_v2") || "{}");
check("state persisted with marked set", saved && saved.profiles && Array.isArray(saved.profiles[saved.activeProfile]?.marked));

// =====================================================================
// v2.1.2: hairs hidden by an enabled Hairloom Override ESP must come back
// marked in the gallery, so upgrading the tool never restarts curation.
// =====================================================================
const dom2 = new JSDOM(html, {
    url: "http://localhost/",
    runScripts: "outside-only",
    pretendToBeVisual: true,
});
const w2 = dom2.window;
w2.HTMLElement.prototype.scrollIntoView = () => {};
w2.HTMLElement.prototype.showModal = () => {};
w2.HTMLElement.prototype.close = function () { this.open = false; };
w2.confirm = () => true;
w2.alert = () => {};
const hidden = [
    { key: "z|1", display_name: "Hair Z", mod: "ModZ", sex: "F", gender: "Female", color: "#888", thumbnail: "t/z.png", thumbnail_back: "t/z_b.png", esp_hidden: true },
    { key: "z|2", display_name: "Hair W", mod: "ModZ", sex: "F", gender: "Female", color: "#888", thumbnail: "t/w.png", thumbnail_back: "t/w_b.png", esp_hidden: true },
];
w2.HAIRS = hairs.concat(hidden);
w2.eval(js);
w2.eval("init();");
const doc2 = w2.document;
const count2 = () => parseInt(doc2.getElementById("marked-count").textContent.replace(/[()]/g, ""), 10) || 0;
check("esp_hidden hairs render in gallery (7 cards)", doc2.querySelectorAll(".hair-card").length === 7);
check("esp_hidden hairs imported as marked (2)", count2() === 2);
const zCard = doc2.querySelector('.hair-card[data-key="z|1"]');
check("imported card shows marked style", !!zCard && zCard.classList.contains("marked-for-deletion"));
check("imported card shows cut badge", !!zCard && /✂/.test(zCard.textContent));
check("summary reflects imported hides", /2 hairs marked to hide/.test(doc2.getElementById("selection-summary").textContent));
w2.eval("loadLocalState();");
check("re-import is idempotent (still 2)", count2() === 2);
const saved2 = JSON.parse(w2.localStorage.getItem("hairloomState_v2") || "{}");
check("imported hides persisted to profile", saved2.profiles?.[saved2.activeProfile]?.marked?.length === 2);

console.log(failures === 0
    ? "\nALL v2.1.1 UI VERIFICATION TESTS PASSED!"
    : `\n${failures} FAILURE(S)!`);
process.exit(failures === 0 ? 0 : 1);

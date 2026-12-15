// =====================================================================
// Hairloom 2.0 — Gallery, Keyboard Triage, Profiles & WebGL 3D Viewer
// =====================================================================

const SAMPLE_HAIRS = [
    { id: 1, key: "bdor.esp::000801", name: "BDOR_Ellamedii", display_name: "Ellamedii", mod: "BDOR Hairstyles", gender: "Female", vert_count: 24800, color: "#a78bfa", esps: ["BDOR_Hairstyles.esp"], formid: "05000801" },
    { id: 2, key: "bdor.esp::000802", name: "BDOR_Saurva", display_name: "Saurva", mod: "BDOR Hairstyles", gender: "Female", vert_count: 19200, color: "#f472b6", esps: ["BDOR_Hairstyles.esp"], formid: "05000802" },
    { id: 3, key: "bdor.esp::000803", name: "BDOR_Nahida", display_name: "Nahida", mod: "BDOR Hairstyles", gender: "Female", vert_count: 35400, color: "#34d399", esps: ["BDOR_Hairstyles.esp"], formid: "05000803" },
    { id: 4, key: "ks.esp::000901", name: "KS_Sakura", display_name: "Sakura", mod: "KS Hairdos", gender: "Female", vert_count: 14200, color: "#fbcfe8", esps: ["KS Hairdo's.esp"], formid: "06000901", dup_group: "mesh-1" },
    { id: 5, key: "ks_smp.esp::000901", name: "KS_Sakura_Alt", display_name: "Sakura Alt", mod: "KS Hairdos", gender: "Female", vert_count: 38100, color: "#fbcfe8", esps: ["KS Hairdo's.esp"], formid: "06000905", dup_group: "mesh-1" },
    { id: 6, key: "ks.esp::000902", name: "KS_Torrent", display_name: "Torrent", mod: "KS Hairdos", gender: "Male", vert_count: 8900, color: "#94a3b8", esps: ["KS Hairdo's.esp"], formid: "06000902" },
    { id: 7, key: "ks.esp::000903", name: "KS_Valkyrie", display_name: "Valkyrie", mod: "KS Hairdos", gender: "Female", vert_count: 16400, color: "#ddd6fe", esps: ["KS Hairdo's.esp"], formid: "06000903" },
    { id: 8, key: "apachii.esm::000401", name: "Apachii_Storm", display_name: "Storm", mod: "Apachii Sky Hair", gender: "Male", vert_count: 11200, color: "#64748b", esps: ["ApachiiHair.esm"], formid: "04000401" },
];

const USING_REAL_DATA = (typeof HAIRS !== "undefined" && Array.isArray(HAIRS) && HAIRS.length > 0);
const RAW_HAIRS = USING_REAL_DATA ? HAIRS : SAMPLE_HAIRS;

function colorFromName(name) {
    const palette = [
        "#a78bfa", "#f472b6", "#34d399", "#fbbf24", "#fb7185",
        "#22d3ee", "#a3e635", "#60a5fa", "#c084fc", "#818cf8"
    ];
    let hash = 0;
    for (let i = 0; i < name.length; i++) {
        hash = ((hash << 5) - hash + name.charCodeAt(i)) | 0;
    }
    return palette[Math.abs(hash) % palette.length];
}

function escapeHtml(str) {
    return String(str ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

function normalizeHair(h) {
    const plugin = (h.esps && h.esps[0]) || h.origin_plugin || "";
    const key = h.key || (
        plugin && h.formid
            ? `${plugin.toLowerCase()}::${String(h.formid).toLowerCase()}`
            : `id::${h.id}`
    );
    return {
        id: h.id,
        key,
        name: h.name || `Hair_${h.id}`,
        display_name: h.display_name || h.name || `Hair_${h.id}`,
        mod: h.mod || "Unknown Mod",
        gender: h.gender || null,
        vert_count: h.vert_count || null,
        dup_group: h.dup_group || null,
        diffuse_override: h.diffuse_override || null,
        color: h.color || colorFromName(h.name || ""),
        mesh_path: h.mesh_path || null,
        full_path: h.full_path || null,
        full_paths: h.full_paths || [],
        esps: h.esps || [],
        origin_plugin: h.origin_plugin || plugin,
        origin_local_id: h.origin_local_id || null,
        formid: h.formid || null,
        thumbnail: h.thumbnail || null,
        thumbnail_back: h.thumbnail_back || null,
        esp_hidden: h.esp_hidden === true,
    };
}

const NORMALIZED_HAIRS = RAW_HAIRS.map(normalizeHair);
const HAIR_BY_KEY = new Map(NORMALIZED_HAIRS.map(h => [h.key, h]));
const HAIR_BY_ID = new Map(NORMALIZED_HAIRS.map(h => [h.id, h]));

// =====================================================================
// Persistent State (Profiles + Stable Keys + Undo/Redo)
// =====================================================================

const STORAGE_KEY_V2 = "hairloomState_v2";
const STORAGE_KEY_LEGACY = "hairBrowserState_v01";

let qtBridge = null;
let lastOutputPath = "";

const state = {
    activeProfile: "Default",
    profiles: {
        Default: { marked: [], favorites: [] }
    },
    marked: new Set(),
    favorites: new Set(),
    filters: {
        search: "",
        modSearch: "",
        mods: new Set(),
        sex: "all",
        dupsOnly: false,
        heavyOnly: false,
    },
    sort: "default",
    view: "all",
    mode: "browse",
    cardSize: 180,
    lastClickedKey: null,
    activeKey: null,       // keyboard triage cursor
    filteredList: [],
    undoStack: [],
    redoStack: [],
};

function snapshotMarks() {
    return {
        marked: Array.from(state.marked),
        favorites: Array.from(state.favorites),
    };
}

function pushUndo() {
    state.undoStack.push(snapshotMarks());
    if (state.undoStack.length > 60) state.undoStack.shift();
    state.redoStack.length = 0;
    updateUndoButtons();
}

function undo() {
    if (state.undoStack.length === 0) return;
    state.redoStack.push(snapshotMarks());
    const prev = state.undoStack.pop();
    state.marked = new Set(prev.marked);
    state.favorites = new Set(prev.favorites);
    persistState();
    renderGrid();
    updateUndoButtons();
}

function redo() {
    if (state.redoStack.length === 0) return;
    state.undoStack.push(snapshotMarks());
    const next = state.redoStack.pop();
    state.marked = new Set(next.marked);
    state.favorites = new Set(next.favorites);
    persistState();
    renderGrid();
    updateUndoButtons();
}

function updateUndoButtons() {
    document.getElementById("undo-btn").disabled = state.undoStack.length === 0;
    document.getElementById("redo-btn").disabled = state.redoStack.length === 0;
}

function serializeState() {
    state.profiles[state.activeProfile] = {
        marked: Array.from(state.marked),
        favorites: Array.from(state.favorites),
    };
    return JSON.stringify({
        version: 2,
        activeProfile: state.activeProfile,
        profiles: state.profiles,
        filters: {
            search: state.filters.search,
            mods: Array.from(state.filters.mods),
            sex: state.filters.sex,
            dupsOnly: state.filters.dupsOnly,
            heavyOnly: state.filters.heavyOnly,
        },
        sort: state.sort,
        view: state.view,
        mode: state.mode,
        cardSize: state.cardSize,
    });
}

function applyParsedState(parsed) {
    if (!parsed || typeof parsed !== "object") return;
    if (parsed.profiles && typeof parsed.profiles === "object") {
        state.profiles = parsed.profiles;
        if (!Object.keys(state.profiles).length) {
            state.profiles = { Default: { marked: [], favorites: [] } };
        }
        state.activeProfile = state.profiles[parsed.activeProfile]
            ? parsed.activeProfile
            : Object.keys(state.profiles)[0];
        const prof = state.profiles[state.activeProfile] || { marked: [], favorites: [] };
        state.marked = new Set(prof.marked || []);
        state.favorites = new Set(prof.favorites || []);
    }
    if (parsed.filters) {
        state.filters.search = parsed.filters.search || "";
        state.filters.mods = new Set(parsed.filters.mods || []);
        state.filters.sex = parsed.filters.sex || "all";
        state.filters.dupsOnly = Boolean(parsed.filters.dupsOnly);
        state.filters.heavyOnly = Boolean(parsed.filters.heavyOnly);
    }
    state.sort = parsed.sort || "default";
    state.view = parsed.view || "all";
    state.mode = parsed.mode || "browse";
    if (parsed.cardSize) state.cardSize = parsed.cardSize;
}

function migrateLegacyStateIfNeeded() {
    if (localStorage.getItem(STORAGE_KEY_V2)) return;
    const legacy = localStorage.getItem(STORAGE_KEY_LEGACY);
    if (!legacy) return;
    try {
        const p = JSON.parse(legacy);
        const mappedMarked = (p.markedForDeletion || [])
            .map(id => HAIR_BY_ID.get(id)?.key)
            .filter(Boolean);
        const mappedFavs = (p.favorites || [])
            .map(id => HAIR_BY_ID.get(id)?.key)
            .filter(Boolean);
        state.profiles.Default = { marked: mappedMarked, favorites: mappedFavs };
        state.marked = new Set(mappedMarked);
        state.favorites = new Set(mappedFavs);
        persistState();
    } catch (_) {}
}

function loadLocalState() {
    migrateLegacyStateIfNeeded();
    try {
        const raw = localStorage.getItem(STORAGE_KEY_V2);
        if (raw) applyParsedState(JSON.parse(raw));
    } catch (e) {
        console.warn("Could not load local state:", e);
    }
    importEspHiddenMarks();
}

// Remember hides from an enabled Hairloom Override ESP: hairs whose HDPT
// records the scanner found with the Playable flag already cleared by one of
// our own override plugins come back marked, so upgrading the tool (or moving
// to a new PC) never restarts curation from scratch. One-way import: the
// ESP-hidden keys are added to the active profile's marks; unmarking in the
// gallery does NOT disable the ESP — regenerate the ESP to change it.
function importEspHiddenMarks() {
    let imported = 0;
    for (const h of NORMALIZED_HAIRS) {
        if (h.esp_hidden && !state.marked.has(h.key)) {
            state.marked.add(h.key);
            imported++;
        }
    }
    if (imported) {
        const prof = state.profiles[state.activeProfile];
        if (prof) prof.marked = Array.from(state.marked);
        persistState();
        console.info(`Hairloom: imported ${imported} hair(s) already hidden by your Override ESP.`);
    }
}

function persistState() {
    const json = serializeState();
    try {
        localStorage.setItem(STORAGE_KEY_V2, json);
    } catch (_) {}
    if (qtBridge && qtBridge.saveUserState) {
        try { qtBridge.saveUserState(json); } catch (_) {}
    }
}

// =====================================================================
// Profiles UI
// =====================================================================

function renderProfileSelect() {
    const sel = document.getElementById("profile-select");
    const names = Object.keys(state.profiles);
    sel.innerHTML = names.map(n =>
        `<option value="${escapeHtml(n)}" ${n === state.activeProfile ? "selected" : ""}>${escapeHtml(n)}</option>`
    ).join("");
    document.getElementById("profile-del-btn").disabled = names.length <= 1;
}

function switchProfile(name) {
    if (!state.profiles[name]) return;
    state.profiles[state.activeProfile] = snapshotMarks();
    state.activeProfile = name;
    const next = state.profiles[name];
    state.marked = new Set(next.marked || []);
    state.favorites = new Set(next.favorites || []);
    state.undoStack.length = 0;
    state.redoStack.length = 0;
    updateUndoButtons();
    persistState();
    renderProfileSelect();
    renderGrid();
}

// =====================================================================
// Filtering & Sorting
// =====================================================================

function getFilteredHairs() {
    const q = state.filters.search.trim().toLowerCase();
    const list = NORMALIZED_HAIRS.filter(h => {
        if (q) {
            const hay = `${h.display_name} ${h.name} ${h.mod} ${h.origin_plugin || ""}`.toLowerCase();
            if (!hay.includes(q)) return false;
        }
        if (state.filters.mods.size > 0 && !state.filters.mods.has(h.mod)) return false;
        if (state.filters.sex !== "all" && h.gender !== state.filters.sex && h.gender !== "Unisex") {
            return false;
        }
        if (state.filters.dupsOnly && !h.dup_group) return false;
        if (state.filters.heavyOnly && (!h.vert_count || h.vert_count < 30000)) return false;
        if (state.view === "marked" && !state.marked.has(h.key)) return false;
        if (state.view === "favorites" && !state.favorites.has(h.key)) return false;
        return true;
    });

    if (state.sort === "name") {
        list.sort((a, b) => a.display_name.localeCompare(b.display_name));
    } else if (state.sort === "verts_desc") {
        list.sort((a, b) => (b.vert_count || 0) - (a.vert_count || 0));
    } else if (state.sort === "dups") {
        list.sort((a, b) => {
            const da = a.dup_group || "zzz";
            const db = b.dup_group || "zzz";
            return da.localeCompare(db) || a.display_name.localeCompare(b.display_name);
        });
    }
    return list;
}

// =====================================================================
// Card & Grid Rendering (Event Delegation + In-Place Patching + content-visibility)
// =====================================================================

function makeSvgPlaceholder(hair) {
    const c = hair.color;
    return `
    <svg viewBox="0 0 200 200" xmlns="http://www.w3.org/2000/svg" style="width:100%;height:100%;display:block">
        <rect width="200" height="200" fill="#1b1d24"/>
        <path d="M 60 76 Q 100 36 140 76 L 146 132 Q 146 168 100 172 Q 54 168 54 132 Z"
              fill="${c}" fill-opacity="0.22" stroke="${c}" stroke-width="1.5"/>
        <ellipse cx="100" cy="112" rx="22" ry="28" fill="#2b2f3a"/>
        <text x="100" y="190" text-anchor="middle" font-family="Segoe UI, sans-serif" font-size="10.5" fill="#7c8294">
            not rendered yet
        </text>
    </svg>`;
}

function cardMediaHtml(h) {
    if (h.thumbnail) {
        const back = h.thumbnail_back
            ? `<img src="${escapeHtml(h.thumbnail_back)}" alt="" class="back-img" loading="lazy" decoding="async">`
            : "";
        return `<img src="${escapeHtml(h.thumbnail)}" alt="${escapeHtml(h.display_name)}" loading="lazy" decoding="async">${back}`;
    }
    return makeSvgPlaceholder(h);
}

function cardTagsHtml(h) {
    const tags = [];
    if (h.dup_group) tags.push('<span class="micro-tag dup">DUP</span>');
    return tags.join("");
}

function cardBadgesHtml(isMarked, isFav) {
    return `${isFav ? '<div class="card-badge fav" title="Favorite">★</div>' : ""}${isMarked ? '<div class="card-badge delete" title="Cut / Hidden">✂</div>' : ""}`;
}

function renderGrid() {
    const grid = document.getElementById("hair-grid");
    const empty = document.getElementById("empty-state");
    const filtered = getFilteredHairs();
    state.filteredList = filtered;

    document.body.classList.toggle("mode-select", state.mode === "select");
    document.documentElement.style.setProperty("--card-min", `${state.cardSize}px`);

    if (filtered.length === 0) {
        grid.innerHTML = "";
        empty.hidden = false;
    } else {
        empty.hidden = true;
        // Skip content-visibility:auto on the first 24 above-the-fold cards
        grid.innerHTML = filtered.map((h, idx) => {
            const isMarked = state.marked.has(h.key);
            const isFav = state.favorites.has(h.key);
            const cls = ["hair-card"];
            if (idx >= 24) cls.push("deferred");
            if (isMarked) cls.push("marked-for-deletion");
            if (isFav) cls.push("favorite");
            if (state.activeKey === h.key) cls.push("kb-active");
            if (state.mode === "select" && state.lastClickedKey === h.key) cls.push("range-start");

            return `
            <div class="${cls.join(" ")}" data-key="${escapeHtml(h.key)}">
                <div class="card-preview">
                    <div class="card-checkbox">${isMarked ? "✓" : ""}</div>
                    <div class="card-badge-row">${cardBadgesHtml(isMarked, isFav)}</div>
                    ${cardMediaHtml(h)}
                    <div class="card-tags-overlay">${cardTagsHtml(h)}</div>
                </div>
                <div class="card-info">
                    <div class="card-name" title="${escapeHtml(h.display_name)}">${escapeHtml(h.display_name)}</div>
                    <div class="card-mod" title="${escapeHtml(h.mod)}">${escapeHtml(h.mod)}</div>
                </div>
            </div>`;
        }).join("");
    }

    updateSummaryCounts();
}

function patchCardInPlace(key) {
    // If current view is "marked" or "favorites", membership changes require re-filter
    if (state.view !== "all") {
        renderGrid();
        return;
    }
    const card = document.querySelector(`.hair-card[data-key="${CSS.escape(key)}"]`);
    if (!card) {
        updateSummaryCounts();
        return;
    }
    const isMarked = state.marked.has(key);
    const isFav = state.favorites.has(key);
    card.classList.toggle("marked-for-deletion", isMarked);
    card.classList.toggle("favorite", isFav);
    const cb = card.querySelector(".card-checkbox");
    if (cb) cb.textContent = isMarked ? "✓" : "";
    const br = card.querySelector(".card-badge-row");
    if (br) br.innerHTML = cardBadgesHtml(isMarked, isFav);
    updateSummaryCounts();
}

function updateSummaryCounts() {
    const nMarked = state.marked.size;
    document.getElementById("hair-count").textContent =
        `${state.filteredList.length} / ${NORMALIZED_HAIRS.length} hairs`;
    document.getElementById("marked-count").textContent = `(${nMarked})`;
    document.getElementById("selection-summary").textContent =
        `${nMarked} hair${nMarked !== 1 ? "s" : ""} marked to hide`;
    document.getElementById("apply-esp-btn").disabled = nMarked === 0;
    document.getElementById("select-banner").hidden = state.mode !== "select";
    document.getElementById("mode-hint").textContent = state.mode === "select"
        ? "Click to toggle hide · Shift+Click for range"
        : "Click to inspect 3D · Keys: ←/→ move, X hide, F fav, Space 3D";
}

function renderModFilters() {
    const container = document.getElementById("mod-filters");
    const counts = new Map();
    for (const h of NORMALIZED_HAIRS) {
        counts.set(h.mod, (counts.get(h.mod) || 0) + 1);
    }
    const mq = state.filters.modSearch.trim().toLowerCase();
    const mods = [...counts.keys()]
        .filter(m => !mq || m.toLowerCase().includes(mq))
        .sort((a, b) => a.localeCompare(b));

    container.innerHTML = mods.map(mod => {
        const checked = state.filters.mods.has(mod) ? "checked" : "";
        return `
        <label title="${escapeHtml(mod)}">
            <input type="checkbox" data-mod="${escapeHtml(mod)}" ${checked}>
            <span class="mod-label-text">${escapeHtml(mod)}</span>
            <span class="mod-label-count">(${counts.get(mod)})</span>
        </label>`;
    }).join("");

    document.getElementById("clear-mods-btn").hidden = state.filters.mods.size === 0;
}

// =====================================================================
// Selection, Triage & Keyboard Navigation
// =====================================================================

function toggleMark(key, recordUndo = true) {
    if (recordUndo) pushUndo();
    if (state.marked.has(key)) state.marked.delete(key);
    else state.marked.add(key);
    persistState();
    patchCardInPlace(key);
}

function toggleFavorite(key, recordUndo = true) {
    if (recordUndo) pushUndo();
    if (state.favorites.has(key)) state.favorites.delete(key);
    else state.favorites.add(key);
    persistState();
    patchCardInPlace(key);
}

function handleQuickMarkClick(key, isShift) {
    pushUndo();
    if (isShift && state.lastClickedKey) {
        const keys = state.filteredList.map(h => h.key);
        const a = keys.indexOf(state.lastClickedKey);
        const b = keys.indexOf(key);
        if (a !== -1 && b !== -1) {
            const slice = keys.slice(Math.min(a, b), Math.max(a, b) + 1);
            const anyUnmarked = slice.some(k => !state.marked.has(k));
            for (const k of slice) {
                if (anyUnmarked) state.marked.add(k);
                else state.marked.delete(k);
            }
            state.lastClickedKey = key;
            persistState();
            renderGrid();
            return;
        }
    }
    if (state.marked.has(key)) state.marked.delete(key);
    else state.marked.add(key);
    state.lastClickedKey = key;
    persistState();
    patchCardInPlace(key);
}

function moveKeyboardCursor(delta) {
    if (!state.filteredList.length) return;
    let idx = state.filteredList.findIndex(h => h.key === state.activeKey);
    if (idx === -1) idx = 0;
    else idx = Math.max(0, Math.min(state.filteredList.length - 1, idx + delta));
    const prev = document.querySelector(".hair-card.kb-active");
    if (prev) prev.classList.remove("kb-active");
    state.activeKey = state.filteredList[idx].key;
    const nextEl = document.querySelector(`.hair-card[data-key="${CSS.escape(state.activeKey)}"]`);
    if (nextEl) {
        nextEl.classList.add("kb-active");
        nextEl.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
}

// =====================================================================
// Interactive 360° WebGL 3D Orbit Viewer (Zero external JS libraries!)
// =====================================================================

const viewer3d = {
    gl: null,
    prog: null,
    scene: null,
    yaw: 0.58,
    pitch: 0.22,
    zoom: 1.0,
    showBust: true,
    tintHex: "",
    dragging: false,
    lastX: 0,
    lastY: 0,
    rafId: 0,
    meshCache: new Map(),

    init() {
        if (this.gl) return true;
        const canvas = document.getElementById("gl-canvas");
        const gl = canvas.getContext("webgl", { alpha: true, antialias: true });
        if (!gl) return false;
        this.gl = gl;

        const vs = `
            attribute vec3 a_pos;
            attribute vec3 a_nrm;
            attribute vec2 a_uv;
            uniform mat4 u_mvp;
            varying vec3 v_nrm;
            varying vec2 v_uv;
            void main() {
                v_nrm = a_nrm;
                v_uv = a_uv;
                gl_Position = u_mvp * vec4(a_pos, 1.0);
            }
        `;
        const fs = `
            precision mediump float;
            varying vec3 v_nrm;
            varying vec2 v_uv;
            uniform sampler2D u_tex;
            uniform int u_has_tex;
            uniform int u_is_bust;
            uniform vec3 u_view;
            uniform vec3 u_key;
            uniform vec3 u_fill;
            uniform vec3 u_tint;
            uniform int u_has_tint;
            uniform float u_alpha_ref;
            uniform int u_alpha_pass;
            void main() {
                vec3 n = normalize(v_nrm);
                if (!gl_FrontFacing) n = -n;
                vec3 v = normalize(u_view);
                if (u_is_bust == 1) {
                    float k = max(0.0, dot(n, normalize(u_key)));
                    float f = max(0.0, dot(n, normalize(u_fill)));
                    float rim = pow(1.0 - max(0.0, dot(n, v)), 2.8);
                    vec3 col = vec3(0.28, 0.29, 0.33) * (0.32 + 0.56 * k + 0.16 * f) + vec3(0.09, 0.10, 0.12) * rim;
                    gl_FragColor = vec4(col, 1.0);
                    return;
                }
                vec4 tex = (u_has_tex == 1) ? texture2D(u_tex, v_uv) : vec4(0.76, 0.68, 0.58, 1.0);
                float out_a = 1.0;
                if (u_alpha_pass == 1) {
                    if (u_has_tex == 1 && tex.a < u_alpha_ref) discard;
                } else if (u_alpha_pass == 2) {
                    if (tex.a >= u_alpha_ref || tex.a < 0.06) discard;
                    out_a = clamp(tex.a / max(u_alpha_ref, 0.05), 0.0, 1.0);
                } else if (u_alpha_pass == 3) {
                    if (tex.a < 0.03) discard;
                    out_a = tex.a;
                }
                vec3 base = tex.rgb;
                if (u_has_tint == 1) {
                    float lum = dot(base, vec3(0.299, 0.587, 0.114));
                    base = mix(base * u_tint * 1.45, u_tint * (0.35 + 1.15 * lum), 0.72);
                }
                vec3 lk = normalize(u_key);
                vec3 lf = normalize(u_fill);
                float nk = abs(dot(n, lk));
                float nf = abs(dot(n, lf));
                vec3 h = normalize(lk + v);
                vec3 tang = normalize(cross(n, vec3(0.0, 0.0, 1.0)) + vec3(0.001, 0.0, 0.0));
                float tdh = dot(tang, h);
                float sheen = pow(sqrt(max(0.0, 1.0 - tdh * tdh)), 20.0) * 0.18 * (0.35 + 0.65 * nk);
                float rim = pow(1.0 - abs(dot(n, v)), 3.0) * 0.28;
                vec3 col = base * (0.30 + 0.60 * nk + 0.20 * nf)
                         + (base * 0.4 + vec3(0.6)) * sheen
                         + vec3(0.76, 0.80, 0.88) * rim;
                gl_FragColor = vec4(clamp(col, 0.0, 1.0), out_a);
            }
        `;
        const compile = (type, src) => {
            const s = gl.createShader(type);
            gl.shaderSource(s, src);
            gl.compileShader(s);
            return s;
        };
        const prog = gl.createProgram();
        gl.attachShader(prog, compile(gl.VERTEX_SHADER, vs));
        gl.attachShader(prog, compile(gl.FRAGMENT_SHADER, fs));
        gl.linkProgram(prog);
        this.prog = prog;

        this.loc = {
            a_pos: gl.getAttribLocation(prog, "a_pos"),
            a_nrm: gl.getAttribLocation(prog, "a_nrm"),
            a_uv: gl.getAttribLocation(prog, "a_uv"),
            u_mvp: gl.getUniformLocation(prog, "u_mvp"),
            u_tex: gl.getUniformLocation(prog, "u_tex"),
            u_has_tex: gl.getUniformLocation(prog, "u_has_tex"),
            u_is_bust: gl.getUniformLocation(prog, "u_is_bust"),
            u_view: gl.getUniformLocation(prog, "u_view"),
            u_key: gl.getUniformLocation(prog, "u_key"),
            u_fill: gl.getUniformLocation(prog, "u_fill"),
            u_tint: gl.getUniformLocation(prog, "u_tint"),
            u_has_tint: gl.getUniformLocation(prog, "u_has_tint"),
            u_alpha_ref: gl.getUniformLocation(prog, "u_alpha_ref"),
            u_alpha_pass: gl.getUniformLocation(prog, "u_alpha_pass"),
        };

        canvas.addEventListener("pointerdown", (e) => {
            this.dragging = true;
            this.lastX = e.clientX;
            this.lastY = e.clientY;
            canvas.setPointerCapture(e.pointerId);
        });
        canvas.addEventListener("pointermove", (e) => {
            if (!this.dragging) return;
            this.yaw -= (e.clientX - this.lastX) * 0.012;
            this.pitch = Math.max(-1.35, Math.min(1.35, this.pitch + (e.clientY - this.lastY) * 0.012));
            this.lastX = e.clientX;
            this.lastY = e.clientY;
            this.draw();
        });
        canvas.addEventListener("pointerup", () => { this.dragging = false; });
        canvas.addEventListener("wheel", (e) => {
            e.preventDefault();
            this.zoom = Math.max(0.45, Math.min(2.6, this.zoom * (e.deltaY > 0 ? 1.08 : 0.92)));
            this.draw();
        }, { passive: false });
        canvas.addEventListener("dblclick", () => this.resetView());
        return true;
    },

    resetView() {
        this.yaw = 0.58;
        this.pitch = 0.22;
        this.zoom = 1.0;
        this.draw();
    },

    _b64ToF32(b64) {
        const bin = atob(b64);
        const buf = new ArrayBuffer(bin.length);
        const u8 = new Uint8Array(buf);
        for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
        return new Float32Array(buf);
    },

    _b64ToU16(b64) {
        const bin = atob(b64);
        const buf = new ArrayBuffer(bin.length);
        const u8 = new Uint8Array(buf);
        for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
        return new Uint16Array(buf);
    },

    _makeMesh(item, isBust) {
        const gl = this.gl;
        const pos = this._b64ToF32(item.pos_b64);
        const nrm = this._b64ToF32(item.nrm_b64);
        const uv = item.uv_b64 ? this._b64ToF32(item.uv_b64) : new Float32Array((pos.length / 3) * 2);
        const idx = this._b64ToU16(item.idx_b64);

        const mkBuf = (target, data) => {
            const b = gl.createBuffer();
            gl.bindBuffer(target, b);
            gl.bufferData(target, data, gl.STATIC_DRAW);
            return b;
        };

        const obj = {
            posBuf: mkBuf(gl.ARRAY_BUFFER, pos),
            nrmBuf: mkBuf(gl.ARRAY_BUFFER, nrm),
            uvBuf: mkBuf(gl.ARRAY_BUFFER, uv),
            idxBuf: mkBuf(gl.ELEMENT_ARRAY_BUFFER, idx),
            count: idx.length,
            isBust,
            alphaTest: Boolean(item.alpha_test),
            alphaBlend: Boolean(item.alpha_blend),
            alphaRef: item.alpha_ref || 0.28,
            tex: null,
        };

        if (!isBust && item.tex_url) {
            const tex = gl.createTexture();
            const img = new Image();
            img.onload = () => {
                gl.bindTexture(gl.TEXTURE_2D, tex);
                gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
                gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.REPEAT);
                gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
                gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
                gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
                obj.tex = tex;
                this.draw();
            };
            img.src = item.tex_url;
        }
        return obj;
    },

    loadPayload(payload) {
        if (!this.init()) return false;
        this.disposeScene();
        const rawBusts = payload.busts || (payload.bust ? [payload.bust] : []);
        this.scene = {
            center: payload.center,
            radius: payload.radius,
            busts: rawBusts.map(b => this._makeMesh(b, true)),
            shapes: payload.shapes.map(s => this._makeMesh(s, false)),
        };
        this.resetView();
        return true;
    },

    disposeScene() {
        if (!this.gl || !this.scene) return;
        const gl = this.gl;
        const kill = (m) => {
            if (!m) return;
            gl.deleteBuffer(m.posBuf);
            gl.deleteBuffer(m.nrmBuf);
            gl.deleteBuffer(m.uvBuf);
            gl.deleteBuffer(m.idxBuf);
            if (m.tex) gl.deleteTexture(m.tex);
        };
        (this.scene.busts || []).forEach(kill);
        this.scene.shapes.forEach(kill);
        this.scene = null;
    },

    draw() {
        const gl = this.gl;
        if (!gl || !this.scene) return;
        const { center, radius, busts, shapes } = this.scene;

        gl.viewport(0, 0, gl.canvas.width, gl.canvas.height);
        gl.clearColor(0, 0, 0, 0);
        gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
        gl.enable(gl.DEPTH_TEST);
        gl.disable(gl.CULL_FACE);

        const cp = Math.cos(this.pitch), sp = Math.sin(this.pitch);
        const cy = Math.cos(this.yaw), sy = Math.sin(this.yaw);
        const fwd = [cp * sy, cp * cy, sp];
        const upHint = [0, 0, 1];
        const norm = (v) => {
            const l = Math.hypot(v[0], v[1], v[2]) || 1;
            return [v[0] / l, v[1] / l, v[2] / l];
        };
        const cross = (a, b) => [
            a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0],
        ];
        const right = norm(cross(upHint, fwd));
        const up = cross(fwd, right);

        const half = radius * 1.15 * this.zoom;
        // Center orthographic clip volume on `center` so zoom never clips front/back!
        const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
        const tx = -dot(right, center), ty = -dot(up, center), tz = -dot(fwd, center);
        const sx = 1 / half, sy2 = 1 / half, sz = -1 / (radius * 4.0);
        const mvp = new Float32Array([
            right[0] * sx, up[0] * sy2, fwd[0] * sz, 0,
            right[1] * sx, up[1] * sy2, fwd[1] * sz, 0,
            right[2] * sx, up[2] * sy2, fwd[2] * sz, 0,
            tx * sx,       ty * sy2,    tz * sz,     1,
        ]);

        const keyL = norm([fwd[0] * 0.72 + right[0] * 0.48 + up[0] * 0.5,
                           fwd[1] * 0.72 + right[1] * 0.48 + up[1] * 0.5,
                           fwd[2] * 0.72 + right[2] * 0.48 + up[2] * 0.5]);
        const fillL = norm([fwd[0] * 0.45 - right[0] * 0.75 + up[0] * 0.25,
                            fwd[1] * 0.45 - right[1] * 0.75 + up[1] * 0.25,
                            fwd[2] * 0.45 - right[2] * 0.75 + up[2] * 0.25]);

        gl.useProgram(this.prog);
        gl.uniformMatrix4fv(this.loc.u_mvp, false, mvp);
        gl.uniform3fv(this.loc.u_view, fwd);
        gl.uniform3fv(this.loc.u_key, keyL);
        gl.uniform3fv(this.loc.u_fill, fillL);
        gl.uniform1i(this.loc.u_tex, 0);

        if (this.tintHex) {
            const r = parseInt(this.tintHex.slice(1, 3), 16) / 255;
            const g = parseInt(this.tintHex.slice(3, 5), 16) / 255;
            const b = parseInt(this.tintHex.slice(5, 7), 16) / 255;
            gl.uniform3f(this.loc.u_tint, r, g, b);
            gl.uniform1i(this.loc.u_has_tint, 1);
        } else {
            gl.uniform1i(this.loc.u_has_tint, 0);
        }

        const drawMesh = (m, alphaPass) => {
            gl.bindBuffer(gl.ARRAY_BUFFER, m.posBuf);
            gl.enableVertexAttribArray(this.loc.a_pos);
            gl.vertexAttribPointer(this.loc.a_pos, 3, gl.FLOAT, false, 0, 0);

            gl.bindBuffer(gl.ARRAY_BUFFER, m.nrmBuf);
            gl.enableVertexAttribArray(this.loc.a_nrm);
            gl.vertexAttribPointer(this.loc.a_nrm, 3, gl.FLOAT, false, 0, 0);

            gl.bindBuffer(gl.ARRAY_BUFFER, m.uvBuf);
            gl.enableVertexAttribArray(this.loc.a_uv);
            gl.vertexAttribPointer(this.loc.a_uv, 2, gl.FLOAT, false, 0, 0);

            gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, m.idxBuf);
            gl.uniform1i(this.loc.u_is_bust, m.isBust ? 1 : 0);
            gl.uniform1f(this.loc.u_alpha_ref, m.alphaRef);
            gl.uniform1i(this.loc.u_alpha_pass, alphaPass);
            if (m.tex) {
                gl.activeTexture(gl.TEXTURE0);
                gl.bindTexture(gl.TEXTURE_2D, m.tex);
                gl.uniform1i(this.loc.u_has_tex, 1);
            } else {
                gl.uniform1i(this.loc.u_has_tex, 0);
            }
            gl.drawElements(gl.TRIANGLES, m.count, gl.UNSIGNED_SHORT, 0);
        };

        // Pass 1: Solid bust + opaque/alpha-tested cores
        gl.disable(gl.BLEND);
        gl.depthMask(true);
        if (this.showBust && busts) busts.forEach(b => drawMesh(b, 0));
        shapes.forEach(s => {
            if (s.alphaBlend && !s.alphaTest && s.tex) return;
            drawMesh(s, s.tex ? 1 : 0);
        });

        // Pass 2: Soft alpha-blended hairlines & wispy fringes
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
        gl.depthMask(false);
        shapes.forEach(s => {
            if (!s.tex) return;
            if (s.alphaBlend && !s.alphaTest) drawMesh(s, 3);
            else if (s.alphaBlend && s.alphaTest) drawMesh(s, 2);
        });
        gl.depthMask(true);
        gl.disable(gl.BLEND);
    },
};

// =====================================================================
// Inspector Modal (<dialog>)
// =====================================================================

let inspectorKey = null;
let inspectorStageMode = "3d";

function updateInspectorButtons() {
    if (!inspectorKey) return;
    const delBtn = document.getElementById("modal-toggle-delete");
    const favBtn = document.getElementById("modal-toggle-favorite");
    delBtn.textContent = state.marked.has(inspectorKey)
        ? "Restore to RaceMenu"
        : "Hide from RaceMenu";
    favBtn.textContent = state.favorites.has(inspectorKey)
        ? "★ Remove Favorite"
        : "☆ Add Favorite";
}

function updateInspector2D() {
    const hair = HAIR_BY_KEY.get(inspectorKey);
    if (!hair) return;
    const box = document.getElementById("modal-2d-preview");
    const src = (inspectorStageMode === "back" && hair.thumbnail_back)
        ? hair.thumbnail_back
        : hair.thumbnail;
    if (src) {
        box.innerHTML = `<img src="${escapeHtml(src)}" alt="${escapeHtml(hair.display_name)}">`;
    } else {
        box.innerHTML = makeSvgPlaceholder(hair);
    }
}

function setInspectorStage(mode) {
    inspectorStageMode = mode;
    document.querySelectorAll(".stage-view-toggle button").forEach(b => {
        b.classList.toggle("active", b.dataset.stage === mode);
    });
    const canvas = document.getElementById("gl-canvas");
    const box2d = document.getElementById("modal-2d-preview");
    const overlay = document.getElementById("gl-status-overlay");
    if (mode === "3d") {
        canvas.hidden = false;
        box2d.hidden = true;
        loadInspector3D(inspectorKey);
    } else {
        canvas.hidden = true;
        box2d.hidden = false;
        overlay.hidden = true;
        updateInspector2D();
    }
}

function loadInspector3D(key) {
    const hair = HAIR_BY_KEY.get(key);
    const overlay = document.getElementById("gl-status-overlay");
    if (!hair) return;

    if (!qtBridge || !qtBridge.getHairMesh) {
        // Standalone browser fallback (no Qt bridge): fall back cleanly to 2D
        overlay.hidden = true;
        document.getElementById("gl-canvas").hidden = true;
        document.getElementById("modal-2d-preview").hidden = false;
        updateInspector2D();
        return;
    }

    if (viewer3d.meshCache.has(key)) {
        const cached = viewer3d.meshCache.get(key);
        if (cached.ok) {
            overlay.hidden = true;
            viewer3d.loadPayload(cached);
        } else {
            overlay.textContent = cached.error || "3D unavailable — showing 2D";
            overlay.hidden = false;
            document.getElementById("gl-canvas").hidden = true;
            document.getElementById("modal-2d-preview").hidden = false;
            updateInspector2D();
        }
        return;
    }

    overlay.textContent = "Loading 3D mesh…";
    overlay.hidden = false;
    qtBridge.getHairMesh(JSON.stringify(hair), (respStr) => {
        if (inspectorKey !== key || inspectorStageMode !== "3d") return;
        try {
            const payload = JSON.parse(respStr);
            if (viewer3d.meshCache.size > 16) {
                const oldest = viewer3d.meshCache.keys().next().value;
                viewer3d.meshCache.delete(oldest);
            }
            viewer3d.meshCache.set(key, payload);
            if (payload.ok) {
                overlay.hidden = true;
                viewer3d.loadPayload(payload);
            } else {
                overlay.textContent = payload.error || "No 3D mesh — showing 2D";
                document.getElementById("gl-canvas").hidden = true;
                document.getElementById("modal-2d-preview").hidden = false;
                updateInspector2D();
            }
        } catch (_) {
            overlay.textContent = "3D preview unavailable";
        }
    });
}

function openInspector(key) {
    const hair = HAIR_BY_KEY.get(key);
    if (!hair) return;
    inspectorKey = key;
    state.activeKey = key;

    document.getElementById("modal-name").textContent = hair.display_name;
    document.getElementById("modal-edid").textContent =
        hair.display_name !== hair.name ? `EditorID: ${hair.name}` : `Key: ${hair.key}`;

    const tags = [];
    if (hair.gender) tags.push(`<span class="micro-tag">${escapeHtml(hair.gender)}</span>`);
    if (hair.dup_group) tags.push(`<span class="micro-tag dup">Shared Mesh</span>`);
    if (hair.vert_count) tags.push(`<span class="micro-tag">${hair.vert_count.toLocaleString()} verts</span>`);
    document.getElementById("modal-tags").innerHTML = tags.join("");

    const rows = [
        ["Source Mod", hair.mod],
        ["Plugin", (hair.esps && hair.esps.join(", ")) || hair.origin_plugin || "—"],
        ["FormID", hair.formid || "—"],
        ["Origin", hair.origin_plugin ? `${hair.origin_plugin} (${hair.origin_local_id || "?"})` : "—"],
        ["Mesh", hair.mesh_path || "(via Extra Parts)"],
    ];
    document.getElementById("modal-details").innerHTML = rows
        .map(([k, v]) => `<dt>${escapeHtml(k)}</dt><dd>${escapeHtml(v)}</dd>`)
        .join("");

    updateInspectorButtons();

    const idx = state.filteredList.findIndex(h => h.key === key);
    document.getElementById("modal-prev-btn").disabled = idx <= 0;
    document.getElementById("modal-next-btn").disabled = idx === -1 || idx >= state.filteredList.length - 1;

    const dlg = document.getElementById("inspector-dialog");
    if (!dlg.open) dlg.showModal();
    setInspectorStage(qtBridge ? "3d" : "front");
}

function stepInspector(delta) {
    if (!inspectorKey || !state.filteredList.length) return;
    const idx = state.filteredList.findIndex(h => h.key === inspectorKey);
    const nextIdx = idx + delta;
    if (nextIdx >= 0 && nextIdx < state.filteredList.length) {
        openInspector(state.filteredList[nextIdx].key);
    }
}

// =====================================================================
// One-Click Apply Override ESP (QWebChannel + Browser Fallback)
// =====================================================================

function buildMarkedPayload() {
    const out = [];
    for (const key of state.marked) {
        const h = HAIR_BY_KEY.get(key);
        if (!h) continue;
        out.push({
            key: h.key,
            name: h.name,
            plugin: (h.esps && h.esps[0]) || h.origin_plugin || null,
            origin_plugin: h.origin_plugin || null,
            origin_local_id: h.origin_local_id || null,
            formid: h.formid,
            gender: h.gender,
            mod: h.mod,
        });
    }
    return out;
}

function showResultDialog(res) {
    const dlg = document.getElementById("result-dialog");
    const title = document.getElementById("result-title");
    const body = document.getElementById("result-body");
    const openBtn = document.getElementById("result-open-folder");

    if (res.success) {
        title.textContent = "Override ESP Ready";
        lastOutputPath = res.deployed_path || res.output_path || "";
        const eslLabel = res.esl_flagged ? "ESL / 0 Slots" : "Standard ESP";
        body.innerHTML = `
            <div class="stat-grid">
                <div class="stat-card"><div class="stat-val">${res.record_count}</div><div class="stat-lbl">Hairs Hidden</div></div>
                <div class="stat-card"><div class="stat-val">${res.full_clones ?? res.record_count}</div><div class="stat-lbl">NPC-Safe Clones</div></div>
                <div class="stat-card"><div class="stat-val">${escapeHtml(eslLabel)}</div><div class="stat-lbl">${res.master_count} Master(s)</div></div>
            </div>
            <div class="deploy-box">
                <strong>${res.deployed ? "Auto-Deployed:" : "Saved:"}</strong><br>
                ${escapeHtml(res.deploy_note || res.output_path)}
            </div>
            ${(res.errors && res.errors.length) ? `<div class="warn-box">${res.errors.map(escapeHtml).join("<br>")}</div>` : ""}
        `;
        openBtn.hidden = !(qtBridge && lastOutputPath);
    } else {
        title.textContent = "Override ESP Failed";
        body.innerHTML = `<div class="warn-box">${(res.errors || ["Unknown error"]).map(escapeHtml).join("<br>")}</div>`;
        openBtn.hidden = true;
    }
    if (!dlg.open) dlg.showModal();
}

function applyOverrideEsp() {
    const payload = buildMarkedPayload();
    if (!payload.length) return;

    if (qtBridge && qtBridge.applyOverrideEsp) {
        const btn = document.getElementById("apply-esp-btn");
        btn.disabled = true;
        btn.textContent = "Generating ESP…";
        qtBridge.applyOverrideEsp(JSON.stringify(payload), (respStr) => {
            btn.textContent = "Apply Override ESP";
            btn.disabled = state.marked.size === 0;
            try {
                showResultDialog(JSON.parse(respStr));
            } catch (e) {
                showResultDialog({ success: false, errors: [String(e)] });
            }
        });
        return;
    }

    // Standalone browser fallback: download marked_hairs.json
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "marked_hairs.json";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}

// =====================================================================
// Live QtWebChannel Setup (Streaming Thumbnails + Disk State)
// =====================================================================

function initQtChannel() {
    if (typeof QWebChannel === "undefined" || !window.qt || !window.qt.webChannelTransport) {
        return;
    }
    new QWebChannel(window.qt.webChannelTransport, (channel) => {
        qtBridge = channel.objects.hairloom;
        if (!qtBridge) return;

        // Hydrate saved state from disk (hairloom_state.json) if present
        qtBridge.loadUserState((diskJson) => {
            if (diskJson) {
                try {
                    applyParsedState(JSON.parse(diskJson));
                    restoreControlsToUI();
                    renderProfileSelect();
                    renderModFilters();
                    renderGrid();
                } catch (_) {}
            }
        });

        // Live streaming thumbnail updates during Render!
        qtBridge.thumbUpdated.connect((jsonStr) => {
            try {
                const info = JSON.parse(jsonStr);
                const h = HAIR_BY_KEY.get(info.key) || HAIR_BY_ID.get(info.id);
                if (!h) return;
                const bust = `?v=${Date.now()}`;
                h.thumbnail = info.thumbnail + bust;
                if (info.thumbnail_back) h.thumbnail_back = info.thumbnail_back + bust;
                if (info.vert_count) h.vert_count = info.vert_count;

                const card = document.querySelector(`.hair-card[data-key="${CSS.escape(h.key)}"]`);
                if (card) {
                    const prev = card.querySelector(".card-preview");
                    if (prev) {
                        prev.querySelectorAll("img, svg").forEach(el => el.remove());
                        prev.insertAdjacentHTML("beforeend", cardMediaHtml(h));
                        const tagsEl = prev.querySelector(".card-tags-overlay");
                        if (tagsEl) tagsEl.innerHTML = cardTagsHtml(h);
                    }
                }
                updateBadges();
            } catch (_) {}
        });

        qtBridge.syncStatus.connect((jsonStr) => {
            const pill = document.getElementById("sync-live-pill");
            try {
                const s = JSON.parse(jsonStr);
                if (s.running) {
                    pill.hidden = false;
                    pill.textContent = s.total
                        ? `Rendering ${s.current}/${s.total}`
                        : (s.stage || "Syncing…");
                } else {
                    pill.hidden = true;
                }
            } catch (_) {}
        });
    });
}

// =====================================================================
// Dialog Light-Dismiss Fallback (for Chromium < 134 / Safari)
// =====================================================================

function installDialogClosedByFallback() {
    if ("closedBy" in HTMLDialogElement.prototype) return;
    const isOutside = (e, dlg) => {
        const r = dlg.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dlg of document.querySelectorAll('dialog[closedby="any"]')) {
        let downOutside = false;
        dlg.addEventListener("pointerdown", (e) => { downOutside = isOutside(e, dlg); });
        dlg.addEventListener("pointerup", (e) => {
            if (downOutside && isOutside(e, dlg)) dlg.close();
        });
    }
}

// =====================================================================
// Badges & Listeners
// =====================================================================

function updateBadges() {
    const srcBadge = document.getElementById("data-source-badge");
    srcBadge.hidden = false;
    if (USING_REAL_DATA) {
        srcBadge.textContent = `${NORMALIZED_HAIRS.length} hairs`;
        srcBadge.style.color = "var(--success)";
    } else {
        srcBadge.textContent = "demo mode — click Sync Load Order";
        srcBadge.style.color = "var(--accent-hover)";
    }

    const thumbBadge = document.getElementById("thumbnails-badge");
    const withThumbs = NORMALIZED_HAIRS.filter(h => h.thumbnail).length;
    thumbBadge.hidden = false;
    const pct = NORMALIZED_HAIRS.length ? Math.round((withThumbs / NORMALIZED_HAIRS.length) * 100) : 0;
    thumbBadge.textContent = `thumbs: ${withThumbs}/${NORMALIZED_HAIRS.length} (${pct}%)`;
    thumbBadge.style.color = withThumbs === NORMALIZED_HAIRS.length ? "var(--success)" : "var(--info)";
}

function restoreControlsToUI() {
    document.getElementById("search").value = state.filters.search;
    document.getElementById("sort-select").value = state.sort;
    document.getElementById("card-size-slider").value = state.cardSize;
    document.querySelectorAll(".view-toggle button").forEach(b => b.classList.toggle("active", b.dataset.view === state.view));
    document.querySelectorAll(".sex-toggle button").forEach(b => b.classList.toggle("active", b.dataset.sex === state.filters.sex));
    document.querySelectorAll(".mode-toggle button").forEach(b => b.classList.toggle("active", b.dataset.mode === state.mode));
    document.getElementById("chip-dups").setAttribute("aria-pressed", String(state.filters.dupsOnly));
    document.getElementById("chip-heavy").setAttribute("aria-pressed", String(state.filters.heavyOnly));
}

function attachListeners() {
    // Event delegation: ONE listener for the entire hair grid
    document.getElementById("hair-grid").addEventListener("click", (e) => {
        const card = e.target.closest(".hair-card");
        if (!card) return;
        const key = card.dataset.key;
        state.activeKey = key;
        if (state.mode === "select") {
            handleQuickMarkClick(key, e.shiftKey);
        } else {
            openInspector(key);
        }
    });

    // Search (debounced slightly for huge load orders)
    let searchTimer = 0;
    document.getElementById("search").addEventListener("input", (e) => {
        state.filters.search = e.target.value;
        clearTimeout(searchTimer);
        searchTimer = setTimeout(() => { persistState(); renderGrid(); }, 80);
    });

    document.getElementById("mod-search").addEventListener("input", (e) => {
        state.filters.modSearch = e.target.value;
        renderModFilters();
    });

    document.getElementById("mod-filters").addEventListener("change", (e) => {
        if (e.target.type !== "checkbox") return;
        const mod = e.target.dataset.mod;
        if (e.target.checked) state.filters.mods.add(mod);
        else state.filters.mods.delete(mod);
        document.getElementById("clear-mods-btn").hidden = state.filters.mods.size === 0;
        persistState();
        renderGrid();
    });

    document.getElementById("clear-mods-btn").addEventListener("click", () => {
        state.filters.mods.clear();
        renderModFilters();
        persistState();
        renderGrid();
    });

    const wireSeg = (selector, prop, attr, onExtra) => {
        document.querySelectorAll(`${selector} button`).forEach(btn => {
            btn.addEventListener("click", () => {
                document.querySelectorAll(`${selector} button`).forEach(b => b.classList.toggle("active", b === btn));
                if (onExtra) onExtra(btn.dataset[attr]);
                else state.filters[prop] = btn.dataset[attr];
                persistState();
                renderGrid();
            });
        });
    };
    wireSeg(".view-toggle", null, "view", v => { state.view = v; });
    wireSeg(".sex-toggle", "sex", "sex");
    wireSeg(".mode-toggle", null, "mode", m => { state.mode = m; if (m === "browse") state.lastClickedKey = null; });

    const wireChip = (id, prop) => {
        const el = document.getElementById(id);
        el.addEventListener("click", () => {
            state.filters[prop] = !state.filters[prop];
            el.setAttribute("aria-pressed", String(state.filters[prop]));
            persistState();
            renderGrid();
        });
    };
    wireChip("chip-dups", "dupsOnly");
    wireChip("chip-heavy", "heavyOnly");

    document.getElementById("sort-select").addEventListener("change", (e) => {
        state.sort = e.target.value;
        persistState();
        renderGrid();
    });

    document.getElementById("card-size-slider").addEventListener("input", (e) => {
        state.cardSize = parseInt(e.target.value, 10) || 180;
        document.documentElement.style.setProperty("--card-min", `${state.cardSize}px`);
        persistState();
    });

    document.getElementById("toggle-all-back").addEventListener("change", (e) => {
        document.body.classList.toggle("show-all-back", e.target.checked);
    });

    // Profiles
    document.getElementById("profile-select").addEventListener("change", (e) => {
        switchProfile(e.target.value);
    });
    document.getElementById("profile-new-btn").addEventListener("click", () => {
        const name = prompt("New curation profile name (e.g. Nord Warrior):");
        if (!name || !name.trim()) return;
        const clean = name.trim();
        if (!state.profiles[clean]) {
            state.profiles[clean] = { marked: [], favorites: [] };
        }
        switchProfile(clean);
    });
    document.getElementById("profile-del-btn").addEventListener("click", () => {
        const names = Object.keys(state.profiles);
        if (names.length <= 1) return;
        if (!confirm(`Delete profile "${state.activeProfile}"?`)) return;
        delete state.profiles[state.activeProfile];
        const fallback = Object.keys(state.profiles)[0];
        state.activeProfile = fallback;
        state.marked = new Set(state.profiles[fallback].marked || []);
        state.favorites = new Set(state.profiles[fallback].favorites || []);
        persistState();
        renderProfileSelect();
        renderGrid();
    });

    // Batch actions
    document.getElementById("select-all-btn").addEventListener("click", () => {
        if (!state.filteredList.length) return;
        pushUndo();
        state.filteredList.forEach(h => state.marked.add(h.key));
        persistState();
        renderGrid();
    });
    document.getElementById("deselect-all-btn").addEventListener("click", () => {
        if (!state.filteredList.length) return;
        pushUndo();
        state.filteredList.forEach(h => state.marked.delete(h.key));
        persistState();
        renderGrid();
    });
    document.getElementById("select-done-btn").addEventListener("click", () => {
        state.mode = "browse";
        state.lastClickedKey = null;
        restoreControlsToUI();
        persistState();
        renderGrid();
    });

    // Persistent action-bar batch buttons (same behaviour as the Quick Mark banner,
    // available in every mode and view)
    document.getElementById("mark-all-btn").addEventListener("click", () => {
        if (!state.filteredList.length) return;
        pushUndo();
        state.filteredList.forEach(h => state.marked.add(h.key));
        persistState();
        renderGrid();
    });
    document.getElementById("unmark-all-btn").addEventListener("click", () => {
        if (!state.filteredList.length) return;
        const hiddenHere = state.filteredList.filter(h => state.marked.has(h.key));
        if (!hiddenHere.length) return;
        pushUndo();
        hiddenHere.forEach(h => state.marked.delete(h.key));
        persistState();
        renderGrid();
    });

    document.getElementById("undo-btn").addEventListener("click", undo);
    document.getElementById("redo-btn").addEventListener("click", redo);
    document.getElementById("clear-marks-btn").addEventListener("click", () => {
        if (!state.marked.size) return;
        if (!confirm(`Restore all ${state.marked.size} hidden hair(s)?`)) return;
        pushUndo();
        state.marked.clear();
        state.lastClickedKey = null;
        persistState();
        renderGrid();
    });
    document.getElementById("apply-esp-btn").addEventListener("click", applyOverrideEsp);

    // Inspector controls
    document.querySelectorAll(".stage-view-toggle button").forEach(btn => {
        btn.addEventListener("click", () => setInspectorStage(btn.dataset.stage));
    });
    document.getElementById("viewer-bust-toggle").addEventListener("change", (e) => {
        viewer3d.showBust = e.target.checked;
        viewer3d.draw();
    });
    document.getElementById("viewer-reset-btn").addEventListener("click", () => viewer3d.resetView());
    document.querySelectorAll(".tint-swatch").forEach(btn => {
        btn.addEventListener("click", () => {
            document.querySelectorAll(".tint-swatch").forEach(b => b.classList.toggle("active", b === btn));
            viewer3d.tintHex = btn.dataset.tint || "";
            viewer3d.draw();
        });
    });
    document.getElementById("tint-custom").addEventListener("input", (e) => {
        document.querySelectorAll(".tint-swatch").forEach(b => b.classList.remove("active"));
        viewer3d.tintHex = e.target.value;
        viewer3d.draw();
    });
    document.getElementById("modal-prev-btn").addEventListener("click", () => stepInspector(-1));
    document.getElementById("modal-next-btn").addEventListener("click", () => stepInspector(1));
    document.getElementById("modal-toggle-delete").addEventListener("click", () => {
        if (!inspectorKey) return;
        toggleMark(inspectorKey);
        updateInspectorButtons();
    });
    document.getElementById("modal-toggle-favorite").addEventListener("click", () => {
        if (!inspectorKey) return;
        toggleFavorite(inspectorKey);
        updateInspectorButtons();
    });
    document.getElementById("result-open-folder").addEventListener("click", () => {
        if (qtBridge && qtBridge.openFolder) qtBridge.openFolder(lastOutputPath);
    });

    // Global Keyboard Triage Shortcuts (native <dialog> handles Esc automatically!)
    document.addEventListener("keydown", (e) => {
        const tag = (e.target && e.target.tagName) || "";
        if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;

        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
            e.preventDefault();
            if (e.shiftKey) redo(); else undo();
            return;
        }
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") {
            e.preventDefault();
            redo();
            return;
        }

        const inspectorOpen = document.getElementById("inspector-dialog").open;
        if (inspectorOpen) {
            if (e.key === "ArrowLeft") { e.preventDefault(); stepInspector(-1); }
            else if (e.key === "ArrowRight") { e.preventDefault(); stepInspector(1); }
            else if (e.key.toLowerCase() === "x") { e.preventDefault(); toggleMark(inspectorKey); updateInspectorButtons(); }
            else if (e.key.toLowerCase() === "f") { e.preventDefault(); toggleFavorite(inspectorKey); updateInspectorButtons(); }
            return;
        }

        if (e.key === "ArrowRight") { e.preventDefault(); moveKeyboardCursor(1); }
        else if (e.key === "ArrowLeft") { e.preventDefault(); moveKeyboardCursor(-1); }
        else if (e.key === "ArrowDown") { e.preventDefault(); moveKeyboardCursor(4); }
        else if (e.key === "ArrowUp") { e.preventDefault(); moveKeyboardCursor(-4); }
        else if ((e.key.toLowerCase() === "x" || e.key === "Delete") && state.activeKey) {
            e.preventDefault();
            toggleMark(state.activeKey);
        } else if (e.key.toLowerCase() === "f" && state.activeKey) {
            e.preventDefault();
            toggleFavorite(state.activeKey);
        } else if ((e.key === " " || e.key === "Enter") && state.activeKey) {
            e.preventDefault();
            openInspector(state.activeKey);
        } else if (e.key.toLowerCase() === "s") {
            state.mode = state.mode === "select" ? "browse" : "select";
            restoreControlsToUI();
            persistState();
            renderGrid();
        }
    });
}

// =====================================================================
// Init
// =====================================================================

function init() {
    loadLocalState();
    installDialogClosedByFallback();
    restoreControlsToUI();
    renderProfileSelect();
    renderModFilters();
    renderGrid();
    updateBadges();
    updateUndoButtons();
    attachListeners();
    initQtChannel();
}

window.addEventListener("DOMContentLoaded", init);

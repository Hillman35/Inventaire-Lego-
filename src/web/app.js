"use strict";
const $ = (id) => document.getElementById(id);
const main = $("main"), sheet = $("sheet");
const COLORS = ["#D7263D", "#1D5FBF", "#F2B705", "#1E8A4C", "#E8731A", "#7A4FBF", "#1C9AA8", "#D65A9B"];
const STATES = { "": "Non précisé", neuf: "Neuf, boîte fermée", monte: "Monté", demonte: "Démonté", incomplet: "Incomplet" };
const nf = new Intl.NumberFormat("fr-FR");
let app = { profiles: [], total: {}, catalog: {} };
let view = 0;          // change à chaque page : une réponse tardive ne dessine pas ailleurs
let stopCamera = null;
let onSheetClose = null;
const memo = {
  get: (k) => { try { return localStorage.getItem("invlego." + k) || ""; } catch { return ""; } },
  set: (k, v) => { try { localStorage.setItem("invlego." + k, v); } catch { /* navigation privée */ } },
};

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "style") for (const [p, x] of Object.entries(v)) el.style.setProperty(p, x);
    else if (k === "value") el.value = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...kids.flat().filter((x) => x != null && x !== false));
  return el;
}
const plural = (n, one, many) => `${nf.format(n)} ${n > 1 ? many : one}`;
const shortNum = (num) => num.replace(/-1$/, "");
const dateOf = (t) => new Date(t * 1000).toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" });

let toastTimer;
function toast(text) {
  $("toast").textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").textContent = ""; }, 3800);
}

/* Ouverte dans DSM (donc aussi par QuickConnect), la page passe par api.cgi, qui vérifie la session DSM. */
const DSM = location.pathname.startsWith("/webman/3rdparty/");
let synoToken = "";
const link = (path, method) => (!DSM ? "api/" + path
  : `api.cgi?p=${encodeURIComponent("/api/" + path)}${method ? "&m=" + method : ""}${synoToken ? "&SynoToken=" + encodeURIComponent(synoToken) : ""}`);
async function findToken() {
  for (const w of [window.parent, window.opener]) {
    try { synoToken = w.SYNO.SDS.Session.SynoToken || synoToken; } catch { /* fenêtre absente ou étrangère */ }
  }
  try {
    synoToken = (await (await fetch("/webman/login.cgi", { cache: "no-store" })).json()).SynoToken || synoToken;
  } catch { /* pas de jeton : la session peut suffire */ }
}
async function api(method, path, body) {
  const send = async () => {
    let res;
    try {
      res = await fetch(link(path, method === "GET" ? "" : method), {
        method: DSM && method !== "GET" ? "POST" : method,
        headers: { "X-Requested-With": "inventaire", "Content-Type": "application/json" },
        body: method === "GET" ? undefined : JSON.stringify(body || {}),
      });
    } catch { throw new Error("Le NAS ne répond pas. Vérifie la connexion puis réessaie."); }
    const data = await res.json().catch(() => ({ error: "Réponse illisible du serveur." }));
    return { data, status: data._status || (data.error && res.ok ? 500 : res.status) };
  };
  let { data, status } = await send();
  if (data.dsm) { await findToken(); ({ data, status } = await send()); }
  if (data.dsm) { showNoSession(data.error); throw new Error("Connexion à DSM demandée."); }
  if (status === 401) { showLogin(); throw new Error("Code d'accès demandé."); }
  if (status >= 400) throw new Error(data.error);
  return data;
}
/** Exécute une action et affiche l'erreur éventuelle. */
const attempt = async (fn) => { try { return await fn(); } catch (e) { toast(e.message); } };
const refresh = async () => { app = await api("GET", "state"); $("dot").hidden = !app.update; };
const params = (o) => new URLSearchParams(Object.entries(o).filter(([, v]) => v !== "" && v != null)).toString();

function tint(hex) {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return { "--c": hex, "--t": 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.2 ? "#17202B" : "#fff" };
}
const profileOf = (id) => app.profiles.find((p) => p.id === id);
const brick = (label, color, props) => h("button", { type: "button", class: "brick", style: tint(color), ...props }, h("span", {}, label));

const picture = (set) => photo(set.img_url, "image?" + params({ num: set.set_num }));
function photo(url, relay) {
  const box = h("div", { class: "pic" });
  if (!url || !/^https:\/\//.test(url)) { box.append("Pas d'image"); return box; }
  const img = h("img", { src: url, alt: "", loading: "lazy" });
  let relayed = !DSM;
  img.addEventListener("error", () => {
    if (relayed) return box.replaceChildren("Image indisponible");
    relayed = true;         // DSM interdit les images venues d'ailleurs : le NAS la fournit
    relays.push([img, link(relay)]);
    nextRelay();
  });
  box.append(img);
  return box;
}
/* Chaque image relayée lance un programme sur le NAS : six à la fois, même pour un set de 700 références. */
const relays = [];
let relaying = 0;
function nextRelay() {
  while (relaying < 6 && relays.length) {
    const [img, src] = relays.shift();
    if (!img.isConnected) continue;
    relaying++;
    const done = () => { img.removeEventListener("load", done); img.removeEventListener("error", done); relaying--; nextRelay(); };
    img.addEventListener("load", done);
    img.addEventListener("error", done);
    img.loading = "eager";
    img.src = src;
  }
}
function setCard(set, onchange, withManual) {
  const tags = set.owners.map((o) => {
    const p = profileOf(o.profile_id);
    return p && h("span", { class: "tag", style: tint(p.color) }, p.name + (o.quantity > 1 ? ` ×${o.quantity}` : ""));
  });
  return h("div", { class: "card" }, h("button", { type: "button", class: "open", onclick: () => openSet(set, null, onchange) }, picture(set),
    h("span", { class: "txt" }, h("span", { class: "small muted num" }, shortNum(set.set_num) + (set.year ? ` · ${set.year}` : "")),
      h("span", { class: "name" }, set.name),
      set.num_parts ? h("span", { class: "small muted" }, plural(set.num_parts, "pièce", "pièces")) : null,
      tags.length ? h("span", { class: "tags" }, tags) : null)),
  // Une fiche créée à la main n'a ni notice ni pièces : la place reste vide pour garder les noms alignés.
  withManual ? h("div", { class: "foot" + (set.custom ? " none" : "") }, manualButton(set), partsButton(set)) : null);
}
const partsButton = (set) => h("button", { type: "button", class: "btn plain", "aria-label": `Voir les pièces de ${set.name}`, onclick: () => { closeSheet(); location.hash = "#/pieces/" + set.set_num; } }, "Pièces");

/* ---------- notices ---------- */
const weight = (n) => (n ? `${nf.format(Math.max(1, Math.round(n / 1e6)))} Mo` : "");
const manualLink = (set, i) => link("manual?" + params({ num: set.set_num, i }));
function manualButton(set) {
  return h("button", { type: "button", class: "btn plain manual", "aria-label": `Télécharger la notice de ${set.name}`, onclick: async (e) => {
    const button = e.currentTarget;
    button.disabled = true;
    button.lastChild.textContent = "Recherche…";
    await attempt(() => getManual(set));
    button.disabled = false;
    button.lastChild.textContent = "Notice PDF";
  } }, icon("M12 4v11M7 10.500l5 5 5-5M5 20h14"), h("span", {}, "Notice PDF"));
}
function icon(path) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), line = document.createElementNS(svg.namespaceURI, "path");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  line.setAttribute("d", path);
  svg.append(line);
  return svg;
}
/** Un seul livret : il se télécharge tout de suite. Plusieurs : on choisit. */
async function getManual(set) {
  const { booklets } = await api("GET", "manuals?" + params({ num: set.set_num }));
  if (booklets.length === 1) {
    const a = h("a", { href: manualLink(set, 0), download: "", hidden: true });
    document.body.append(a);
    a.click();
    a.remove();
    toast(`Téléchargement de la notice (${weight(booklets[0].size) || "PDF"})`);
    return;
  }
  closeSheet();
  showSheet(booklets.length ? [h("h1", {}, "Notice en plusieurs livrets"), h("p", { class: "muted" }, `${shortNum(set.set_num)} · ${set.name}`),
    ...booklets.map((b, i) => h("a", { class: "btn plain booklet", href: manualLink(set, i), download: "", onclick: () => toast("Téléchargement de la notice") },
      icon("M12 4v11M7 10.500l5 5 5-5M5 20h14"), h("span", {}, b.title || `Livret ${i + 1}`), h("span", { class: "muted small num" }, weight(b.size))))]
    : [h("h1", {}, "Pas de notice en ligne"), h("p", {}, `LEGO ne propose pas de PDF pour le set ${shortNum(set.set_num)}. C'est fréquent pour les sets anciens.`)]);
}
function profileChips(current, pick, allLabel) {
  const bar = h("div", { class: "chips", role: "group", "aria-label": "Profil" });
  const draw = (cur) => bar.replaceChildren(...[{ id: "", name: allLabel, color: "#5A6675" }, ...app.profiles].map((p) =>
    brick(p.name, p.color, { "aria-pressed": String(String(p.id) === cur), onclick: () => { draw(String(p.id)); pick(String(p.id)); } })));
  draw(current);
  return bar;
}
/** Thèmes présents dans l'inventaire. */
async function themeSelect(current, pick) {
  const themes = (await api("GET", "themes")).themes.filter((t) => t.owned);
  return h("select", { "aria-label": "Thème", onchange: (e) => pick(e.target.value) },
    h("option", { value: "" }, "Tous les thèmes"),
    themes.map((t) => h("option", { value: t.id, selected: String(t.id) === current }, `${t.name} (${t.owned})`)));
}
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
const savedProfile = () => (profileOf(Number(memo.get("profile"))) ? memo.get("profile") : "");

/* ---------- fiche d'un set ---------- */
function showSheet(content, onclose) {
  const close = h("button", { type: "button", class: "close", "aria-label": "Fermer", onclick: () => sheet.close() }, "✕");
  sheet.replaceChildren(h("div", { class: "in" }, close, content));
  onSheetClose = onclose || null;
  if (!sheet.open) sheet.showModal();
  sheet.scrollTop = 0;
}
/** Ferme tout de suite, sans attendre l'évènement « close », pour enchaîner sur une autre fiche. */
function closeSheet() {
  const fn = onSheetClose;
  onSheetClose = null;
  if (sheet.open) sheet.close();
  if (fn) fn();
}
sheet.addEventListener("close", () => { const fn = onSheetClose; onSheetClose = null; if (fn) fn(); });
sheet.addEventListener("click", (e) => { if (e.target === sheet) sheet.close(); });

/** `scan` : {code, after} du scan en cours ; le code est mémorisé avec l'ajout. */
function openSet(set, scan, onchange) {
  let changed = false, saving = Promise.resolve();
  const owners = h("div", { class: "stack" }), owned = h("strong", { role: "status" });
  const save = (profile, change, message) => saving = attempt(async () => {
    set = await api("PUT", "items", { profile_id: profile.id, set_num: set.set_num, code: scan ? scan.code : undefined, ...change });
    changed = true;
    if (message) toast(message);
    draw();
  });
  function draw() {
    const total = set.owners.reduce((n, o) => n + o.quantity, 0);
    owned.textContent = total ? `Dans l'inventaire : ${plural(total, "exemplaire", "exemplaires")}.` : "Personne ne possède encore ce set.";
    owners.replaceChildren(...app.profiles.map((p) => {
      const own = set.owners.find((o) => o.profile_id === p.id);
      const name = brick(own ? p.name : `Ajouter chez ${p.name}`, p.color, {
        onclick: () => save(p, { delta: 1 }, own ? `Un exemplaire de plus chez ${p.name}` : `Ajouté chez ${p.name}`),
      });
      if (!own) return h("div", { class: "owner" }, name);
      const less = own.quantity > 1 ? "Retirer un exemplaire" : "Retirer de l'inventaire";
      return h("div", {}, h("div", { class: "owner" }, name, h("div", { class: "step" },
        h("button", { type: "button", "aria-label": `${less} de ${p.name}`, onclick: () => save(p, { delta: -1 }, own.quantity > 1 ? "" : `Retiré de chez ${p.name}`) }, "−"),
        h("output", { class: "num" }, String(own.quantity)),
        h("button", { type: "button", "aria-label": `Ajouter un exemplaire à ${p.name}`, onclick: () => save(p, { delta: 1 }) }, "+"))),
      h("details", { class: "small" }, h("summary", {}, own.state || own.note ? [STATES[own.state], own.note].filter(Boolean).join(" · ") : "Préciser l'état ou une note"),
        h("div", { class: "stack" },
          h("label", {}, "État", h("select", { onchange: (e) => save(p, { state: e.target.value }, "État enregistré") },
            Object.entries(STATES).map(([k, v]) => h("option", { value: k, selected: k === own.state }, v)))),
          h("label", {}, "Note", h("textarea", { rows: 2, maxlength: 500, value: own.note, onchange: (e) => save(p, { note: e.target.value }, "Note enregistrée") })))));
    }));
  }
  draw();
  const plain = shortNum(set.set_num);
  showSheet([picture(set),
    h("div", {}, h("p", { class: "muted small num" }, [plain, set.year, set.theme].filter(Boolean).join(" · ")), h("h1", {}, set.name),
      set.num_parts ? h("p", { class: "muted" }, plural(set.num_parts, "pièce", "pièces")) : null),
    owned,
    app.profiles.length ? owners : h("a", { class: "btn", href: "#/reglages", onclick: () => sheet.close() }, "Créer un premier profil"),
    set.custom ? null : h("p", { class: "row small" },
      manualButton(set), partsButton(set),
      h("a", { href: `https://rebrickable.com/sets/${encodeURIComponent(set.set_num)}/`, target: "_blank", rel: "noopener" }, "Fiche Rebrickable")),
  ].filter(Boolean), async () => {
    await saving;       // fermée aussitôt après un ajout
    if (changed) { await attempt(refresh); const next = onchange || (scan && scan.after); if (next) next(); }
  });
}

/* ---------- inventaire ---------- */
function catalogNotice() {
  const c = app.catalog;
  if (c.count) return null;
  return h("div", { class: "panel warn stack" },
    h("p", {}, c.running ? "Le catalogue LEGO se télécharge. Il sera prêt dans une minute environ."
      : c.error || "Le catalogue LEGO n'est pas encore téléchargé."),
    c.running ? null : h("button", { class: "btn", onclick: () => attempt(async () => { await api("POST", "sources/scan", { source: "rebrickable" }); await refresh(); route(); }) }, "Télécharger le catalogue"));
}
async function viewInventory(id) {
  const f = { profile: savedProfile(), q: "", theme: "", sort: memo.get("sort") || "recent" };
  const stats = h("div", { class: "stats num" }), list = h("div");
  let latest = 0;
  async function load() {
    const turn = ++latest;
    await attempt(async () => {
      const { sets } = await api("GET", "inventory?" + params(f));
      if (id !== view || turn !== latest) return;
      const who = f.profile ? profileOf(Number(f.profile)) : app.total;
      stats.replaceChildren(...[[who.sets, "set différent", "sets différents"], [who.boxes, "exemplaire", "exemplaires"], [who.parts, "pièce", "pièces"]]
        .map(([n, one, many]) => h("div", {}, h("b", {}, nf.format(n)), h("span", { class: "muted small" }, n > 1 ? many : one))));
      const filtered = f.q || f.theme;
      list.replaceChildren(sets.length ? h("div", { class: "grid" }, sets.map((s) => setCard(s, load, true)))
        : h("div", { class: "panel empty" }, h("h2", {}, filtered ? "Aucun set ne correspond à ce filtre" : "Aucun set ici pour l'instant"),
          filtered ? null : h("a", { class: "btn", href: "#/scanner" }, "Scanner une première boîte"), filtered ? null : h("a", { class: "btn plain", href: "#/sets" }, "Parcourir les sets LEGO")));
    });
  }
  const themes = await themeSelect("", (v) => { f.theme = v; load(); });
  if (id !== view) return;
  main.replaceChildren(...[h("div", { class: "head" }, h("h1", {}, "Mes sets LEGO"), h("button", { class: "btn", onclick: addSheet }, "Ajouter un set")), catalogNotice(),
    profileChips(f.profile, (p) => { f.profile = p; memo.set("profile", p); load(); }, "Tout le monde"), stats,
    h("div", { class: "row" }, h("input", { class: "grow", type: "search", placeholder: "Nom ou numéro", "aria-label": "Chercher dans l'inventaire", oninput: debounce((e) => { f.q = e.target.value.trim(); load(); }, 250) }),
      themes, h("select", { "aria-label": "Tri", onchange: (e) => { f.sort = e.target.value; memo.set("sort", f.sort); load(); } },
        [["recent", "Ajouts récents"], ["number", "Numéro"], ["name", "Nom"], ["year", "Année"], ["parts", "Nombre de pièces"]]
          .map(([k, v]) => h("option", { value: k, selected: k === f.sort }, v)))), list].filter(Boolean));
  await load();
}

/* ---------- pièces d'un set ---------- */
const partPhoto = (path) => photo(path && "https://cdn.rebrickable.com/media/" + path, "part-image?" + params({ path }));
const plainText = (s) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const shop = (code) => "https://www.bricklink.com/v2/search.page?q=" + encodeURIComponent(code);
const away = { target: "_blank", rel: "noopener noreferrer" };
const sum = (list) => list.reduce((n, p) => n + p.quantity, 0);
async function viewParts(id, num) {
  const r = await api("GET", "parts?" + params({ num }));
  if (id !== view) return;
  const f = { q: "", color: "", sort: memo.get("partsort") || "color" };
  const title = h("div", {}, h("p", { class: "muted small num" }, shortNum(r.num) + (r.num_parts ? ` · ${plural(r.num_parts, "pièce", "pièces")}` : "")), h("h1", {}, r.name));
  const back = h("div", {}, h("button", { type: "button", class: "btn plain", onclick: () => { if (moved) history.back(); else location.hash = "#/inventaire"; } }, "Retour"));
  if (!r.parts.length && !r.figs.length && !r.subsets.length) {
    const waiting = !r.ready && (r.running || !r.error);
    main.replaceChildren(back, title, h("div", { class: "panel empty" }, h("p", {}, waiting ? "Les listes de pièces se copient sur le NAS. Elles seront prêtes dans une minute ou deux."
      : r.ready ? "Rebrickable n'a pas la liste des pièces de ce set." : r.error),
    waiting || r.ready ? null : h("button", { class: "btn", onclick: () => attempt(async () => { await api("POST", "sources/scan", { source: "pieces" }); route(); }) }, "Réessayer")));
    if (waiting) setTimeout(() => { if (id === view) attempt(() => viewParts(id, num)); }, 4000);
    return;
  }
  const tile = (p) => h("div", { class: "part" }, partPhoto(p.img), h("div", { class: "txt" }, h("b", { class: "num" }, `×${nf.format(p.quantity)}`),
    p.color ? h("span", { class: "tone small" }, h("i", { style: { background: "#" + p.rgb } }), p.color) : null,
    h("span", { class: "small" }, p.name),
    h("a", { class: "small muted num", href: shop(p.num), title: "Chercher ce numéro sur BrickLink", ...away }, p.num),
    h("a", { class: "small buy", href: shop(p.shop), "aria-label": `Acheter sur BrickLink : ${p.name}, ${p.color}`, ...away }, "Acheter sur BrickLink")));
  const inner = (x, hash, below) => h("a", { class: "part", href: hash }, x.img == null ? null : partPhoto(x.img),
    h("div", { class: "txt" }, h("b", { class: "num" }, `×${nf.format(x.quantity)}`), h("span", { class: "small" }, x.name), h("span", { class: "small muted num" }, below)));
  const block = (name, count, tiles) => (tiles.length ? [h("h2", {}, name, " ", h("span", { class: "muted num" }, nf.format(count))), h("div", { class: "grid parts" }, tiles)] : []);
  const list = h("div", { class: "stack" });
  const colors = new Map();
  for (const p of r.parts) if (!p.spare) colors.set(p.color, (colors.get(p.color) || 0) + p.quantity);
  const order = [...colors].sort((a, b) => b[1] - a[1]).map(([c]) => c);
  function draw() {
    const words = plainText(f.q).split(/\s+/).filter(Boolean);
    const match = (p) => words.every((w) => plainText(`${p.name} ${p.num} ${p.color || ""}`).includes(w));
    const rank = (c) => (order.includes(c) ? order.indexOf(c) : order.length);
    const parts = r.parts.filter((p) => (!f.color || p.color === f.color) && match(p))
      .sort((a, b) => (f.sort === "color" && rank(a.color) - rank(b.color)) || (f.sort === "name" && a.name.localeCompare(b.name)) || b.quantity - a.quantity || a.name.localeCompare(b.name));
    const pieces = parts.filter((p) => !p.spare), spare = parts.filter((p) => p.spare), figs = f.color ? [] : r.figs.filter(match), subsets = f.color ? [] : r.subsets.filter(match);
    const blocks = [...block("Sets inclus", sum(subsets), subsets.map((s) => inner(s, "#/pieces/" + s.num, shortNum(s.num)))),
      ...block("Figurines", sum(figs), figs.map((x) => inner(x, "#/pieces/" + x.num, plural(x.parts, "pièce", "pièces")))),
      ...block("Pièces", sum(pieces), pieces.map(tile)), ...block("Pièces de rechange", sum(spare), spare.map(tile))];
    list.replaceChildren(...(blocks.length ? blocks : [h("div", { class: "panel empty" }, "Aucune pièce ne correspond à ce filtre")]));
  }
  main.replaceChildren(back, title, h("div", { class: "row" },
    h("input", { class: "grow", type: "search", placeholder: "Nom en anglais, numéro ou couleur", "aria-label": "Chercher une pièce", oninput: debounce((e) => { f.q = e.target.value.trim(); draw(); }, 200) }),
    h("select", { "aria-label": "Couleur", onchange: (e) => { f.color = e.target.value; draw(); } }, h("option", { value: "" }, "Toutes les couleurs"),
      order.map((c) => h("option", { value: c }, `${c} (${nf.format(colors.get(c))})`))),
    h("select", { "aria-label": "Tri", onchange: (e) => { f.sort = e.target.value; memo.set("partsort", f.sort); draw(); } },
      [["color", "Par couleur"], ["quantity", "Par quantité"], ["name", "Par nom"]].map(([k, v]) => h("option", { value: k, selected: k === f.sort }, v)))), list);
  draw();
}

/* ---------- sets LEGO ---------- */
const SIDE_THEMES = ["Books", "Bulk Bricks", "Educational and Dacta", "Gear", "LEGO Brand Store", "Other", "Promotional", "Service Packs", "Value Packs"];
const kept = {};        // filtres de chaque thème, retrouvés en revenant d'une fiche de pièces
/** Une carte du catalogue se redessine seule après un ajout : la page garde sa place. */
function catalogCard(set, profile, changed) {
  const redraw = (fresh) => { const next = catalogCard(fresh, profile, changed); card.replaceWith(next); changed(); return next; };
  const card = setCard(set, () => attempt(async () => redraw(await api("GET", "set?" + params({ num: set.set_num })))));
  const foot = h("div", { class: "foot" });
  const add = async (p) => {
    for (const b of foot.children) b.disabled = true;
    const had = set.owners.some((o) => o.profile_id === p.id);
    const fresh = await attempt(() => api("PUT", "items", { profile_id: p.id, set_num: set.set_num, delta: 1 }));
    if (!fresh) return start();
    toast(had ? `Un exemplaire de plus chez ${p.name}` : `${set.name} ajouté chez ${p.name}`);
    await attempt(refresh);
    redraw(fresh).querySelector(".foot button").focus({ preventScroll: true });
  };
  const only = profile || (app.profiles.length === 1 ? app.profiles[0] : null);
  const start = () => foot.replaceChildren(h("button", { type: "button", class: "btn", "aria-label": `Ajouter ${set.name}${only ? " chez " + only.name : ""}`, onclick: () => (only ? add(only) : choose()) }, only ? `Ajouter chez ${only.name}` : "Ajouter"));
  const choose = () => {
    foot.replaceChildren(...app.profiles.map((p) => brick(p.name, p.color, { "aria-label": `Ajouter chez ${p.name}`, onclick: () => add(p) })),
      h("button", { type: "button", class: "btn plain", onclick: start }, "Annuler"));
    foot.firstChild.focus();
  };
  start();
  card.append(foot);
  return card;
}
function themeTiles(themes) {
  const year = new Date().getFullYear();
  const tile = (t) => h("a", { class: "card theme", href: "#/sets/" + t.id }, picture(t), h("span", { class: "txt" }, h("span", { class: "name" }, t.name),
    h("span", { class: "small muted num" }, plural(t.total, "set", "sets") + (t.owned ? `, ${plural(t.owned, "possédé", "possédés")}` : ""))));
  const block = (title, list) => (list.length ? [h("h2", {}, title), h("div", { class: "grid" }, list.map(tile))] : []);
  const side = themes.filter((t) => SIDE_THEMES.includes(t.name)), real = themes.filter((t) => !SIDE_THEMES.includes(t.name));
  const big = (a, b) => b.total - a.total;
  return [...block("Thèmes actuels", real.filter((t) => t.last >= year).sort(big)), ...block("Anciens thèmes", real.filter((t) => t.last < year).sort(big)),
    ...block("Produits dérivés, livres et divers", side.sort(big))];
}
async function viewCatalog(id, place) {
  const { themes } = await api("GET", "themes");
  if (id !== view) return;
  const theme = themes.find((t) => String(t.id) === place), home = !theme && place !== "tous";
  const f = Object.assign({ q: "", year: "", owned: "", sort: "" }, home ? null : kept[place], { profile: savedProfile(), theme: theme ? place : "", page: 0 });
  if (!home) kept[place] = f;
  const list = h("div", { class: "stack" }), grid = h("div", { class: "grid" }), info = h("div", { class: "stack" });
  const more = h("button", { class: "btn plain", hidden: true, onclick: () => { f.page++; load(true); } }, "Afficher la suite");
  let latest = 0;
  const drawInfo = (r) => {
    const share = r.total ? r.owned / r.total * 100 : 0;
    info.replaceChildren(h("p", {}, h("strong", {}, nf.format(r.owned)), ` ${r.owned > 1 ? "possédés" : "possédé"} sur ${plural(r.total, "set", "sets")}`),
      h("div", { class: "bar", "aria-hidden": "true" }, h("i", { style: { width: `${r.owned ? Math.max(share, 1) : 0}%` } })));
  };
  const recount = () => attempt(async () => {
    const turn = latest, r = await api("GET", "catalog?" + params({ ...f, page: 0 }));
    if (id === view && turn === latest) drawInfo(r);
  });
  async function load(append) {
    if (!append) f.page = 0;
    const turn = ++latest;
    if (home && !f.q) return list.replaceChildren(...themeTiles(themes));
    await attempt(async () => {
      const r = await api("GET", "catalog?" + params(f));
      if (id !== view || turn !== latest) return;
      const cards = r.sets.map((s) => catalogCard(s, profileOf(Number(f.profile)), recount));
      if (append) grid.append(...cards); else grid.replaceChildren(...cards);
      more.hidden = !r.more;
      drawInfo(r);
      if (!r.total) info.replaceChildren(h("div", { class: "panel empty" }, h("h2", {}, "Aucun set ne correspond")), ...(f.q ? [h("div", { class: "panel" }, customForm(f.q))] : []));
      if (!list.contains(grid)) list.replaceChildren(info, grid, more);
    });
  }
  const pick = (label, key, options) => h("select", { "aria-label": label, onchange: (e) => { f[key] = e.target.value; load(); } }, options.map(([k, v]) => h("option", { value: k, selected: k === f[key] }, v)));
  const years = theme && theme.last ? Array.from({ length: theme.last - theme.first + 1 }, (_, i) => String(theme.last - i)) : [];
  main.replaceChildren(...[
    home ? null : h("div", {}, h("a", { class: "btn plain", href: "#/sets" }, "Tous les thèmes")),
    h("div", { class: "head" }, h("h1", {}, theme ? theme.name : home ? "Sets LEGO" : "Tous les sets"), home ? h("a", { class: "btn plain", href: "#/sets/tous" }, "Voir tous les sets") : null), catalogNotice(),
    home ? null : profileChips(f.profile, (p) => { f.profile = p; memo.set("profile", p); load(); }, "Tout le monde"),
    h("div", { class: "row" }, h("input", { class: "grow", type: "search", value: f.q, placeholder: theme ? `Chercher dans ${theme.name}` : "Numéro, ou nom en anglais", "aria-label": theme ? `Chercher dans ${theme.name}` : "Chercher un set", oninput: debounce((e) => { f.q = e.target.value.trim(); load(); }, 250) }),
      ...(home ? [] : [years.length > 1 ? pick("Année", "year", [["", "Toutes les années"], ...years.map((y) => [y, y])]) : null,
        pick("Possession", "owned", [["", "Possédés ou non"], ["yes", "Possédés"], ["no", "Manquants"]]),
        pick("Tri", "sort", [["", "Plus récents"], ["oldest", "Plus anciens"], ["name", "Nom"], ["number", "Numéro"], ["parts", "Nombre de pièces"]])].filter(Boolean))), list].filter(Boolean));
  await load();
}
function customForm(query, scan) {
  const num = h("input", { name: "num", required: true, maxlength: 20, value: /^\d+$/.test(query) ? query : "" });
  const name = h("input", { name: "name", required: true, maxlength: 120, value: /^\d+$/.test(query) ? "" : query });
  const parts = h("input", { name: "parts", type: "number", min: 0, max: 100000, inputmode: "numeric" });
  return h("form", { class: "stack", onsubmit: (e) => { e.preventDefault(); attempt(async () => openSet(await api("POST", "sets", { set_num: num.value, name: name.value, num_parts: parts.value || 0 }), scan)); } },
    h("p", {}, "Ce set n'est pas dans le catalogue ? Crée sa fiche à la main."),
    h("label", {}, "Numéro", num), h("label", {}, "Nom", name), h("label", {}, "Nombre de pièces (facultatif)", parts), h("button", { class: "btn" }, "Créer la fiche"));
}

/* ---------- scanner ---------- */
const READER = { formats: ["EAN13", "EAN8", "UPCA", "UPCE", "QRCode", "MicroQRCode", "DataMatrix", "Code128"], tryHarder: true, maxNumberOfSymbols: 1 };
let readerReady;
function prepareReader() {
  readerReady = readerReady || Promise.resolve(ZXingWASM.prepareZXingModule({
    overrides: { locateFile: (path, prefix) => (path.endsWith(".wasm") ? new URL("vendor/zxing_reader.wasm", document.baseURI).href : prefix + path) }, fireImmediately: true,
  })).catch((e) => { readerReady = null; throw e; });
  return readerReady;
}
async function decode(source) {
  try { await prepareReader(); } catch (e) {
    // Selon ses réglages de sécurité, DSM peut bloquer notre lecteur : celui du navigateur prend le relais.
    if (!("BarcodeDetector" in window)) throw e;
    const [hit] = await new BarcodeDetector().detect(source instanceof Blob ? await createImageBitmap(source) : source);
    return hit ? hit.rawValue : "";
  }
  const found = await ZXingWASM.readBarcodes(source, READER);
  const hit = found.find((r) => r.isValid && r.text);
  return hit ? hit.text : "";
}
let direct = "";       // profil qui reçoit directement les scans ("" : demander à chaque fois)
let session = [];      // ajouts directs depuis l'ouverture de l'application
let busy = 0;
let queue = Promise.resolve();
/** Traite les codes l'un après l'autre, même si le lecteur va plus vite que la recherche. */
function identify(code) {
  busy++;
  queue = queue.then(() => attempt(() => identifyNow(code))).finally(() => { busy--; });
  return queue;
}
async function identifyNow(code) {
  if (!app.profiles.length) throw new Error("Crée d'abord un profil.");
  closeSheet();
  toast("Recherche du set…");
  const onScanner = location.hash === "#/scanner";
  const target = onScanner && profileOf(Number(direct));
  const r = await api("POST", "scan", { code });
  $("toast").textContent = "";
  const scan = { code: r.code, after: onScanner ? drawSession : route };
  if (r.sets.length !== 1) return unknownCode(r, scan);
  if (!target || !r.sure) return openSet(r.sets[0], scan);
  const already = r.sets[0].owners.some((o) => o.profile_id === target.id);
  const set = await api("PUT", "items", { profile_id: target.id, set_num: r.sets[0].set_num, code: r.code, delta: 1 });
  session.unshift({ set, profile: target.id });
  drawSession();
  toast(already ? `${set.name} : un exemplaire de plus chez ${target.name}` : `${set.name} ajouté chez ${target.name}`);
  await refresh();
}
function drawSession() {
  const box = $("session");
  if (!box) return;
  box.hidden = !session.length;
  box.replaceChildren(h("h2", {}, `Ajoutés à la suite (${session.length})`), ...session.slice(0, 50).map((entry) => {
    const p = profileOf(entry.profile);
    return h("div", { class: "row line" }, h("div", { class: "grow" }, hitList([entry.set], null)),
      p ? h("span", { class: "tag", style: tint(p.color) }, p.name) : null,
      h("button", { class: "btn plain", onclick: () => attempt(async () => {
        await api("PUT", "items", { profile_id: entry.profile, set_num: entry.set.set_num, delta: -1 });
        session = session.filter((x) => x !== entry);
        drawSession(); toast("Ajout annulé"); await refresh();
      }) }, "Annuler"));
  }));
}

/* Lecteur de codes USB ou Bluetooth : il « tape » le code comme un clavier très rapide.
   On lit la touche physique (event.code) plutôt que le caractère : un lecteur réglé en QWERTY
   sur un ordinateur en AZERTY écrit « à&é » au lieu de « 012 », mais les touches sont les bonnes. */
const US_KEYS = { Minus: "-_", Equal: "=+", Slash: "/?", Period: ".>", Semicolon: ";:", Comma: ",<", Quote: "'\"", BracketLeft: "[{", BracketRight: "]}", Backslash: "\\|", Backquote: "`~", Space: "  " };
const US_SHIFT = ")!@#$%^&*(";
function usChar(e) {
  const c = e.code || "";
  let m = c.match(/^(?:Digit|Numpad)(\d)$/);
  if (m) return e.shiftKey && c.startsWith("Digit") ? US_SHIFT[m[1]] : m[1];
  m = c.match(/^Key([A-Z])$/);
  if (m) return e.shiftKey !== e.getModifierState("CapsLock") ? m[1] : m[1].toLowerCase();
  return US_KEYS[c] ? US_KEYS[c][e.shiftKey ? 1 : 0] : e.key;
}
function typedCode(keys) {
  if (keys.every((k) => /^(Digit|Numpad)\d$/.test(k.code))) return keys.map((k) => k.code.slice(-1)).join("");
  const asTyped = keys.map((k) => k.key).join("");
  return /^\d+$/.test(asTyped) || /:\/\//.test(asTyped) ? asTyped : keys.map((k) => k.us).join("");
}
let burst = null, burstDone = -1e9;
let readerTest = null;      // onglet « Lecteur » ouvert : le code lu y est montré, sans rien ajouter
const readerOn = () => memo.get("reader") !== "off";     // propre à chaque appareil, comme le lecteur
function endBurst() {
  const b = burst;
  burst = null;
  if (!b) return false;
  clearTimeout(b.timer);
  const mean = (b.last - b.first) / Math.max(1, b.keys.length - 1);
  // Dans un champ, seule la vitesse distingue le lecteur d'une personne.
  if (b.keys.length < 6 || mean > (b.field && !readerTest ? 45 : 130)) return false;
  burstDone = performance.now();
  if (b.field) { b.field.value = b.before; b.field.dispatchEvent(new Event("input")); }
  if (readerTest) readerTest(typedCode(b.keys));
  else identify(typedCode(b.keys));
  return true;
}
addEventListener("keydown", (e) => {
  if ($("nav").hidden || (!readerOn() && !readerTest) || e.ctrlKey && !e.altKey || e.metaKey) return;
  if (e.key === "Enter" || e.key === "Tab") {
    // Sans ce blocage, « Entrée » activerait le bouton resté sélectionné.
    if (endBurst() || performance.now() - burstDone < 700) { e.preventDefault(); e.stopPropagation(); }
    return;
  }
  if (e.key.length !== 1 || e.repeat || (e.key === " " && !burst)) return;
  if (burst && e.timeStamp - burst.last > 250) endBurst();
  if (!burst) {
    const el = document.activeElement;
    const field = el && /^(INPUT|TEXTAREA)$/.test(el.tagName) && !/^(file|color)$/.test(el.type) ? el : null;
    burst = { keys: [], first: e.timeStamp, field, before: field && field.value };
  }
  burst.keys.push({ key: e.key, code: e.code || "", us: usChar(e) });
  burst.last = e.timeStamp;
  clearTimeout(burst.timer);
  burst.timer = setTimeout(endBurst, 500);            // lecteur réglé sans « Entrée » finale
  if (!burst.field && "/' ".includes(e.key)) e.preventDefault();   // recherche rapide de Firefox, défilement
}, true);

async function viewScanner(id) {
  const box = h("div", { class: "cam" });
  const number = h("input", { class: "grow", required: true, placeholder: "Numéro ou nom du set", "aria-label": "Numéro ou nom du set", autocomplete: "off" });
  const photo = h("input", { type: "file", accept: "image/*", capture: "environment", "aria-label": "Photographier le code", onchange: (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (file) attempt(async () => {
      toast("Lecture de la photo…");
      const code = await decode(file).catch(() => { throw new Error("Cette photo n'a pas pu être lue."); });
      if (!code) throw new Error("Aucun code lisible. Rapproche-toi, code bien net et à plat.");
      identify(code);
    });
  } });
  const bar = h("div", { class: "chips", role: "group", "aria-label": "Ajouter les scans chez" });
  const drawBar = () => bar.replaceChildren(...[{ id: "", name: "Choisir à chaque scan", color: "#5A6675" }, ...app.profiles].map((p) =>
    brick(p.name, p.color, { "aria-pressed": String(String(p.id) === direct), onclick: () => { direct = String(p.id); drawBar(); } })));
  if (!profileOf(Number(direct))) direct = "";
  drawBar();
  main.replaceChildren(h("h1", {}, "Scanner une boîte"), ...[catalogNotice()].filter(Boolean),
    h("p", { class: "muted" }, "À qui sont les boîtes ? Choisis un nom pour ajouter chaque scan directement."), bar,
    h("section", { id: "session", class: "panel stack", hidden: true }), box,
    h("p", { class: "small muted", style: { "text-align": "center" } }, readerOn() ? "Un lecteur USB ou Bluetooth marche aussi : scanne, sans rien toucher à l'écran. " : "Le lecteur de codes-barres est désactivé sur cet appareil. ",
      h("a", { href: "#/reglages/lecteur" }, readerOn() ? "Essayer le lecteur" : "L'activer")),
    h("div", { class: "row", style: { "justify-content": "center" } }, h("label", { class: "btn plain file" }, "Prendre le code en photo", photo)),
    h("form", { class: "panel stack", onsubmit: (e) => { e.preventDefault(); attempt(() => findSet(number.value.trim(), null)); } },
      h("h2", {}, "Sans code-barres"), h("div", { class: "row" }, number, h("button", { class: "btn" }, "Chercher"))));
  drawSession();

  if (!window.isSecureContext || !navigator.mediaDevices) {
    const link = app.https_port && location.protocol === "http:" && !/quickconnect\./.test(location.hostname) ? `https://${location.hostname}:${app.https_port}/#/scanner` : "";
    box.append(h("div", { class: "msg" }, h("p", {}, "Le navigateur n'autorise la caméra en direct que sur une adresse sécurisée."),
      link ? h("a", { class: "btn", href: link }, "Ouvrir la version sécurisée") : null,
      h("p", { class: "small" }, link ? "Un avertissement s'affiche la première fois : choisis « Avancé », puis continue. Sinon, prends le code en photo." : "Prends plutôt le code en photo.")));
    return;
  }
  const video = h("video", { playsinline: true, muted: true, autoplay: true });
  video.muted = true;
  box.append(h("div", { class: "msg" }, "Ouverture de la caméra…"));
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: "environment", width: { ideal: 1920 }, height: { ideal: 1080 } } });
  } catch (e) {
    if (id === view) box.replaceChildren(h("div", { class: "msg" }, h("p", {}, e.name === "NotAllowedError" ? "L'accès à la caméra est refusé. Autorise-le dans les réglages du navigateur, ou prends le code en photo." : "Aucune caméra disponible. Prends le code en photo ou tape le numéro.")));
    return;
  }
  const stop = () => stream.getTracks().forEach((t) => t.stop());
  if (id !== view) { stop(); return; }
  stopCamera = stop;
  video.srcObject = stream;
  await video.play().catch(() => {});
  const track = stream.getVideoTracks()[0];
  const can = track.getCapabilities ? track.getCapabilities() : {};
  if (can.focusMode && can.focusMode.includes("continuous")) track.applyConstraints({ advanced: [{ focusMode: "continuous" }] }).catch(() => {});
  let lit = false;
  box.replaceChildren(...[video, h("div", { class: "aim" }), h("p", { class: "hint" }, "Place le code-barres ou le QR code dans le cadre"),
    can.torch ? h("button", { class: "btn torch", onclick: () => { lit = !lit; track.applyConstraints({ advanced: [{ torch: lit }] }).catch(() => {}); } }, "Lampe") : null].filter(Boolean));
  const canvas = document.createElement("canvas"), ctx = canvas.getContext("2d", { willReadFrequently: true });
  let failed = false, lastCode = "", lastSeen = 0;  // un code laissé devant la caméra ne compte qu'une fois
  while (id === view) {
    if (!busy && !sheet.open && !document.hidden && video.videoWidth) {
      const scale = Math.min(1, 1280 / Math.max(video.videoWidth, video.videoHeight));
      canvas.width = Math.round(video.videoWidth * scale); canvas.height = Math.round(video.videoHeight * scale);
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
      let code = "";
      try { code = await decode(ctx.getImageData(0, 0, canvas.width, canvas.height)); } catch { if (!failed) { failed = true; toast("Le lecteur de codes n'a pas pu démarrer."); } }
      if (code && code === lastCode && Date.now() - lastSeen < 4000) { lastSeen = Date.now(); code = ""; }
      if (code && id === view && !busy) { if (navigator.vibrate) navigator.vibrate(60); await identify(code); lastCode = code; lastSeen = Date.now(); }
    }
    await new Promise((r) => setTimeout(r, 140));
  }
}
function hitList(sets, scan) {
  return sets.map((s) => h("button", { type: "button", class: "hit", onclick: () => openSet(s, scan) }, picture(s),
    h("span", {}, h("span", { class: "small muted num" }, [shortNum(s.set_num), s.year].filter(Boolean).join(" · ")), h("br"), s.name)));
}
function unknownCode(r, scan) {
  const input = h("input", { class: "grow", required: true, "aria-label": "Numéro ou nom du set", placeholder: "Ex. 75192", autocomplete: "off" });
  showSheet([h("h1", {}, r.sets.length ? "Quel est ce set ?" : "Code inconnu"),
    h("p", {}, r.sets.length ? "Plusieurs sets correspondent à ce code. Choisis le bon, il sera retenu pour la prochaine fois."
      : r.limited ? "La base de codes-barres a atteint sa limite gratuite. Rescanne dans quelques minutes, ou tape le numéro imprimé sur la boîte : le code sera retenu."
      : "Aucune base ne relie ce code à un set. Tape le numéro imprimé sur la boîte : le code sera retenu pour la prochaine fois."),
    ...hitList(r.sets, scan),
    h("form", { class: "row", onsubmit: (e) => { e.preventDefault(); attempt(() => findSet(input.value.trim(), scan)); } }, input, h("button", { class: "btn" }, "Chercher")),
    h("p", { class: "small muted num", style: { "overflow-wrap": "anywhere" } }, "Code lu : " + r.code)]);
}
async function findSet(q, scan) {
  if (!q) return;
  const r = await api("GET", "catalog?" + params({ q }));
  const exact = r.sets.find((s) => s.set_num === q || s.set_num === q + "-1");
  if (exact) return openSet(exact, scan);
  if (r.sets.length === 1) return openSet(r.sets[0], scan);
  showSheet([h("h1", {}, r.sets.length ? "Choisis le set" : "Aucun set trouvé"), ...hitList(r.sets.slice(0, 20), scan), r.sets.length ? null : customForm(q, scan)].filter(Boolean));
}

/** Ajout à la main : le set apparaît pendant la frappe, puis on choisit à qui il est. */
function addSheet() {
  const scan = { after: route };
  const found = h("div", { class: "stack" });
  let latest = 0;
  const look = async () => {
    const q = input.value.trim(), turn = ++latest;
    if (q.length < 3) return found.replaceChildren();
    const { sets } = await api("GET", "catalog?" + params({ q }));
    if (turn === latest) found.replaceChildren(...(sets.length ? hitList(sets.slice(0, 6), scan) : [customForm(q, scan)]));
  };
  const input = h("input", { type: "search", required: true, placeholder: "Ex. 75192", autocomplete: "off", enterkeyhint: "search", oninput: debounce(() => attempt(look), 250) });
  showSheet([h("h1", {}, "Ajouter un set"),
    h("form", { class: "stack", onsubmit: (e) => { e.preventDefault(); latest++; attempt(() => findSet(input.value.trim(), scan)); } },
      h("label", {}, "Numéro imprimé sur la boîte, ou nom en anglais", input), h("button", { class: "btn" }, "Chercher")), found]);
  input.focus();
}

/* ---------- réglages ---------- */
function profileForm(profile) {
  const used = app.profiles.map((p) => p.color.toUpperCase());
  const name = h("input", { required: true, maxlength: 30, value: profile ? profile.name : "", autocomplete: "off" });
  const color = h("input", { type: "color", value: profile ? profile.color : COLORS.find((c) => !used.includes(c)) || COLORS[0] });
  return h("form", { class: "row", style: { "align-items": "end" }, onsubmit: (e) => {
    e.preventDefault();
    attempt(async () => {
      await api(profile ? "PUT" : "POST", profile ? `profiles/${profile.id}` : "profiles", { name: name.value, color: color.value });
      if (sheet.open) sheet.close();
      await refresh(); route(); toast(profile ? "Profil enregistré" : "Profil créé");
    });
  } }, h("label", { class: "grow" }, "Nom", name), h("label", {}, "Couleur", color), h("button", { class: "btn" }, profile ? "Enregistrer" : "Créer le profil"));
}
function editProfile(p) {
  const confirm = h("div", { class: "stack", hidden: true }, h("p", {}, `Le profil et ses ${plural(p.sets, "set", "sets")} seront effacés. Cette action est définitive.`),
    h("button", { class: "btn danger", onclick: () => attempt(async () => { await api("DELETE", `profiles/${p.id}`); sheet.close(); await refresh(); route(); toast("Profil supprimé"); }) }, "Supprimer définitivement"));
  showSheet([h("h1", {}, p.name), profileForm(p), h("button", { class: "btn plain", onclick: (e) => { e.target.hidden = true; confirm.hidden = false; } }, "Supprimer ce profil"), confirm]);
}
const TABS = { profils: ["Profils", tabProfiles], lecteur: ["Lecteur", tabReader], bases: ["Bases LEGO", tabSources], application: ["Mise à jour", tabUpdate], sauvegarde: ["Sauvegarde et accès", tabBackup] };
async function viewSettings(id, tab) {
  if (!TABS[tab] || !app.profiles.length) tab = "profils";
  const body = h("div", { class: "stack" });
  main.replaceChildren(h("h1", {}, app.profiles.length ? "Réglages" : "Bienvenue"), ...(app.profiles.length
    ? [h("nav", { class: "tabs", "aria-label": "Réglages" }, Object.entries(TABS).map(([k, [label]]) =>
      h("a", { href: "#/reglages/" + k, "aria-current": k === tab ? "page" : null }, label + (k === "application" && app.update ? " •" : ""))))] : []), body);
  const current = main.querySelector(".tabs [aria-current]");
  if (current) current.scrollIntoView({ block: "nearest", inline: "center" });
  await TABS[tab][1](id, body);
}
async function tabProfiles(id, body) {
  body.replaceChildren(h("section", { class: "panel stack" },
    app.profiles.length ? app.profiles.map((p) => h("div", { class: "owner" }, brick(p.name, p.color, { onclick: () => editProfile(p), "aria-label": `Modifier ${p.name}` }), h("span", { class: "muted small num" }, plural(p.sets, "set", "sets"))))
      : h("p", {}, "Crée un profil par personne. Chacun aura son propre inventaire."),
    app.profiles.length ? h("p", { class: "small muted" }, "Touche un nom pour le renommer, changer sa couleur ou le supprimer.") : null),
  h("section", { class: "panel stack" }, h("h2", {}, app.profiles.length ? "Nouveau profil" : "Premier profil"), profileForm()));
}
async function tabReader(id, body) {
  const result = h("p", { role: "status" });
  const field = h("input", { autocomplete: "off", autocapitalize: "off", spellcheck: "false", placeholder: "Clique ici, puis scanne une boîte" });
  const on = h("input", { type: "checkbox", checked: readerOn(), onchange: () => { memo.set("reader", on.checked ? "on" : "off"); toast(on.checked ? "Lecteur activé" : "Lecteur désactivé"); } });
  readerTest = (code) => attempt(async () => {
    result.textContent = `Le lecteur fonctionne. Code lu : ${code}. Recherche du set…`;
    const r = await api("POST", "scan", { code });
    if (id !== view) return;
    const [first] = r.sets;
    result.textContent = `Le lecteur fonctionne. Code lu : ${code}. ` + (r.sets.length === 1 ? `C'est le set ${shortNum(first.set_num)}, ${first.name}.`
      : r.sets.length ? "Plusieurs sets correspondent." : "Ce code n'est pas encore associé à un set.");
  });
  body.replaceChildren(h("section", { class: "panel stack" }, h("h2", {}, "Lecteur de codes-barres"),
    h("label", { class: "check" }, on, h("span", {}, "J'utilise un lecteur de codes-barres")),
    h("p", { class: "small muted" }, "Scanne depuis n'importe quelle page, sans rien ouvrir : la fiche du set s'affiche. Dans Scanner, choisis d'abord un nom pour que chaque scan s'ajoute directement. Ce choix vaut pour cet appareil.")),
  h("section", { class: "panel stack" }, h("h2", {}, "Essayer le lecteur"),
    h("label", {}, "Rien n'est ajouté à l'inventaire pendant l'essai", field), result,
    h("p", { class: "small muted" }, "Le lecteur se connecte à l'appareil où cette page est ouverte, en USB ou en Bluetooth, et doit écrire comme un clavier. Les réglages d'usine du BCST-42 conviennent, même avec un clavier AZERTY. Si rien ne s'affiche, clique dans la page puis scanne à nouveau.")));
}
async function tabSources(id, body) {
  const s = await api("GET", "sources");
  if (id !== view) return;
  const c = s.catalog, scanning = c.running || s.pieces.running || Boolean(s.running);
  const scan = (source) => attempt(async () => { await api("POST", "sources/scan", { source }); await tabSources(id, body); });
  const card = (name, role, running, count, at, error, ...more) => h("section", { class: "panel stack" },
    h("div", { class: "head" }, h("h2", {}, name), h("span", { class: "state num" }, running ? "Scan en cours…" : count)),
    h("p", { class: "small muted" }, role), at ? h("p", { class: "small" }, `Dernière lecture : ${dateOf(at)}`) : null,
    error ? h("p", { class: "err" }, error) : null, ...more);
  const button = (source) => h("div", {}, h("button", { class: "btn plain", disabled: scanning, onclick: () => scan(source) }, "Scanner cette base"));
  const key = h("input", { required: true, maxlength: 100, autocomplete: "off", spellcheck: "false" });
  const saveKey = (value, message) => attempt(async () => { await api("PUT", "sources/brickset-key", { key: value }); toast(message); await tabSources(id, body); });
  const b = s.sources.brickset, o = s.sources.opf, codes = (n) => plural(n, "code-barres", "codes-barres");
  body.replaceChildren(
    h("div", { class: "head" }, h("p", { class: "muted" }, "Lecture automatique chaque semaine."),
      h("button", { class: "btn", disabled: scanning, onclick: () => scan("all") }, scanning ? "Scan en cours…" : "Scanner toutes les bases")),
    card("Rebrickable", "Tous les sets : numéro, nom, thème, année, pièces et photo. LEGO ne publie pas de base ouverte, celle-ci est tenue par des passionnés.",
      c.running, plural(c.count, "set", "sets"), c.updated_at, c.error, button("rebrickable")),
    card("Pièces des sets", "Liste des pièces de chaque set, avec couleur, quantité et photo. Elle vient aussi de Rebrickable et occupe environ 30 Mo sur le NAS.",
      s.pieces.running, plural(s.pieces.count, "set", "sets"), s.pieces.updated_at, s.pieces.error, button("pieces")),
    card("Brickset", "Codes-barres des boîtes, copiés sur le NAS pour reconnaître les scans. Il faut une clé gratuite.",
      s.running === "brickset", s.brickset_key ? codes(b.count) : "Clé à ajouter", b.at, b.error,
      s.brickset_key ? h("div", { class: "row" }, button("brickset"), h("button", { class: "btn plain", onclick: () => saveKey("", "Clé retirée") }, "Retirer la clé"))
        : h("form", { class: "row", style: { "align-items": "end" }, onsubmit: (e) => { e.preventDefault(); saveKey(key.value.trim(), "Clé acceptée, le scan commence"); } },
          h("label", { class: "grow" }, "Clé Brickset", key), h("button", { class: "btn plain" }, "Enregistrer")),
      s.brickset_key ? null : h("a", { class: "small", href: "https://brickset.com/tools/webservices/requestkey", target: "_blank", rel: "noopener" }, "Demander une clé sur Brickset")),
    card("Open Products Facts", "Petite base collaborative de codes-barres.", s.running === "opf", codes(o.count), o.at, o.error, button("opf")),
    card("UPCitemdb", "Interrogée en ligne quand un code scanné n'est dans aucune autre base. Le nombre de recherches gratuites par jour est limité.",
      false, "En ligne", 0, s.upc.error),
    card("Tes associations", "Codes reliés à un set quand tu l'as ajouté. Ils passent avant les autres bases.", false, codes(s.mine), 0, ""));
  if (scanning) setTimeout(() => {
    if (id === view && !(document.activeElement === key && key.value)) attempt(async () => { await refresh(); if (id === view) await tabSources(id, body); });
  }, 2500);
}

/* DSM garde longtemps ce que ses sources de paquets ont répondu. Ces appels, faits avec la session DSM de la
   personne, ajoutent notre source si elle manque et la font relire. L'installation se valide dans DSM. */
const FEED = "http://127.0.0.1:8380/paquets";
async function dsm(name, method, version, fields = {}) {
  const body = new URLSearchParams({ api: name, method, version });
  for (const [k, v] of Object.entries(fields)) body.set(k, JSON.stringify(v));
  const res = await (await fetch("/webapi/entry.cgi", { method: "POST", body, headers: { "X-SYNO-TOKEN": synoToken } })).json();
  if (!res.success) throw new Error(`DSM a refusé la demande (${name}, code ${res.error && res.error.code}). Il faut un compte administrateur.`);
  return res.data || {};
}
async function offerUpdate(button, said, latest) {
  button.disabled = true;
  said.textContent = "Le Centre de paquets relit ses sources…";
  try {
    await findToken();
    const feeds = (await dsm("SYNO.Core.Package.Feed", "list", 1)).items || [];
    if (!feeds.some((f) => String(f.feed).replace(/\/+$/, "") === FEED)) {
      await dsm("SYNO.Core.Package.Feed", "add", 1, { list: JSON.stringify({ name: "Inventaire LEGO", feed: FEED }) });
    }
    const answer = await dsm("SYNO.Core.Package.Server", "list", 2, { blforcereload: true, blloadothers: true });
    const mine = (answer.packages || []).find((p) => (p.id || p.package) === "inventaire-lego");
    said.textContent = mine && mine.version === latest
      ? `Le Centre de paquets propose la version ${latest}. Ferme-le, rouvre-le, puis clique sur « Mettre à jour ».`
      : "Le Centre de paquets a relu ses sources. Ferme-le puis rouvre-le pour voir si la mise à jour est proposée.";
  } catch (e) { said.textContent = e.message; }
  button.disabled = false;
}
async function tabUpdate(id, body, force) {
  body.replaceChildren(h("p", { class: "muted" }, "Recherche de la dernière version…"));
  const u = await api("GET", "update" + (force === true ? "?force=1" : ""));
  if (id !== view) return;
  const said = h("p", { role: "status" });
  body.replaceChildren(h("section", { class: "panel stack" },
    h("div", { class: "head" }, h("h2", {}, u.available ? `Version ${u.latest} disponible` : u.error ? "Vérification impossible" : "L'application est à jour"),
      h("span", { class: "state num" }, `Installée : ${u.installed}`)),
    u.error ? h("p", { class: "err" }, u.error) : null,
    u.available && u.changelog ? h("p", {}, u.changelog) : null,
    u.available ? (DSM ? [h("div", {}, h("button", { class: "btn", onclick: (e) => offerUpdate(e.target, said, u.latest) }, "Proposer dans le Centre de paquets")), said]
      : h("p", {}, "Ouvre l'application depuis DSM pour l'installer par le Centre de paquets. Sinon, télécharge le paquet et choisis « Installation manuelle ».")) : null,
    h("div", { class: "row" }, h("button", { class: "btn plain", onclick: () => attempt(() => tabUpdate(id, body, true)) }, "Vérifier maintenant"),
      u.available ? h("a", { class: "btn plain", href: u.link, target: "_blank", rel: "noopener" }, "Télécharger le paquet") : null),
    h("p", { class: "small muted" }, "Les versions viennent de ton dépôt GitHub. Ton inventaire est conservé.")),
  h("p", { class: "small muted" }, "Application personnelle, sans lien avec le groupe LEGO."));
}
async function tabBackup(id, body) {
  const file = h("input", { type: "file", accept: ".csv,text/csv", "aria-label": "Importer un fichier CSV", onchange: (e) => {
    const f = e.target.files[0]; e.target.value = "";
    if (f) attempt(async () => {
      const r = await api("POST", "import", { csv: await f.text() });
      await refresh(); route();
      toast(`${plural(r.imported, "set importé", "sets importés")}` + (r.skipped_count ? `, ${r.skipped_count} ignorés : ${r.skipped.join(", ")}` : ""));
    });
  } });
  const code = h("input", { type: "password", minlength: 6, maxlength: 100, required: true, autocomplete: "new-password" });
  const setCode = (value, message) => attempt(async () => { await api("PUT", "access-code", { code: value }); await refresh(); route(); toast(message); });
  body.replaceChildren(h("section", { class: "panel stack" }, h("h2", {}, "Sauvegarde"), h("p", { class: "muted small" }, "Le fichier CSV s'ouvre dans Excel et peut être réimporté ici."),
    h("div", { class: "row" }, h("a", { class: "btn plain", href: link("export.csv"), download: "inventaire-lego.csv" }, "Exporter l'inventaire"), h("label", { class: "btn plain file" }, "Importer un CSV", file))),
  h("section", { class: "panel stack" }, h("h2", {}, "Code d'accès"),
    h("p", { class: "muted small" }, DSM ? "Ici, la connexion à DSM protège déjà l'inventaire. Le code protège en plus l'adresse directe du NAS sur ton réseau."
      : app.has_code ? "Un code est demandé sur chaque nouvel appareil." : "Sans code, toute personne connectée à ton réseau peut ouvrir l'application par l'adresse directe du NAS."),
    h("form", { class: "row", style: { "align-items": "end" }, onsubmit: (e) => { e.preventDefault(); setCode(code.value, "Code enregistré"); } },
      h("label", { class: "grow" }, app.has_code ? "Nouveau code" : "Code (6 caractères minimum)", code), h("button", { class: "btn plain" }, "Enregistrer")),
    app.has_code ? h("div", {}, h("button", { class: "btn danger", onclick: () => setCode("", "Code retiré") }, "Retirer le code")) : null));
}
function leaveApp() {
  view++;
  readerTest = null;
  if (stopCamera) { stopCamera(); stopCamera = null; }
  onSheetClose = null;
  if (sheet.open) sheet.close();
  $("nav").hidden = $("scan").hidden = $("gear").hidden = true;
}
function showNoSession(reason) {
  leaveApp();
  main.replaceChildren(h("div", { class: "panel empty" }, h("h1", {}, "Connecte-toi à DSM"),
    h("p", {}, "Ouvre DSM, connecte-toi, puis reviens ici."),
    h("div", { class: "row" }, h("a", { class: "btn", href: "/", target: "_top" }, "Ouvrir DSM"), h("button", { class: "btn plain", onclick: start }, "Réessayer")),
    h("p", { class: "small muted" }, reason)));
}
function showLogin() {
  leaveApp();
  const code = h("input", { type: "password", required: true, autocomplete: "current-password" });
  main.replaceChildren(h("form", { class: "panel stack", onsubmit: (e) => { e.preventDefault(); attempt(async () => { await api("POST", "login", { code: code.value }); start(); }); } },
    h("h1", {}, "Code d'accès"), h("label", {}, "Saisis le code de la maison", code), h("button", { class: "btn" }, "Entrer")));
}

/* ---------- navigation ---------- */
const VIEWS = { inventaire: viewInventory, scanner: viewScanner, sets: viewCatalog, reglages: viewSettings, pieces: viewParts };
let moved = false;      // une page de l'application précède celle-ci : « Retour » peut y revenir
function route() {
  const id = ++view;
  readerTest = null;
  if (stopCamera) { stopCamera(); stopCamera = null; }
  let [name, tab] = location.hash.slice(2).split("/");
  if (name === "catalogue") name = "sets";      // adresse des versions 1.0 à 1.4
  if (!VIEWS[name]) name = "inventaire";
  if (!app.profiles.length && name !== "reglages") { name = "reglages"; history.replaceState(null, "", "#/reglages"); }
  for (const a of [...$("nav").children, $("scan"), $("gear")]) a.hash === "#/" + name ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  return attempt(() => VIEWS[name](id, tab));
}
addEventListener("hashchange", () => { moved = true; if (sheet.open) { onSheetClose = null; sheet.close(); } scrollTo(0, 0); route(); });
async function start() {
  try { await refresh(); } catch (e) {
    if (!main.childElementCount) main.replaceChildren(h("div", { class: "panel empty" }, h("p", {}, e.message), h("button", { class: "btn", onclick: start }, "Réessayer")));
    return;
  }
  $("nav").hidden = $("scan").hidden = $("gear").hidden = false;
  main.replaceChildren();
  route();
}
start();

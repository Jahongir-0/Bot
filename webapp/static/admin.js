/* AniCollect V4 — Complete Admin Panel, Express Card Studio & User Panel V2
 * Safe DOM rendering: all dynamic user/DB strings go through textContent only.
 */
(() => {
  "use strict";

  const AI_JSON_PROMPT = [
    "Har bir yuborilgan rasm uchun quyidagi JSON massiv formatida tekshirilgan ma'lumot qaytar (faqat toza JSON, izohsiz):",
    "[",
    '  {',
    '    "character_name": "Personajning aniq nomi",',
    '    "anime_name": "Anime/manga/o\'yin/futbol/mashina nomi",',
    '    "media_type": "Anime | Manga | Manhwa | Manhua | Comic | Cartoon | Movie | TV Series | Game | Football | Car | Other",',
    '    "popularity": "Faqat Football/Car uchun: mashhurligi 1-100 (butun son)",',
    '    "rank": "Basic | Elita | Epic | Legend | Mythic | Divine | Eternal (Football va Car uchun YOZMA)",',
    '    "aliases": "muqobil ismlar, vergul bilan",',
    '    "description": "1-2 qisqa o\'zbekcha gap (tavsif)",',
    '    "i18n": {',
    '      "en": {"character_name":"English name","anime_name":"English title","description":"English description"},',
    '      "ru": {"character_name":"Russian name","anime_name":"Russian title","description":"Russian description"}',
    '    }',
    '  }',
    "]",
    "Talab: Rasmlar ketma-ketligini qat'iy saqla (1-rasm = 1-obyekt, 2-rasm = 2-obyekt).",
    "Barcha nom va tavsiflarni aniqlik uchun tekshir; ishonchsiz ma'lumotni taxmin qilma.",
    "Football va Car uchun rank, narx va ball YOZMA (ularda rank yo'q). Qolgan turlarda rankni rasm sifati, kompozitsiya, mashhurlik va noyoblikka qarab qo'y."
  ].join("\n");

  const MEDIA_TYPES = ["Anime", "Manga", "Manhwa", "Manhua", "Comic", "Cartoon", "Movie", "TV Series", "Game", "Football", "Car", "Other"];
  const RANKLESS = ["football", "car"]; // rank va narxsiz turlar (guruhga tushmaydi)
  const isRankless = m => RANKLESS.includes(String(m || "").toLowerCase());
  const RANK_COLORS = {
    basic: "#8b92ad", elita: "#38a3ff", epic: "#b05cff",
    legend: "#ffb02e", mythic: "#ff4d6d", divine: "#4de8ff", eternal: "#fff3c4", event: "#2ee6a8",
    football: "#3ddc5a", car: "#ff6a2b"
  };

  function rankColor(name) {
    return RANK_COLORS[String(name || "").toLowerCase()] || "#9d6bff";
  }

  function h(tag, attrs, ...children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v === null || v === undefined || v === false) continue;
        if (k === "class") node.className = v;
        else if (k === "style" && typeof v === "string") node.setAttribute("style", v);
        else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
        else if (k === "value") node.value = v;
        else if (k === "checked") node.checked = Boolean(v);
        else if (k === "disabled") node.disabled = Boolean(v);
        else if (k === "hidden") node.hidden = Boolean(v);
        else if (k === "placeholder") node.placeholder = v;
        else node.setAttribute(k, v === true ? "" : String(v));
      }
    }
    for (const ch of children.flat(Infinity)) {
      if (ch === null || ch === undefined || ch === false) continue;
      node.append(ch.nodeType ? ch : document.createTextNode(String(ch)));
    }
    return node;
  }

  function fmtNum(n) {
    const x = Number(n || 0);
    return Number.isFinite(x) ? x.toLocaleString("uz") : "0";
  }

  function imgEl(src, cls, fallbackText) {
    const im = h("img", { class: cls || "", src: src || "", alt: "", referrerpolicy: "no-referrer", loading: "lazy" });
    im.addEventListener("error", () => {
      if (fallbackText) {
        const fb = h("div", { class: (cls || "") + " adm-img-fb", style: "display:grid;place-items:center;font-weight:800;color:#a49dca;background:#161133" }, fallbackText.slice(0, 2).toUpperCase());
        im.replaceWith(fb);
      } else {
        im.style.opacity = "0.18";
      }
    });
    return im;
  }

  function initData() {
    return window.Telegram?.WebApp?.initData || "";
  }

  function haptic(kind) {
    try {
      const hf = window.Telegram?.WebApp?.HapticFeedback;
      if (!hf) return;
      if (kind === "ok") hf.notificationOccurred("success");
      else if (kind === "err") hf.notificationOccurred("error");
      else if (kind === "warn") hf.notificationOccurred("warning");
      else hf.impactOccurred(kind || "light");
    } catch (_) {}
  }

  function notify(msg) {
    if (typeof window.toast === "function") return window.toast(msg);
    const t = h("div", { class: "toast" }, msg);
    document.body.append(t);
    setTimeout(() => t.remove(), 2400);
  }

  function confetti() {
    if (typeof window.burst === "function") {
      try { window.burst(); return; } catch (_) {}
    }
    const icons = ["✨", "🎉", "⭐", "💎", "🔥"];
    for (let i = 0; i < 14; i++) {
      const a = (Math.PI * 2 * i) / 14;
      const dist = 70 + Math.random() * 90;
      const s = h("div", {
        class: "spark",
        style: `--x:${Math.cos(a) * dist}px;--y:${Math.sin(a) * dist}px`
      }, icons[i % icons.length]);
      document.body.append(s);
      setTimeout(() => s.remove(), 1150);
    }
  }

  async function admApi(path, method = "GET", body) {
    const headers = { "X-Init-Data": initData() };
    let payload;
    if (body instanceof FormData) {
      payload = body;
    } else if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      payload = JSON.stringify(body);
    }
    const res = await fetch(path, { method, headers, body: payload });
    let data;
    try { data = await res.json(); } catch (_) {
      const txt = await res.text().catch(() => "");
      throw new Error(txt || `HTTP ${res.status}`);
    }
    if (!res.ok) throw new Error(data?.message || data?.error || `HTTP ${res.status}`);
    return data;
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (_) {
      const ta = h("textarea", { style: "position:fixed;opacity:0" });
      ta.value = text;
      document.body.append(ta);
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    }
  }

  /* ==================== DIALOG HELPER ==================== */
  function openDlg(title, bodyNodes, footNodes) {
    closeDlg();
    const bg = h("div", { class: "adm-dlg-bg", id: "admDlgBg" });
    const closeBtn = h("button", { class: "adm-btn ghost sm", onclick: closeDlg }, "✕");
    const dlg = h("div", { class: "adm-dlg" },
      h("div", { class: "adm-dlg-head" }, h("h4", {}, title), closeBtn),
      h("div", { class: "adm-dlg-body" }, bodyNodes),
      footNodes ? h("div", { class: "adm-dlg-foot" }, footNodes) : null
    );
    bg.append(dlg);
    bg.addEventListener("click", e => { if (e.target === bg) closeDlg(); });
    document.body.append(bg);
    return dlg;
  }
  function closeDlg() {
    document.getElementById("admDlgBg")?.remove();
  }
  function askInput(title, placeholder, defaultVal, onSubmit, inputType = "text") {
    const inp = h("input", { class: "adm-input" + (inputType === "number" ? " adm-num" : ""), type: inputType, placeholder: placeholder || "", value: defaultVal ?? "" });
    const go = async () => {
      const val = inp.value.trim();
      if (!val) return;
      closeDlg();
      await onSubmit(val);
    };
    inp.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); go(); } });
    openDlg(title, [inp], [
      h("button", { class: "adm-btn ghost sm", onclick: closeDlg }, "Bekor"),
      h("button", { class: "adm-btn ok sm", onclick: go }, "Tasdiqlash"),
    ]);
    setTimeout(() => inp.focus(), 60);
  }

  /* ==================== USER PANEL V2 EXTENSIONS ==================== */
  async function openCardDetailOwners(c) {
    try {
      const d = await window.api(`/api/card/${c.id}`);
      const nodes = [];
      if (typeof window.cardEl === "function") nodes.push(window.cardEl(d));

      const meta = h("div", { class: "ac-card-meta" },
        h("div", { class: "ac-meta-row" }, h("span", {}, "Turi"), h("b", {}, d.media || "Anime")),
        h("div", { class: "ac-meta-row" }, h("span", {}, "Egalari"), h("b", { class: "adm-num" }, `${fmtNum(d.owner_count)} kishi`)),
        h("div", { class: "ac-meta-row" }, h("span", {}, "Eng yuqori daraja"), h("b", { class: "adm-num" }, d.top_level ? `${d.top_level} lvl` : "—")),
        h("div", { class: "ac-meta-row" }, h("span", {}, "Drop"), h("b", { class: "adm-num" }, d.limit ? `${fmtNum(d.dropped)} / ${fmtNum(d.limit)}` : `${fmtNum(d.dropped)} / ∞`)),
        d.aliases ? h("div", { class: "ac-meta-row" }, h("span", {}, "Alias"), h("b", {}, d.aliases)) : null,
        d.desc ? h("p", { style: "margin:8px 0 0;color:#d6d0ef;line-height:1.45" }, d.desc) : null
      );
      nodes.push(meta);

      const wrap = h("div", { class: "ac-owners-wrap" });
      if (d.top_owners && d.top_owners.length) {
        wrap.append(h("div", { class: "ac-top-owners" },
          h("b", {}, `👑 Eng yuqori (${d.top_level} lvl): `),
          d.top_owners.join(", ")
        ));
      }
      if (!d.owners || !d.owners.length) {
        wrap.append(h("div", { class: "adm-empty" }, "Hozircha bu kartaning egasi yo‘q."));
      } else {
        for (const o of d.owners) {
          const row = h("div", { class: "row player" + (o.me ? " me" : ""), onclick: () => { if (!o.me && typeof window.openPlayer === "function") window.openPlayer(o.uid); } });
          const av = typeof window.avatarEl === "function" ? window.avatarEl("mini", o.name, o.avatar) : h("div", { class: "mini" }, (o.name || "?")[0]);
          const uname = o.username ? `@${o.username}` : o.name;
          row.append(
            av,
            h("div", {}, h("b", {}, uname), h("small", {}, `${o.level}-daraja${o.locked ? " · 🔒" : ""}${o.me ? " · Siz" : ""}`))
          );
          wrap.append(row);
        }
      }
      nodes.push(wrap);
      window.show(nodes, d.name);
    } catch (e) {
      window.show([], e.message);
    }
  }

  async function openBattle() {
    try {
      const data = await window.api("/api/battle");
      if (!data.enabled) return window.show([], "Janglar hozircha o‘chirilgan.");
      const selected = [];
      const statBox = h("div", { class: "ac-card-meta" },
        h("div", { class: "ac-meta-row" }, h("span", {}, "Reyting"), h("b", { class: "adm-num" }, `⚔️ ${fmtNum(data.rating)}`)),
        h("div", { class: "ac-meta-row" }, h("span", {}, "G‘alaba / Mag‘lubiyat"), h("b", { class: "adm-num" }, `${data.wins} / ${data.losses}`)),
        h("div", { class: "ac-meta-row" }, h("span", {}, "Bugungi limit"), h("b", { class: "adm-num" }, `${data.left} / ${data.daily_limit} qoldi`)),
        h("div", { class: "ac-meta-row" }, h("span", {}, "G‘alaba mukofoti"), h("b", { class: "adm-num" }, `+${fmtNum(data.win_coins)} 🪙`))
      );
      const fightBtn = h("button", { disabled: true }, "⚔️ 3 ta karta tanlang (0/3)");
      const grid = h("div", { class: "ac-battle-grid" });

      function syncSel() {
        const pwr = selected.reduce((s, uc) => {
          const found = data.cards.find(x => x.uc === uc);
          return s + (found ? Number(found.power || 0) : 0);
        }, 0);
        fightBtn.disabled = selected.length !== 3 || data.left <= 0;
        fightBtn.textContent = selected.length === 3
          ? `⚔️ Jang qilish (Kuch: ${fmtNum(pwr)})`
          : `⚔️ 3 ta karta tanlang (${selected.length}/3)`;
        grid.querySelectorAll(".ac-bcard").forEach(btn => {
          const id = Number(btn.dataset.uc);
          const idx = selected.indexOf(id);
          btn.classList.toggle("sel", idx !== -1);
          btn.querySelector(".ac-bc-ord")?.remove();
          if (idx !== -1) btn.append(h("div", { class: "ac-bc-ord" }, String(idx + 1)));
        });
      }

      if (data.cards.length < 3) {
        grid.append(h("div", { class: "adm-empty", style: "grid-column:1/-1" }, "Jang uchun kamida 3 ta karta kerak."));
      } else {
        for (const c of data.cards) {
          const b = h("button", { class: "ac-bcard", "data-uc": c.uc, onclick: () => {
            const idx = selected.indexOf(c.uc);
            if (idx !== -1) selected.splice(idx, 1);
            else if (selected.length < 3) selected.push(c.uc);
            haptic("light");
            syncSel();
          } },
            imgEl(c.img, "", c.name),
            h("div", { class: "ac-bc-info" }, h("b", {}, c.name), h("span", {}, `⚡ ${fmtNum(c.power)}`))
          );
          grid.append(b);
        }
      }

      fightBtn.onclick = async () => {
        fightBtn.disabled = true;
        try {
          const r = await window.api("/api/battle/fight", "POST", { cards: selected });
          if (!r.ok) { notify(r.message); syncSel(); return; }
          haptic(r.won ? "ok" : "warn");
          if (r.won) confetti();
          const resNodes = [
            h("div", { class: "bignum" }, r.won ? "🏆 G‘ALABA!" : "🛡 MAG‘LUBIYAT"),
            h("small", {}, `${r.opponent} ga qarshi · ${r.my_wins} : ${r.opp_wins}`),
            h("div", { class: "ac-card-meta" },
              h("div", { class: "ac-meta-row" }, h("span", {}, "Mukofot"), h("b", { class: "adm-num" }, `+${fmtNum(r.coins)} 🪙`)),
              h("div", { class: "ac-meta-row" }, h("span", {}, "Yangi reyting"), h("b", { class: "adm-num" }, fmtNum(r.new_rating))),
              h("div", { class: "ac-meta-row" }, h("span", {}, "Qolgan jang"), h("b", { class: "adm-num" }, String(r.fights_left)))
            ),
            ...r.rounds.map((rd, i) => h("div", { class: "ac-round " + (rd.win ? "win" : "lose") },
              h("span", {}, `R${i + 1}: ${rd.mine} (${fmtNum(rd.my_pwr)})`),
              h("b", {}, rd.win ? "✅" : "❌"),
              h("span", {}, `${rd.opp} (${fmtNum(rd.opp_pwr)})`)
            )),
            h("button", { onclick: openBattle }, "🔁 Yana jang qilish")
          ];
          window.show(resNodes, "Jang natijasi", { replace: true });
        } catch (e) { notify(e.message); syncSel(); }
      };

      const nodes = [statBox, fightBtn, grid];
      if (data.top && data.top.length) {
        nodes.push(h("h2", { style: "margin-top:8px" }, "🏆 Eng kuchli jangchilar"));
        for (const t of data.top) {
          nodes.push(h("div", { class: "row" + (t.me ? " me" : "") },
            h("b", { style: "width:26px" }, `#${t.rank}`),
            h("span", {}, t.name),
            h("b", { class: "adm-num" }, `${fmtNum(t.rating)} · ${t.wins}W`)
          ));
        }
      }
      window.show(nodes, "⚔️ Jang arenasi");
    } catch (e) { window.show([], e.message); }
  }

  async function openPuzzles() {
    try {
      const { puzzles } = await window.api("/api/puzzles");
      if (!puzzles || !puzzles.length) return window.show([], "Hozir faol puzzle yo‘q.");
      const nodes = puzzles.map(p => {
        const box = h("div", { class: "ac-puz-box" },
          h("div", { class: "ac-puz-head" },
            imgEl(p.card.img, "", p.card.name),
            h("div", {},
              h("b", { style: "font-family:var(--disp);font-size:14px" }, p.card.name),
              h("div", { style: "font-size:12px;color:#a49dca;margin-top:2px" }, `${p.claimed_count} / ${p.pieces} bo‘lak yig‘ilgan`),
              p.completed ? h("div", { style: "color:#2ee6a8;font-weight:800;font-size:12px;margin-top:4px" }, "✅ Yakunlangan!") : null
            )
          )
        );
        const grid = h("div", { class: "ac-puz-grid" });
        for (const s of p.states) {
          const pc = h("div", { class: "ac-puz-piece" + (s.claimed ? " claimed" : s.ready ? " ready" : "") },
            h("b", {}, `#${s.idx + 1} · ${s.claimed ? "✅" : s.ready ? "🎁" : "🔒"}`),
            h("div", { style: "margin:4px 0;color:#d6d0ef" }, s.label),
            h("small", { class: "adm-num", style: "color:#a49dca" }, `${s.current} / ${s.target}`),
            s.ready ? h("button", { onclick: async () => {
              try {
                const r = await window.api(`/api/puzzles/${p.id}/claim/${s.idx}`, "POST");
                notify(r.message);
                if (r.ok) { haptic("ok"); if (r.completed) confetti(); openPuzzles(); }
              } catch (e) { notify(e.message); }
            } }, "Olish") : null
          );
          grid.append(pc);
        }
        box.append(grid);
        return box;
      });
      window.show(nodes, "🧩 Karta Puzzle");
    } catch (e) { window.show([], e.message); }
  }

  async function openArcade() {
    try {
      const st = await window.api("/api/games/status");
      const nodes = [h("div", { class: "ac-card-meta" },
        h("div", { class: "ac-meta-row" }, h("span", {}, "Balansingiz"), h("b", { class: "adm-num" }, `${fmtNum(st.coins)} 🪙`))
      )];

      if (st.dice_on) {
        let guess = null;
        const resultEl = h("div", { style: "text-align:center;font-weight:800;min-height:22px;margin:8px 0" }, "");
        const picks = h("div", { class: "ac-dice-picks" });
        for (let i = 1; i <= 6; i++) {
          const btn = h("button", { onclick: () => {
            guess = guess === i ? null : i;
            picks.querySelectorAll("button").forEach((x, k) => x.classList.toggle("on", guess === k + 1));
          } }, String(i));
          picks.append(btn);
        }
        const rollBtn = h("button", { onclick: async () => {
          rollBtn.disabled = true;
          try {
            const r = await window.api("/api/games/dice", "POST", { guess });
            resultEl.textContent = `🎲 ${r.roll} · ${r.message}`;
            if (r.ok && r.reward > 0) { haptic("ok"); confetti(); } else haptic("light");
          } catch (e) { notify(e.message); }
          rollBtn.disabled = false;
        } }, "🎲 Zar tashlash");
        nodes.push(h("div", { class: "ac-arcade-card" },
          h("h3", {}, "🎲 Zar o‘yini"),
          h("small", { style: "color:#a49dca" }, "Xohlasangiz sonni taxmin qiling (1–6):"),
          picks, resultEl, rollBtn
        ));
      }

      if (st.slots_on) {
        const betInput = h("input", { type: "number", value: Math.max(st.slots_min, 50), min: st.slots_min, max: st.slots_max, placeholder: "Garov" });
        const out = h("div", { style: "text-align:center;font-weight:800;min-height:22px;margin:6px 0" }, "");
        const spinBtn = h("button", { onclick: async () => {
          spinBtn.disabled = true;
          try {
            const r = await window.api("/api/games/slots", "POST", { bet: Number(betInput.value || 50) });
            out.textContent = `🎰 ${r.message}`;
            if (r.ok && r.payout > 0) { haptic("ok"); confetti(); } else haptic("light");
          } catch (e) { notify(e.message); }
          spinBtn.disabled = false;
        } }, "🎰 Aylantirish");
        nodes.push(h("div", { class: "ac-arcade-card" },
          h("h3", {}, "🎰 Slot mashina"),
          h("small", { style: "color:#a49dca" }, `Garov: ${st.slots_min}–${st.slots_max} 🪙`),
          betInput, out, spinBtn
        ));
      }

      if (st.wheel_on) {
        const out = h("div", { style: "text-align:center;font-weight:800;min-height:22px;margin:6px 0" }, "");
        const wBtn = h("button", { onclick: async () => {
          wBtn.disabled = true;
          try {
            const r = await window.api("/api/games/wheel", "POST");
            out.textContent = `🎡 ${r.message}`;
            if (r.ok && r.payout > 0) { haptic("ok"); confetti(); } else haptic("light");
          } catch (e) { notify(e.message); }
          wBtn.disabled = false;
        } }, `🎡 Aylantirish (${fmtNum(st.wheel_cost)} 🪙)`);
        nodes.push(h("div", { class: "ac-arcade-card" },
          h("h3", {}, "🎡 Omad g‘ildiragi"),
          out, wBtn
        ));
      }

      if (nodes.length === 1) nodes.push(h("div", { class: "adm-empty" }, "Hozircha mini-o‘yinlar o‘chirilgan."));
      window.show(nodes, "🎮 O‘yinlar zali");
    } catch (e) { window.show([], e.message); }
  }

  async function openBonusChannels() {
    try {
      const { channels } = await window.api("/api/bonus-channels");
      if (!channels || !channels.length) return window.show([], "Hozircha bonus kanallar yo‘q.");
      const nodes = channels.map(ch => {
        const row = h("div", { class: "ac-arcade-card" },
          h("b", { style: "display:block;font-size:14px" }, ch.title),
          h("small", { style: "color:#ffc857;font-weight:800" }, `+${fmtNum(ch.reward)} 🪙 bonus`),
          h("div", { style: "display:flex;gap:8px;margin-top:10px" },
            ch.url ? h("a", { class: "link", href: ch.url, target: "_blank", rel: "noopener noreferrer", style: "flex:1;text-align:center;font-weight:700" }, "➕ Obuna") : null,
            h("button", { style: "flex:1", onclick: async () => {
              try {
                const r = await window.api(`/api/bonus-channels/${ch.id}/claim`, "POST");
                notify(r.message);
                if (r.ok) { haptic("ok"); confetti(); openBonusChannels(); }
              } catch (e) { notify(e.message); }
            } }, "✅ Tekshirish")
          )
        );
        return row;
      });
      window.show(nodes, "🎁 Bonus kanallar");
    } catch (e) { window.show([], e.message); }
  }

  async function openSeason() {
    try {
      const s = await window.api("/api/season");
      if (!s.active) return window.show([], "Hozir faol mavsum yo‘q.");
      const nodes = [
        h("div", { class: "bignum" }, s.name),
        h("small", {}, `Sizning ochkolaringiz: ${fmtNum(s.my_points)}`),
        ...s.top.map(t => h("div", { class: "row" + (t.me ? " me" : "") },
          h("b", { style: "width:28px" }, `#${t.rank}`),
          h("span", {}, t.name),
          h("b", { class: "adm-num" }, `${fmtNum(t.points)} pts`)
        ))
      ];
      window.show(nodes, "🏆 Mavsum reytingi");
    } catch (e) { window.show([], e.message); }
  }

  async function openStars() {
    try {
      const d = await window.api("/api/stars");
      if (!d.enabled) return window.show([], "Telegram Stars vaqtincha o‘chirilgan.");
      const nodes = d.packages.map(p => h("div", { class: "ac-arcade-card", style: "display:flex;align-items:center;justify-content:space-between;gap:10px" },
        h("div", {},
          h("b", { style: "display:block;font-size:15px" }, `🪙 ${fmtNum(p.coins)}`),
          h("small", { style: "color:#a49dca" }, p.label)
        ),
        h("button", { style: "width:auto;padding:10px 14px", onclick: async () => {
          try {
            const r = await window.api(`/api/stars/buy/${encodeURIComponent(p.id)}`, "POST");
            if (!r.ok) return notify(r.message);
            if (window.Telegram?.WebApp?.openInvoice) window.Telegram.WebApp.openInvoice(r.url);
            else window.open(r.url, "_blank", "noopener");
          } catch (e) { notify(e.message); }
        } }, `⭐ ${fmtNum(p.stars)}`)
      ));
      window.show(nodes, "⭐ Stars paketlari");
    } catch (e) { window.show([], e.message); }
  }

  function injectHomeExtras(data) {
    // Admin button — ONLY shown when server confirms is_admin === true
    document.getElementById("admLaunchBtn")?.remove();
    if (data && data.is_admin) {
      const btn = h("button", { id: "admLaunchBtn", class: "adm-launch-btn", onclick: openAdmin },
        h("span", {}, "🛡️", h("b", {}, "Admin Panel & Karta qo‘shish")),
        h("small", {}, "Ochish ›")
      );
      const actions = document.getElementById("actions");
      if (actions) actions.before(btn);
    }
    const actions = document.getElementById("actions");
    if (!actions) return;
    const extras = [
      ["⚔️", "Jang", openBattle, Boolean(data?.battle_on)],
      ["🧩", `Puzzle${data?.puzzle_count ? ` (${data.puzzle_count})` : ""}`, openPuzzles, Boolean(data?.puzzle_count > 0)],
      ["🎮", "O‘yinlar", openArcade, Boolean(data?.dice || data?.slots || data?.wheel)],
      ["🎁", `Bonus${data?.bonus_count ? ` (${data.bonus_count})` : ""}`, openBonusChannels, Boolean(data?.bonus_count > 0)],
      ["🏆", "Mavsum", openSeason, Boolean(data?.season_name)],
      ["⭐", "Stars", openStars, Boolean(data?.stars_on)],
    ];
    for (const [ic, label, fn, showIt] of extras) {
      if (!showIt) continue;
      const b = h("button", { onclick: fn }, h("i", {}, ic), label);
      actions.append(b);
    }
  }

  /* ==================== ADMIN STATE ==================== */
  const A = {
    meta: null,
    view: "dash",
    ranks: [],
    eventCats: [],
    groups: [],
    // Studio state
    studio: {
      items: [],       // [{lid, ref, preview, character_name, anime_name, media_type, rank, base_value, drop_limit, drop_weight, aliases, description, event_category_id, status, err, dup, savedId}]
      defaults: {
        anime_name: "",
        character_name: "",
        aliases: "",
        description: "",
        media_type: "Anime",
        rank: "Basic",
        base_value: "",
        drop_limit: "",
        drop_weight: "",
        event_category_id: "",
        locked: true,
      },
      sessionSaved: 0,
      sessionStart: 0,
      streak: 0,
      uploading: 0,
      saving: false,
      showJson: false,
      jsonText: "",
      nextLid: 1,
    },
    // Cards manager state
    cm: {
      q: "", status: "active", rank: "", media: "", anime: "", sort: "newest",
      page: 1, pages: 1, size: 24, total: 0, cards: [], viewMode: "grid",
      selected: new Set(),
    },
    // Users state
    users: { q: "", filter: "all", page: 1, total: 0, items: [] },
    // Settings sub-tab
    setTab: "ranks",
    // Market sub-tab
    mktTab: "auctions",
    // History tab
    histKind: "actions",
  };

  const NAV = [
    ["dash", "📊", "Boshqaruv"],
    ["cards", "🗂", "Kartalar"],
    ["studio", "➕", "Karta qo‘shish"],
    ["users", "👥", "Foydalanuvchilar"],
    ["groups", "🏘", "Guruhlar"],
    ["market", "🛒", "Bozor / Event"],
    ["support", "🛟", "Murojaatlar"],
    ["history", "📜", "Tarix"],
    ["broadcast", "📣", "Xabar"],
    ["settings", "⚙️", "Sozlamalar"],
  ];
  const NAV_PERMS = {
    dash: null,
    studio: "cards.add",
    cards: "cards.view",
    users: "users",
    market: ["auction", "cards.botstore", "cards.event", "events"],
    settings: "settings",
    groups: "groups",
    support: "support",
    history: "history",
    broadcast: ["message", "reklama"],
  };

  function navAllowed(id) {
    if (A.meta?.is_super) return true;
    const perms = A.meta?.perms || [];
    if (perms.includes("*")) return true;
    if (id === "dash") return true;
    const needed = NAV_PERMS[id];
    if (!needed) return false;
    const checks = Array.isArray(needed) ? needed : [needed];
    return checks.some(required =>
      perms.some(p =>
        p === required ||
        p === `${required}.view` ||
        required.startsWith(`${p}.`) ||
        p.startsWith(`${required}.`)
      )
    );
  }

  function rootEl() {
    let r = document.getElementById("admRoot");
    if (!r) {
      r = h("div", { id: "admRoot", hidden: true });
      document.body.append(r);
    }
    return r;
  }

  function closeAdmin() {
    const r = document.getElementById("admRoot");
    if (r) r.hidden = true;
    closeDlg();
    if (typeof window.loadHome === "function") window.loadHome();
  }

  async function openAdmin(initialView) {
    const r = rootEl();
    r.hidden = false;
    r.replaceChildren(h("div", { class: "adm-empty", style: "margin:auto" }, "Yuklanmoqda..."));
    try {
      A.meta = await admApi("/api/admin/me");
      A.ranks = A.meta.ranks || [];
      A.eventCats = A.meta.event_types || A.meta.event_categories || [];
      if (A.ranks.length && !A.ranks.some(x => x.name === A.studio.defaults.rank)) {
        A.studio.defaults.rank = A.ranks[0].name;
      }
    } catch (e) {
      r.replaceChildren(
        h("div", { class: "adm-empty", style: "margin:auto" },
          h("p", {}, `Kirish imkoni bo‘lmadi: ${e.message}`),
          h("button", { class: "adm-btn", onclick: closeAdmin }, "Orqaga")
        )
      );
      return;
    }
    A.view = initialView || A.view || "dash";
    if (!navAllowed(A.view)) {
      A.view = NAV.map(([id]) => id).find(id => navAllowed(id)) || "";
    }
    if (!A.view) {
      r.replaceChildren(h("div", { class: "adm-empty", style: "margin:auto" },
        h("p", {}, "Sizga biriktirilgan admin bo‘limi yo‘q."),
        h("button", { class: "adm-btn", onclick: closeAdmin }, "Orqaga")
      ));
      return;
    }
    renderShell();
  }

  function renderShell() {
    const r = rootEl();
    const nav = h("nav", { class: "adm-nav" },
      ...NAV.filter(([id]) => navAllowed(id)).map(([id, ic, label]) =>
        h("button", {
          class: "adm-nav-btn" + (A.view === id ? " on" : ""),
          "aria-current": A.view === id ? "page" : null,
          title: label,
          onclick: () => { A.view = id; renderShell(); }
        }, h("span", { class: "adm-nav-icon", "aria-hidden": "true" }, ic),
           h("span", { class: "adm-nav-label" }, label))
      )
    );
    const main = h("main", { class: "adm-main", id: "admMain" });
    r.replaceChildren(
      h("header", { class: "adm-topbar" },
        h("div", { class: "adm-brand" },
          h("div", { class: "adm-brand-badge" }, "A"),
          h("div", {}, h("h2", {}, "AniCollect Admin"), h("small", {}, A.meta?.admin_name || "Admin"))
        ),
        h("button", { class: "adm-exit", onclick: closeAdmin }, "← Ilovaga qaytish")
      ),
      h("div", { class: "adm-body" }, nav, main)
    );

    const viewMap = {
      dash: renderDash,
      studio: renderStudio,
      cards: renderCards,
      users: renderUsers,
      market: renderMarket,
      settings: renderSettings,
      groups: renderGroups,
      support: renderSupport,
      history: renderHistory,
      broadcast: renderBroadcast,
    };
    (viewMap[A.view] || renderDash)(main);
  }

  /* ==================== 1. DASHBOARD ==================== */
  async function renderDash(main) {
    main.replaceChildren(
      h("div", { class: "adm-dash-loading" },
        h("span", { class: "adm-loading-mark" }, "A"),
        h("b", {}, "Boshqaruv paneli tayyorlanmoqda"),
        h("small", {}, "Ma’lumotlar bazadan aniq statistika olinmoqda…")
      )
    );
    try {
      const d = await admApi("/api/admin/dashboard");
      const k = d.kpis || {};
      const p = d.personal || {};
      const isFull = d.scope === "full";
      const statusText = k.maintenance ? "Texnik rejim yoqilgan" : "Tizim normal ishlamoqda";
      const hero = h("section", { class: "adm-hero" },
        h("div", { class: "adm-hero-copy" },
          h("span", { class: "adm-hero-eyebrow" }, isFull ? "BOSH ADMIN" : String(p.role || "ADMIN")),
          h("h1", {}, `Salom, ${A.meta?.admin_name || "Admin"} 👋`),
          h("p", {}, isFull
            ? "Butun bot bo‘yicha holat, tezkor boshqaruv va admin faoliyati bir joyda."
            : "Sizning ish natijalaringiz, ruxsatlaringiz va shaxsiy admin faolligingiz.")
        ),
        h("div", { class: `adm-system-pill ${k.maintenance ? "warn" : ""}` },
          h("span", { class: "adm-status-dot" }),
          statusText
        )
      );

      const kpiItems = isFull
        ? [
            ["👥", "Foydalanuvchilar", k.users, `${fmtNum(k.active_24h)} faol · 24 soat`, "cyan"],
            ["🎴", "Faol kartalar", k.cards, `${fmtNum(k.unreleased)} yangi · ${fmtNum(k.deleted)} arxiv`, "violet"],
            ["🪙", "Tizimdagi coin", k.coins, `${fmtNum(k.copies)} nusxa kartalar`, "gold"],
            ["🏘", "Guruhlar", k.groups, k.banned ? `${fmtNum(k.banned)} foydalanuvchi bloklangan` : "Bloklanganlar yo‘q", "green"],
            ["🛒", "Bozor", k.listings, `${fmtNum(k.auctions)} auksion · ${fmtNum(k.events)} event`, "blue"],
            ["🛟", "Murojaatlar", k.tickets, k.tickets ? "Javob talab qilinadi" : "Hammasi yopilgan", "rose"],
          ]
        : [
            ["🎴", "Qo‘shgan kartalarim", p.cards_total, `${fmtNum(p.cards_active)} faol karta`, "violet"],
            ["🆕", "Oxirgi 7 kun", p.cards_week, "Yangi qo‘shilgan kartalar", "cyan"],
            ["⚡", "Amallarim", p.actions_total, `${fmtNum(p.actions_24h)} ta · 24 soat`, "gold"],
            ["🔐", "Ruxsatlarim", p.permission_count, `${fmtNum(p.permissions?.length || 0)} ta bo‘limga ochiq`, "green"],
          ];
      const kpiBox = h("div", { class: "adm-kpis" },
        ...kpiItems.map(([icon, label, value, sub, tone]) => kpiCard(label, value, sub, icon, tone))
      );

      const maxCnt = Math.max(1, ...(d.by_rank || []).map(x => Number(x.count || 0)));
      const chart = h("div", { class: "adm-chart" },
        ...(d.by_rank || []).map(x => {
          const pct = Math.max(6, Math.round((Number(x.count || 0) / maxCnt) * 100));
          return h("div", { class: "adm-chart-col" },
            h("small", { class: "adm-num", style: "font-size:10px;color:#fff" }, String(x.count || 0)),
            h("div", { class: "adm-chart-bar", style: `height:${pct}%;background:${rankColor(x.name)}` }),
            h("span", {}, x.name.slice(0, 5))
          );
        })
      );

      const quickDefs = [
        ["studio", "➕", "Karta qo‘shish", "Yangi karta yaratish", "gold"],
        ["cards", "🗂", "Kartalar", "Katalogni boshqarish", "violet"],
        ["users", "👥", "Foydalanuvchilar", "Qidirish va boshqarish", "cyan"],
        ["broadcast", "📣", "Xabar yuborish", "E’lon yoki xabar", "green"],
        ["support", "🛟", "Murojaatlar", "Javob talab qilganlar", "blue"],
        ["groups", "🏘", "Guruhlar", "Guruhlar holati", "rose"],
      ];
      const quick = h("div", { class: "adm-quick-grid" },
        ...quickDefs.filter(([id]) => navAllowed(id)).map(([id, icon, title, sub, tone]) =>
          h("button", {
            class: `adm-quick ${tone}`,
            onclick: () => { A.view = id; renderShell(); }
          },
            h("span", { class: "adm-quick-icon" }, icon),
            h("span", {}, h("b", {}, title), h("small", {}, sub)),
            h("span", { class: "adm-quick-arrow" }, "›")
          )
        )
      );
      if (isFull) {
        quick.append(h("button", {
          class: `adm-quick ${k.maintenance ? "green" : "rose"}`,
          onclick: async () => {
            await admApi("/api/admin/settings", "POST", { section: "maintenance", data: { enabled: !k.maintenance } });
            notify(k.maintenance ? "Texnik rejim o‘chirildi ✅" : "Texnik rejim yoqildi ⚠️");
            renderDash(main);
          }
        },
          h("span", { class: "adm-quick-icon" }, k.maintenance ? "🟢" : "🛠"),
          h("span", {}, h("b", {}, k.maintenance ? "Botni ochish" : "Texnik rejim"), h("small", {}, "Tizim holatini boshqarish")),
          h("span", { class: "adm-quick-arrow" }, "›")
        ));
      }

      const recent = h("div", { class: "adm-list" },
        ...(d.recent_actions || []).map(a =>
          h("div", { class: "adm-row" },
            h("span", { class: "adm-action-mark" }, "⚡"),
            h("div", { class: "adm-row-main" },
              h("b", {}, `${a.action}`),
              h("small", {}, `${a.target} · ${(a.at || "").slice(0, 16).replace("T", " ")}`)
            )
          )
        ),
        ...(d.recent_actions?.length ? [] : [
          h("div", { class: "adm-dash-empty" }, "Hozircha amallar tarixi yo‘q.")
        ])
      );

      const personalCard = h("div", { class: "adm-profile-card" },
        h("div", { class: "adm-profile-level" }, String(p.level || 1)),
        h("div", { class: "adm-profile-copy" },
          h("small", {}, "ADMIN PROFILI"),
          h("b", {}, `${String(p.role || "Admin")} · Level ${p.level || 1}`),
          h("span", {}, `${fmtNum(p.xp)} XP · ${fmtNum(p.actions_total)} ta amal`)
        ),
        h("div", { class: "adm-profile-badge" }, isFull ? "FULL ACCESS" : `${p.permission_count || 0} RUXSAT`)
      );

      main.replaceChildren(
        hero,
        h("div", { class: "adm-section-head" },
          h("div", {}, h("h3", {}, isFull ? "Tizim statistikasi" : "Mening statistikam"), h("p", {}, "Yuqori aniqlikdagi, ruxsat bo‘yicha filtrlangan ma’lumotlar."))
        ),
        kpiBox,
        h("div", { class: "adm-panel dash-wide" },
          h("div", { class: "adm-panel-title" }, h("b", {}, "Tezkor boshqaruv"), h("small", {}, "Faqat sizga ochiq bo‘limlar")),
          quick
        ),
        h("div", { class: "adm-dash-columns" },
          h("div", { class: "adm-panel" },
            h("div", { class: "adm-panel-title" }, h("b", {}, isFull ? "Ranklar bo‘yicha katalog" : "Men qo‘shgan ranklar"), h("small", {}, "Faol kartalar")),
            chart
          ),
          personalCard,
          h("div", { class: "adm-panel" },
            h("div", { class: "adm-panel-title" }, h("b", {}, isFull ? "Oxirgi admin amallari" : "Mening oxirgi amallarim"), h("small", {}, "8 ta yozuv")),
            recent
          )
        )
      );
    } catch (e) {
      main.replaceChildren(h("div", { class: "adm-empty" }, e.message));
    }
  }
  function kpiCard(label, val, sub, icon = "•", tone = "violet") {
    return h("div", { class: `adm-kpi ${tone}` },
      h("div", { class: "adm-kpi-head" },
        h("span", { class: "adm-kpi-icon" }, icon),
        h("small", {}, label)
      ),
      h("b", {}, fmtNum(val)),
      sub ? h("div", { class: "adm-kpi-sub" }, sub) : null
    );
  }

  /* ==================== 2. EXPRESS CARD STUDIO ==================== */
  function findRankObj(name) {
    return A.ranks.find(r => r.name.toLowerCase() === String(name || "").toLowerCase()) || A.ranks[0] || { name: "Basic", base_value: 500, drop_limit: 5, rank_weight: 10 };
  }

  function makeStudioItem(partial = {}) {
    const def = A.studio.defaults;
    const rk = findRankObj(partial.rank || def.rank);
    return {
      lid: A.studio.nextLid++,
      ref: partial.ref || "",
      preview: partial.preview || "",
      character_name: partial.character_name || "",
      anime_name: partial.anime_name || (def.locked ? def.anime_name : ""),
      media_type: partial.media_type || (def.locked ? def.media_type : "Anime"),
      rank: rk.name,
      base_value: partial.base_value ?? (def.base_value !== "" ? def.base_value : rk.base_value),
      drop_limit: partial.drop_limit ?? (def.drop_limit !== "" ? def.drop_limit : rk.drop_limit),
      drop_weight: partial.drop_weight ?? (def.drop_weight !== "" ? def.drop_weight : rk.rank_weight),
      aliases: partial.aliases || "",
      description: partial.description || "",
      popularity: partial.popularity || undefined,
      i18n: partial.i18n && typeof partial.i18n === "object" ? partial.i18n : {},
      event_category_id: partial.event_category_id ?? (def.event_category_id || ""),
      status: "ready", // ready | saving | saved | err
      err: "",
      dup: false,
      savedId: null,
    };
  }

  function pairIncomingImage(imgObj) {
    const g = imgObj.guess || {};
    const gName = g.name || g.character_name || "";
    const gAnime = g.anime || g.anime_name || "";
    const def = A.studio.defaults;
    // If there is an existing metadata slot waiting for a photo (e.g. JSON loaded first!), fill it in order!
    const waiting = A.studio.items.find(it => !it.ref && it.status !== "saved");
    if (waiting) {
      waiting.ref = imgObj.ref;
      waiting.preview = imgObj.preview;
      if (!waiting.character_name && (gName || def.character_name)) waiting.character_name = gName || def.character_name;
      if (!waiting.anime_name && (gAnime || def.anime_name)) waiting.anime_name = gAnime || def.anime_name;
      scheduleDupCheck();
      return waiting;
    }
    const item = makeStudioItem({
      ref: imgObj.ref,
      preview: imgObj.preview,
      character_name: gName || def.character_name,
      anime_name: gAnime || (def.locked ? def.anime_name : ""),
      rank: g.rank || def.rank,
    });
    A.studio.items.push(item);
    scheduleDupCheck();
    return item;
  }

  let _dupTimer;
  function scheduleDupCheck() {
    clearTimeout(_dupTimer);
    _dupTimer = setTimeout(async () => {
      const sharedName = A.studio.defaults.character_name.trim();
      const payload = A.studio.items
        .filter(it => it.status !== "saved" && (sharedName || it.character_name.trim()).length >= 2)
        .map(it => ({
          lid: it.lid,
          name: (sharedName || it.character_name).trim(),
          anime: isRankless(A.studio.defaults.media_type) ? "" : (A.studio.defaults.anime_name || it.anime_name).trim(),
          ref: it.ref,
        }));
      if (!payload.length) return;
      try {
        const { dups } = await admApi("/api/admin/check-dups", "POST", { items: payload });
        let changed = false;
        for (const it of A.studio.items) {
          const hit = dups?.[String(it.lid)] || null;
          const prev = it.dup ? `${it.dup.count}:${(it.dup.ranks || []).join(",")}` : "";
          const next = hit ? `${hit.count}:${(hit.ranks || []).join(",")}` : "";
          if (prev !== next) { it.dup = hit; changed = true; }
        }
        if (changed && A.view === "studio") {
          A.studio.items.forEach(it => {
            const node = document.querySelector(`.st-item[data-lid="${it.lid}"]`);
            if (!node) return;
            node.classList.toggle("dup", Boolean(it.dup));
            const badge = node.querySelector(".st-dup-tag");
            if (badge) badge.textContent = it.dup ? `⚠️ Bazada bor: ${it.dup.count} ta (${(it.dup.ranks || []).join(", ")})` : "";
            if (badge) badge.hidden = !it.dup;
          });
        }
      } catch (_) {}
    }, 380);
  }

  function applyJsonMetadata(rawText) {
    let parsed;
    try {
      const cleaned = rawText.trim().replace(/^```(?:json)?\s*/i, "").replace(/```$/i, "").trim();
      parsed = JSON.parse(cleaned);
    } catch (_) {
      notify("JSON formati noto‘g‘ri.");
      return false;
    }
    const list = Array.isArray(parsed) ? parsed : (Array.isArray(parsed?.cards) ? parsed.cards : [parsed]);
    if (!list.length) { notify("JSON bo‘sh."); return false; }

    // Pair sequentially with existing unsaved items lacking character_name OR append waiting slots
    let paired = 0;
    for (const raw of list) {
      const meta = {
        character_name: String(raw.character_name || raw.name || "").trim(),
        anime_name: String(raw.anime_name || raw.anime || "").trim(),
        media_type: MEDIA_TYPES.includes(raw.media_type) ? raw.media_type : (raw.media ? String(raw.media) : ""),
        rank: String(raw.rank || raw.rarity || "").trim(),
        aliases: Array.isArray(raw.aliases) ? raw.aliases.join(", ") : String(raw.aliases || ""),
        description: String(raw.description || raw.desc || "").trim(),
        popularity: Number(raw.popularity) || undefined,
        base_value: raw.base_value ?? raw.value,
        drop_limit: raw.drop_limit ?? raw.limit,
        drop_weight: raw.drop_weight ?? raw.weight,
        i18n: raw.i18n && typeof raw.i18n === "object" ? raw.i18n : {},
      };
      const slot = A.studio.items.find(it => it.status !== "saved" && !it._jsonPaired && it.ref);
      if (slot) {
        if (meta.character_name) slot.character_name = meta.character_name;
        if (meta.anime_name) slot.anime_name = meta.anime_name;
        if (meta.media_type) slot.media_type = meta.media_type;
        if (meta.rank) {
          const rk = findRankObj(meta.rank);
          slot.rank = rk.name;
          if (meta.base_value === undefined) slot.base_value = rk.base_value;
          if (meta.drop_limit === undefined) slot.drop_limit = rk.drop_limit;
          if (meta.drop_weight === undefined) slot.drop_weight = rk.rank_weight;
        }
        if (meta.aliases) slot.aliases = meta.aliases;
        if (meta.description) slot.description = meta.description;
        if (meta.popularity) slot.popularity = meta.popularity;
        if (meta.i18n) slot.i18n = meta.i18n;
        if (meta.base_value !== undefined) slot.base_value = meta.base_value;
        if (meta.drop_limit !== undefined) slot.drop_limit = meta.drop_limit;
        if (meta.drop_weight !== undefined) slot.drop_weight = meta.drop_weight;
        slot._jsonPaired = true;
        paired++;
      } else {
        const created = makeStudioItem({
          character_name: meta.character_name,
          anime_name: meta.anime_name,
          media_type: meta.media_type || A.studio.defaults.media_type,
          rank: meta.rank || A.studio.defaults.rank,
          aliases: meta.aliases,
          description: meta.description,
          popularity: meta.popularity,
          i18n: meta.i18n,
          base_value: meta.base_value,
          drop_limit: meta.drop_limit,
          drop_weight: meta.drop_weight,
        });
        created._jsonPaired = true;
        A.studio.items.push(created);
        paired++;
      }
    }
    haptic("ok");
    notify(`JSON ulandi: ${paired} ta karta tartib bo‘yicha joylandi ✅`);
    return true;
  }

  async function uploadFilesToStudio(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    const jsonFiles = files.filter(f => /\.json$/i.test(f.name) || f.type === "application/json");
    const imgFiles = files.filter(f => f.type.startsWith("image/") || /\.(jpe?g|png|webp|gif)$/i.test(f.name));

    for (const jf of jsonFiles) {
      try { applyJsonMetadata(await jf.text()); } catch (_) {}
    }

    // Parallel image upload (chunks of 4)
    for (let i = 0; i < imgFiles.length; i += 4) {
      const batch = imgFiles.slice(i, i + 4);
      A.studio.uploading += batch.length;
      rerenderStudioOnly();
      await Promise.all(batch.map(async f => {
        try {
          const fd = new FormData();
          fd.append("file", f);
          const res = await admApi("/api/admin/upload", "POST", fd);
          pairIncomingImage(res);
        } catch (e) {
          notify(`${f.name}: ${e.message}`);
        } finally {
          A.studio.uploading--;
        }
      }));
      rerenderStudioOnly();
    }
    if (imgFiles.length) haptic("ok");
  }

  function rerenderStudioOnly() {
    if (A.view === "studio") {
      const m = document.getElementById("admMain");
      if (m) renderStudio(m);
    }
  }

  async function cleanupStudioUpload(ref) {
    if (!String(ref || "").startsWith("local:")) return;
    try {
      await admApi("/api/admin/upload/cleanup", "POST", { ref });
    } catch (_) {}
  }

  async function saveAllStudio() {
    const def = A.studio.defaults;
    const sharedName = def.character_name.trim();
    const todo = A.studio.items.filter(it =>
      it.status !== "saved" &&
      it.ref &&
      (sharedName || it.character_name.trim())
    );
    if (!todo.length) {
      notify("Saqlash uchun rasm va personaj nomi bor karta yo‘q.");
      return;
    }
    if (!A.studio.sessionStart) A.studio.sessionStart = Date.now();
    A.studio.saving = true;
    rerenderStudioOnly();
    let savedNow = 0, failedNow = 0;

    for (let i = 0; i < todo.length; i += 20) {
      const chunk = todo.slice(i, i + 20);
      const payload = {
        sync_shared: true,
        cards: chunk.map(it => ({
          image: it.ref,
          character_name: (sharedName || it.character_name).trim(),
          anime_name: isRankless(def.media_type || it.media_type) ? "" : (def.anime_name || it.anime_name || "Unknown").trim(),
          media_type: def.media_type || it.media_type || "Anime",
          ...(isRankless(def.media_type || it.media_type) ? {} : {
            rank: it.rank,
            base_value: Number(it.base_value || 0) || undefined,
            drop_limit: Number(it.drop_limit || 0) || undefined,
            drop_weight: Number(it.drop_weight || 0) || undefined,
          }),
          aliases: (def.aliases || it.aliases).trim(),
          description: (def.description || it.description).trim(),
          popularity: it.popularity || undefined,
          i18n: it.i18n || {},
          event_category_id: it.event_category_id ? Number(it.event_category_id) : null,
        })),
      };
      try {
        const res = await admApi("/api/admin/cards/batch", "POST", payload);
        const errs = new Map((res.errors || []).map(e => [e.index, e.message]));
        let cIdx = 0;
        const createdArr = res.created || [];
        chunk.forEach((it, idx) => {
          if (errs.has(idx)) {
            it.status = "err";
            it.err = errs.get(idx);
            failedNow++;
          } else {
            it.status = "saved";
            it.err = "";
            it.savedId = createdArr[cIdx++]?.id || null;
            savedNow++;
            A.studio.sessionSaved++;
            A.studio.streak++;
          }
        });
      } catch (e) {
        chunk.forEach(it => { it.status = "err"; it.err = e.message; failedNow++; });
      }
      rerenderStudioOnly();
    }

    A.studio.saving = false;
    if (savedNow > 0) {
      confetti();
      haptic("ok");
      const savedItems = A.studio.items.filter(it => it.status === "saved");
      savedItems.forEach(it => cleanupStudioUpload(it.ref));
      A.studio.items = A.studio.items.filter(it => it.status !== "saved");
      def.character_name = "";
      def.aliases = "";
      def.description = "";
      def.locked = true;
      notify(`🎉 ${savedNow} ta karta saqlandi${failedNow ? ` (${failedNow} xato)` : ""}!`);
      openDlg(
        "Karta qo‘shildi ✅",
        [h("div", { class: "st-success" },
          h("div", { class: "st-success-icon" }, "🎴"),
          h("b", {}, `${savedNow} ta karta muvaffaqiyatli qo‘shildi`),
          h("p", {}, "Rasmlar tozalandi. Xuddi shu media orqali yangi personaj qo‘shishingiz mumkin.")
        )],
        [h("button", { class: "adm-btn ok", onclick: closeDlg }, "Davom etish")]
      );
    } else {
      haptic("err");
      notify(`Saqlanmadi: ${failedNow} ta xato.`);
    }
    rerenderStudioOnly();
  }

  function renderStudio(main) {
    const st = A.studio;
    const def = st.defaults;

    const mediaSel = h("select", {
      class: "adm-select",
      onchange: e => {
        def.media_type = e.target.value;
        def.anime_name = "";
        def.character_name = "";
        def.aliases = "";
        def.description = "";
        rerenderStudioOnly();
      },
    }, ...MEDIA_TYPES.map(m => h("option", { value: m, selected: def.media_type === m }, m)));

    const animeWrap = h("div", { class: "st-ac-wrap" });
    const animeInput = h("input", {
      class: "adm-input",
      placeholder: "Media nomi (masalan: Naruto)",
      value: def.anime_name,
    });
    let animeTimer;
    animeInput.addEventListener("input", () => {
      const next = animeInput.value;
      if (next !== def.anime_name) {
        def.anime_name = next;
        def.character_name = "";
        def.aliases = "";
        def.description = "";
      }
      clearTimeout(animeTimer);
      animeWrap.querySelector(".st-ac-list")?.remove();
      const q = next.trim();
      if (q.length < 2) return;
      animeTimer = setTimeout(async () => {
        try {
          const { items } = await admApi(`/api/admin/meta-suggest?kind=anime&q=${encodeURIComponent(q)}`);
          const matches = (items || []).filter(it =>
            !it.media_type || it.media_type.toLowerCase() === def.media_type.toLowerCase()
          ).slice(0, 8);
          if (!matches.length) return;
          const list = h("div", { class: "st-ac-list" },
            ...matches.map(it => h("button", {
              type: "button",
              onclick: () => {
                def.anime_name = it.anime;
                if (it.media_type && MEDIA_TYPES.includes(it.media_type)) def.media_type = it.media_type;
                def.character_name = "";
                def.aliases = "";
                def.description = "";
                rerenderStudioOnly();
              },
            }, it.anime))
          );
          animeWrap.append(list);
        } catch (_) {}
      }, 180);
    });
    animeWrap.append(animeInput);

    const charWrap = h("div", { class: "st-ac-wrap" });
    const charInput = h("input", {
      class: "adm-input",
      placeholder: "Personaj ismi",
      value: def.character_name,
    });
    let charTimer;
    charInput.addEventListener("input", () => {
      def.character_name = charInput.value;
      def.aliases = "";
      def.description = "";
      scheduleDupCheck();
      clearTimeout(charTimer);
      charWrap.querySelector(".st-ac-list")?.remove();
      const q = charInput.value.trim();
      if (q.length < 2) return;
      charTimer = setTimeout(async () => {
        try {
          const params = new URLSearchParams({ kind: "char", q });
          if (def.anime_name) params.set("anime", def.anime_name);
          const { items } = await admApi(`/api/admin/meta-suggest?${params}`);
          const matches = (items || []).filter(it =>
            !def.media_type || String(it.media_type || "").toLowerCase() === def.media_type.toLowerCase()
          ).slice(0, 8);
          if (!matches.length) return;
          const list = h("div", { class: "st-ac-list" },
            ...matches.map(it => h("button", {
              type: "button",
              onclick: () => {
                def.character_name = it.name;
                def.aliases = Array.isArray(it.aliases) ? it.aliases.join(", ") : "";
                def.description = it.description || "";
                rerenderStudioOnly();
                scheduleDupCheck();
              },
            }, it.anime ? `${it.name} · ${it.anime}` : it.name))
          );
          charWrap.append(list);
        } catch (_) {}
      }, 180);
    });
    charWrap.append(charInput);

    const aliasesInput = h("input", {
      class: "adm-input",
      placeholder: "Aliaslar (agar mavjud bo‘lsa)",
      value: def.aliases,
      oninput: e => { def.aliases = e.target.value; },
    });
    const descInput = h("input", {
      class: "adm-input",
      placeholder: "Qisqa tavsif (ixtiyoriy)",
      value: def.description,
      oninput: e => { def.description = e.target.value; },
    });

    const rankBar = h("div", { class: "st-rank-bar" },
      ...A.ranks.map(rk => h("button", {
        type: "button",
        class: "st-rank-btn" + (def.rank === rk.name ? " on" : ""),
        style: `--rc:${rankColor(rk.name)}`,
        onclick: () => {
          def.rank = rk.name;
          st.items.forEach(it => {
            if (it.status !== "saved") {
              it.rank = rk.name;
              it.base_value = rk.base_value;
              it.drop_limit = rk.drop_limit;
              it.drop_weight = rk.rank_weight;
            }
          });
          rerenderStudioOnly();
        },
      }, `${rk.emoji || "⭐"} ${rk.name}`))
    );

    const fileInput = h("input", { type: "file", multiple: true, accept: "image/*", hidden: true });
    fileInput.addEventListener("change", () => {
      uploadFilesToStudio(fileInput.files);
      fileInput.value = "";
    });
    const dropzone = h("div", { class: "st-simple-dropzone" },
      fileInput,
      h("div", { class: "st-simple-drop-icon" }, "🖼"),
      h("b", {}, st.uploading > 0 ? `Yuklanmoqda (${st.uploading})...` : "Rasmlarni tanlang"),
      h("p", {}, "Bir yoki bir nechta rasm tanlashingiz mumkin"),
      h("button", { class: "adm-btn", type: "button", onclick: () => fileInput.click() },
        st.items.length ? "➕ Yana rasm qo‘shish" : "Rasm tanlash")
    );
    dropzone.addEventListener("dragover", e => { e.preventDefault(); dropzone.classList.add("drag"); });
    dropzone.addEventListener("dragleave", () => dropzone.classList.remove("drag"));
    dropzone.addEventListener("drop", e => {
      e.preventDefault();
      dropzone.classList.remove("drag");
      if (e.dataTransfer?.files?.length) uploadFilesToStudio(e.dataTransfer.files);
    });

    // Queue Grid
    const queue = h("div", { class: "st-queue" });
    st.items.forEach((it, idx) => {
      const cls = "st-item st-simple-card"
        + (it.status === "err" ? " err" : "");
      const thumb = h("div", { class: "st-thumb", onclick: () => {
        const one = h("input", { type: "file", accept: "image/*", hidden: true });
        one.onchange = async () => {
          const f = one.files?.[0];
          if (!f) return;
          try {
            const fd = new FormData();
            fd.append("file", f);
            const res = await admApi("/api/admin/upload", "POST", fd);
            it.ref = res.ref; it.preview = res.preview;
            rerenderStudioOnly();
          } catch (e) { notify(e.message); }
        };
        document.body.append(one);
        one.click();
        setTimeout(() => one.remove(), 4000);
      } },
        it.preview ? imgEl(it.preview, "", it.character_name || "?") : h("span", {}, "Rasm\ntanlang"),
        h("div", { class: "st-idx" }, `#${idx + 1}`)
      );

      const rkSel = h("select", { class: "adm-select", onchange: e => {
        const rk = findRankObj(e.target.value);
        it.rank = rk.name; it.base_value = rk.base_value; it.drop_limit = rk.drop_limit; it.drop_weight = rk.rank_weight;
        rerenderStudioOnly();
      } }, ...A.ranks.map(rk => h("option", { value: rk.name, selected: it.rank === rk.name }, rk.name)));
      const dupTag = h("div", { class: "st-dup-tag", hidden: !it.dup, style: "font-size:11px;color:#ffb02e;font-weight:700" },
        it.dup ? `⚠️ Bazada bor: ${it.dup.count} ta (${(it.dup.ranks || []).join(", ")})` : ""
      );

      const statusText = it.status === "saved" ? h("span", { class: "ok" }, `✅ #${it.savedId || "ok"} saqlandi`)
        : it.status === "err" ? h("span", { class: "err" }, `❌ ${it.err || "Xato"}`)
        : !it.ref ? h("span", { class: "warn" }, "Rasm kutilmoqda")
        : !(def.character_name.trim() || it.character_name.trim()) ? h("span", { class: "warn" }, "Ism yozing")
        : h("span", { class: "ok" }, "Tayyor");

      const controls = h("div", { class: "st-mini-btns" },
        h("button", { type: "button", title: "O‘chirish", onclick: () => {
          st.lastRemoved = { idx, item: st.items[idx] };
          st.items.splice(idx, 1);
          rerenderStudioOnly();
        } }, "×")
      );

      queue.append(h("div", { class: cls, "data-lid": String(it.lid), style: `--rc:${rankColor(it.rank)}` },
        thumb,
        h("div", { class: "st-fields" },
          dupTag,
          h("div", { class: "st-simple-rank" },
            h("span", {}, "Rank"),
            isRankless(def.media_type || it.media_type)
              ? h("div", { class: "adm-hint", style: "font-size:12px;opacity:.8" }, "🏷 Rank va narx yo‘q — guruhga tushmaydi")
              : rkSel
          ),
          h("div", { class: "st-item-foot" }, statusText, controls)
        )
      ));
    });

    const readyCnt = st.items.filter(it =>
      it.status !== "saved" &&
      it.ref &&
      (def.character_name.trim() || it.character_name.trim())
    ).length;
    const saveBar = st.items.length ? h("div", { class: "st-savebar" },
      h("div", { class: "adm-num", style: "font-size:13px" },
        h("b", {}, `${readyCnt}`), ` tayyor · ${st.items.length} jami`
      ),
      h("div", { style: "display:flex;gap:8px" },
        h("button", { class: "adm-btn gold", type: "button", disabled: st.saving || !readyCnt, onclick: saveAllStudio },
          st.saving ? "Qo‘shilmoqda..." : `➕ Qo‘shish (${readyCnt})`
        )
      )
    ) : null;

    main.replaceChildren(
      h("div", { class: "adm-section-head" },
        h("div", {}, h("h3", {}, "Karta qo‘shish"), h("p", {}, "Media, personaj va rasmlarni tez qo‘shish."))
      ),
      h("div", { class: "adm-panel st-simple-form" },
        h("div", { class: "st-simple-grid" },
          h("div", { class: "adm-field" }, h("label", { class: "adm-label" }, "1 · Media turi"), mediaSel),
          ...(isRankless(def.media_type) ? [] : [h("div", { class: "adm-field" }, h("label", { class: "adm-label" }, "2 · Media nomi"), animeWrap)]),
          h("div", { class: "adm-field" }, h("label", { class: "adm-label" }, isRankless(def.media_type) ? "2 · Nomi" : "3 · Personaj ismi"), charWrap)
        ),
        h("div", { class: "st-simple-grid st-simple-meta" },
          h("div", { class: "adm-field" }, h("label", { class: "adm-label" }, "Aliaslar"), aliasesInput),
          h("div", { class: "adm-field" }, h("label", { class: "adm-label" }, "Tavsif"), descInput)
        ),
        isRankless(def.media_type)
          ? h("div", { class: "adm-hint", style: "padding:8px 0;opacity:.85" }, `🏷 ${def.media_type}: rank va narx yo‘q. Karta guruhga tushmaydi — faqat event, auksion, bot market yoki sovg‘a sifatida beriladi.`)
          : h("div", {}, h("div", { class: "adm-label" }, "4 · Boshlang‘ich rank"), rankBar)
      ),
      dropzone,
      st.items.length ? h("div", { class: "st-selected-head" },
        h("b", {}, `Tanlangan rasmlar (${st.items.length})`),
        h("button", { class: "adm-btn ghost sm", type: "button", onclick: () => {
          st.items.forEach(it => cleanupStudioUpload(it.ref));
          st.items = [];
          rerenderStudioOnly();
        } }, "Barchasini o‘chir")
      ) : null,
      st.items.length ? queue : null,
      saveBar
    );
  }

  // Global keyboard shortcuts inside Studio (Ctrl+V paste image, Ctrl+Enter save all, 1-7 rank hotkeys)
  document.addEventListener("paste", e => {
    if (A.view !== "studio" || document.getElementById("admRoot")?.hidden) return;
    const files = Array.from(e.clipboardData?.files || []).filter(f => f.type.startsWith("image/"));
    if (files.length) {
      e.preventDefault();
      uploadFilesToStudio(files);
    }
  });
  document.addEventListener("keydown", e => {
    if (A.view !== "studio" || document.getElementById("admRoot")?.hidden) return;
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      saveAllStudio();
      return;
    }
    const tag = (document.activeElement?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select") return;
    const num = Number(e.key);
    if (num >= 1 && num <= A.ranks.length) {
      A.studio.defaults.rank = A.ranks[num - 1].name;
      haptic("light");
      rerenderStudioOnly();
    }
  });

  /* ==================== 3. CARDS MANAGER ==================== */
  function openBatchEventDialog(cardIds, cards, onDone) {
    const ids = Array.from(new Set((cardIds || []).map(Number).filter(Boolean)));
    if (!ids.length) return notify("Kamida bitta karta tanlang.");
    const defaultValue = Number(cards?.[0]?.base_value || cards?.[0]?.price || 1000);
    const cpIn = h("input", { class: "adm-input adm-num", type: "number", min: "1", max: "100000", value: "10" });
    const hrIn = h("input", { class: "adm-input adm-num", type: "number", min: "1", max: "720", value: "24" });
    const cIn = h("input", { class: "adm-input adm-num", type: "number", min: "0", value: String(defaultValue) });
    const sIn = h("input", { class: "adm-input adm-num", type: "number", min: "0", value: "0" });
    const targetIn = h("select", { class: "adm-select" },
      h("option", { value: "all" }, "📢 Kanal + guruh + userlar"),
      h("option", { value: "groups" }, "📢 Kanal + guruhlar"),
      h("option", { value: "users" }, "📢 Kanal + userlar"),
      h("option", { value: "channel" }, "📢 Faqat asosiy kanalga"),
      h("option", { value: "none" }, "🔇 E’lonsiz"),
      h("option", { value: "official" }, "🔒 Asosiy kanal + rasmiy guruh")
    );
    const preview = h("div", { class: "adm-event-summary" },
      h("b", {}, `${ids.length} ta karta tanlandi`),
      h("small", {}, (cards || []).slice(0, 5).map(c => c.name || c.character_name).join(" · ")
        + ((cards || []).length > 5 ? ` · +${cards.length - 5}` : ""))
    );
    openDlg(ids.length > 1 ? "🎯 Bir vaqtda ko‘p kartani event qilish" : "🎯 Event yaratish", [
      preview,
      field("Har bir karta uchun nusxalar soni", cpIn),
      field("Davomiyligi (soat)", hrIn),
      field("Narx (coin, 0 — o‘chirilgan)", cIn),
      field("Narx (Stars, ixtiyoriy)", sIn),
      field("E’lon manzili", targetIn),
    ], [
      h("button", { class: "adm-btn ghost sm", onclick: closeDlg }, "Bekor"),
      h("button", { class: "adm-btn ok sm", onclick: async () => {
        const copies = Number(cpIn.value), hours = Number(hrIn.value);
        const coins = Number(cIn.value || 0), stars = Number(sIn.value || 0);
        if (copies < 1 || copies > 100000) return notify("Nusxa soni 1 dan 100 000 gacha bo‘lsin.");
        if (hours < 1 || hours > 720) return notify("Davomiylik 1 dan 720 soatgacha bo‘lsin.");
        if (!coins && !stars) return notify("Coin yoki Stars narxidan kamida bittasini kiriting.");
        closeDlg();
        try {
          const r = await admApi("/api/admin/events/batch", "POST", {
            card_ids: ids, copies, hours, coins: coins || null, stars: stars || null, target: targetIn.value,
          });
          notify(r.message);
          if (onDone) onDone();
        } catch (e) { notify(e.message); }
      } }, ids.length > 1 ? `${ids.length} ta eventni boshlash` : "Eventni boshlash"),
    ]);
  }

  async function renderCards(main) {
    const cm = A.cm;
    const head = h("div", { class: "adm-section-head" },
      h("div", {}, h("h3", {}, "Kartalar boshqaruvi"), h("p", {}, `Jami: ${fmtNum(cm.total)} ta`)),
      h("div", { style: "display:flex;gap:6px" },
        h("button", { class: "adm-btn ghost sm", onclick: () => { cm.viewMode = cm.viewMode === "grid" ? "table" : "grid"; renderCards(main); } }, cm.viewMode === "grid" ? "☰ Jadval" : "▦ Katak"),
        h("button", { class: "adm-btn gold sm", onclick: () => { A.view = "studio"; renderShell(); } }, "⚡ Yangi")
      )
    );

    const qIn = h("input", { class: "adm-input", placeholder: "Qidirish (ism, anime, kod)...", value: cm.q });
    let qt;
    qIn.oninput = () => { cm.q = qIn.value; clearTimeout(qt); qt = setTimeout(() => { cm.page = 1; loadCards(main); }, 280); };

    const stSel = h("select", { class: "adm-select", onchange: e => { cm.status = e.target.value; cm.page = 1; loadCards(main); } },
      ...[ ["all", "Barcha holatlar"], ["active", "🟢 Drop ochiq"], ["dropped", "📤 Tushgan"], ["undropped", "📥 Tushmagan"], ["owned", "👤 Egasi bor"], ["unowned", "🆓 Egasiz"], ["auction", "🔨 Auksionda"], ["prize", "🏆 Sovrin"], ["inactive", "🔒 Nofaol"], ["deleted", "🗑 Arxiv"] ]
        .map(([v, l]) => h("option", { value: v, selected: cm.status === v }, l))
    );
    const rkSel = h("select", { class: "adm-select", onchange: e => {
      cm.rank = e.target.value;
      if (cm.rank === "__event__" || cm.rank.startsWith("__eventcat_")) cm.status = "all";
      cm.page = 1;
      renderCards(main);
    } },
      h("option", { value: "" }, "Barcha rank"),
      h("option", { value: "__event__", selected: cm.rank === "__event__" }, "🎯 Event kartalari"),
      ...A.eventCats.map(cat => {
        const value = `__eventcat_${cat.id}__`;
        return h("option", { value, selected: cm.rank === value }, `${cat.emoji || "🎯"} Event: ${cat.name}`);
      }),
      ...A.ranks.map(r => h("option", { value: r.name, selected: cm.rank === r.name }, `${r.emoji || ""} ${r.name}`.trim())),
      h("option", { value: "Football", selected: cm.rank === "Football" }, "⚽ Football"),
      h("option", { value: "Car", selected: cm.rank === "Car" }, "🏎 Car")
    );
    const mdSel = h("select", { class: "adm-select", onchange: e => { cm.media = e.target.value; cm.page = 1; loadCards(main); } },
      h("option", { value: "" }, "Barcha tur"),
      ...MEDIA_TYPES.map(m => h("option", { value: m, selected: cm.media === m }, m))
    );
    const sortSel = h("select", { class: "adm-select", onchange: e => { cm.sort = e.target.value; cm.page = 1; loadCards(main); } },
      ...[ ["newest", "Yangi"], ["oldest", "Eski"], ["value_desc", "Qimmat"], ["value_asc", "Arzon"], ["dropped_desc", "Ko‘p tushgan"], ["name_asc", "A–Z"], ["anime", "Anime A–Z"] ]
        .map(([v, l]) => h("option", { value: v, selected: cm.sort === v }, l))
    );
    const filters = h("div", { class: "cm-filters" }, qIn, stSel, rkSel, mdSel, sortSel,
      h("button", { class: "adm-btn ghost sm", onclick: () => {
        Object.assign(cm, {q: "", status: "all", rank: "", media: "", anime: "", sort: "newest", page: 1});
        renderCards(main);
      } }, "✖ Filtrlarni tozalash"),
      h("button", { class: "adm-btn ghost sm", onclick: () => {
        if (cm.selected.size === cm.cards.length && cm.cards.length) cm.selected.clear();
        else cm.cards.forEach(c => cm.selected.add(c.id));
        renderCardsBody(main);
      } }, "☑")
    );

    const body = h("div", { id: "cmBody" });
    main.replaceChildren(head, filters, body);
    await loadCards(main);
  }

  async function loadCards(main) {
    const cm = A.cm;
    const qs = new URLSearchParams({
      q: cm.q.trim(), status: cm.status, rank: cm.rank, media: cm.media, anime: cm.anime,
      sort: cm.sort, page: String(cm.page), size: String(cm.size),
    });
    const body = document.getElementById("cmBody");
    if (body) body.replaceChildren(h("div", { class: "adm-empty" }, "Yuklanmoqda..."));
    try {
      const d = await admApi(`/api/admin/cards?${qs}`);
      cm.cards = d.cards || [];
      cm.total = Number(d.total || 0);
      cm.page = Number(d.page || 1);
      cm.pages = Number(d.pages || 1);
      cm.selected.clear();
      renderCardsBody(main);
    } catch (e) {
      if (body) body.replaceChildren(h("div", { class: "adm-empty" }, e.message));
    }
  }

  function renderCardsBody(main) {
    const cm = A.cm;
    const body = document.getElementById("cmBody");
    if (!body) return;
    const nodes = [];

    if (cm.selected.size > 0) {
      const ids = Array.from(cm.selected);
      const rkBulk = h("select", { class: "adm-select", style: "width:auto;min-height:34px;padding:4px 8px" },
        h("option", { value: "" }, "Rank..."),
        ...A.ranks.map(r => h("option", { value: r.name }, r.name))
      );
      rkBulk.onchange = async () => {
        if (!rkBulk.value) return;
        await admApi("/api/admin/cards/bulk", "POST", { ids, action: "set_rank", value: rkBulk.value });
        notify(`Rank o‘zgartirildi (${ids.length} ta) ✅`);
        loadCards(main);
      };
      nodes.push(h("div", { class: "cm-bulk-bar" },
        h("b", {}, `${ids.length} tanlangan`),
        rkBulk,
        h("button", { class: "adm-btn gold sm", onclick: () => openBatchEventDialog(
          ids, cm.cards.filter(c => cm.selected.has(c.id)), () => { cm.selected.clear(); loadCards(main); }
        ) }, "🎯 Event qilish"),
        h("button", { class: "adm-btn ok sm", onclick: async () => { await admApi("/api/admin/cards/bulk", "POST", { ids, action: "enable" }); loadCards(main); } }, "Yoqish"),
        h("button", { class: "adm-btn ghost sm", onclick: async () => { await admApi("/api/admin/cards/bulk", "POST", { ids, action: "disable" }); loadCards(main); } }, "O‘chirish (drop)"),
        h("button", { class: "adm-btn danger sm", onclick: async () => { await admApi("/api/admin/cards/bulk", "POST", { ids, action: cm.status === "deleted" ? "restore" : "delete_archive" }); loadCards(main); } }, cm.status === "deleted" ? "Tiklash" : "Arxivlash")
      ));
    }

    if (!cm.cards.length) {
      nodes.push(h("div", { class: "adm-empty" }, "Hech qanday karta topilmadi."));
    } else if (cm.viewMode === "grid") {
      const grid = h("div", { class: "cm-grid" });
      cm.cards.forEach((c, idx) => {
        const isSel = cm.selected.has(c.id);
        const chk = h("div", { class: "cm-chk" + (isSel ? " on" : ""), onclick: e => {
          e.stopPropagation();
          if (isSel) cm.selected.delete(c.id); else cm.selected.add(c.id);
          renderCardsBody(main);
        } }, isSel ? "✓" : "");
        grid.append(h("div", {
          class: "cm-card" + (isSel ? " sel" : "") + (c.is_deleted ? " deleted" : ""),
          style: `--rc:${rankColor(c.rarity)}`,
          onclick: () => openCardEditor(c.id, idx, main)
        },
          h("div", { class: "cm-card-art" }, imgEl(c.img, "", c.name || c.character_name)),
          chk,
          h("div", { class: "cm-rk" }, c.rarity),
          h("div", { class: "cm-info" },
            h("b", {}, c.name || c.character_name),
            h("small", {}, `${(c.anime || c.anime_name) ? (c.anime || c.anime_name) + " · " : ""}${c.owners_count ?? c.owner_count ?? 0} egasi`)
          )
        ));
      });
      nodes.push(grid);
    } else {
      const tbl = h("table", { class: "cm-table" },
        h("thead", {}, h("tr", {},
          h("th", {}, ""), h("th", {}, "Karta"), h("th", {}, "Anime"), h("th", {}, "Rank"),
          h("th", {}, "Narx"), h("th", {}, "Drop"), h("th", {}, "Egasi")
        )),
        h("tbody", {}, ...cm.cards.map((c, idx) =>
          h("tr", { onclick: () => openCardEditor(c.id, idx, main) },
            h("td", {}, imgEl(c.img, "", c.name || c.character_name)),
            h("td", {}, h("b", {}, c.name || c.character_name)),
            h("td", {}, c.anime || c.anime_name),
            h("td", { style: `color:${rankColor(c.rarity)};font-weight:700` }, c.rarity),
            h("td", { class: "adm-num" }, fmtNum(c.base_value)),
            h("td", { class: "adm-num" }, `${c.dropped_count || 0}/${c.drop_limit || "∞"}`),
            h("td", { class: "adm-num" }, String(c.owners_count ?? c.owner_count ?? 0))
          )
        ))
      );
      nodes.push(h("div", { class: "cm-table-wrap" }, tbl));
    }

    // Direct Page Jump Pager
    const jumpIn = h("input", { class: "adm-input adm-num", type: "number", min: 1, max: cm.pages, value: cm.page });
    jumpIn.addEventListener("keydown", e => {
      if (e.key === "Enter") {
        const target = Math.max(1, Math.min(cm.pages, Number(jumpIn.value || 1)));
        cm.page = target;
        loadCards(main);
      }
    });
    nodes.push(h("div", { class: "cm-pager" },
      h("button", { class: "adm-btn ghost sm", disabled: cm.page <= 1, onclick: () => { cm.page--; loadCards(main); } }, "‹"),
      "Sahifa", jumpIn, `/ ${cm.pages}`,
      h("button", { class: "adm-btn ghost sm", disabled: cm.page >= cm.pages, onclick: () => { cm.page++; loadCards(main); } }, "›")
    ));

    body.replaceChildren(...nodes);
  }

  async function openCardEditor(cardId, idxInPage, main) {
    try {
      const c = await admApi(`/api/admin/cards/${cardId}`);
      const cName = c.name || c.character_name || "";
      const cAnime = c.anime || c.anime_name || "";
      const form = {
        name: cName,
        anime: cAnime,
        media_type: c.media_type || "Anime",
        rarity: c.rarity || "Basic",
        base_value: c.base_value ?? 0,
        drop_limit: c.drop_limit ?? 0,
        drop_weight: c.drop_weight ?? 0,
        aliases: Array.isArray(c.aliases) ? c.aliases.join(", ") : (c.aliases || ""),
        description: c.description || "",
        i18n: c.i18n && typeof c.i18n === "object" ? c.i18n : {},
        is_available: Boolean(c.is_available),
        image_ref: c.image_ref || "",
      };
      const cardPerms = A.meta?.perms || [];
      const canEditPower = Boolean(A.meta?.is_super || cardPerms.some(p => ["*", "cards", "cards.power"].includes(p)));
      const powerInput = h("input", {
        class: "adm-input adm-num", type: "number", min: "0", max: "1000000000",
        value: c.power_override ?? "", placeholder: `Avto: ${fmtNum(c.power_base)}`,
        disabled: !canEditPower,
      });
      const powerControl = h("div", {},
        powerInput,
        canEditPower ? h("button", { class: "adm-btn ghost sm", type: "button", onclick: async () => {
          const value = powerInput.value === "" ? null : Number(powerInput.value);
          if (value !== null && (!Number.isInteger(value) || value < 0 || value > 1000000000)) {
            return notify("Kuch 0 dan 1 000 000 000 gacha butun son bo‘lishi kerak.");
          }
          try {
            const result = await admApi(`/api/admin/cards/${cardId}`, "PUT", {power_override: value});
            const updated = result.card;
            powerField.querySelector(".adm-label").textContent =
              `💪 Kuch (Lvl ${updated.power_level}): ${fmtNum(updated.power)} · 1-daraja: ${fmtNum(updated.power_base)}`;
            powerInput.value = updated.power_override ?? "";
            powerInput.placeholder = `Avto: ${fmtNum(updated.power_base)}`;
            notify("Kuch saqlandi ✅");
          } catch (e) { notify(e.message); }
        } }, "💪 Kuchni saqlash (0 — avto)") : null
      );
      const powerField = field(`💪 Kuch (Lvl ${c.power_level}): ${fmtNum(c.power)} · 1-daraja: ${fmtNum(c.power_base)}`, powerControl);
      const preview = imgEl(c.img, "adm-ed-img", cName);
      const replaceFile = h("input", { type: "file", accept: "image/*", hidden: true });
      const nameInput = h("input", { class: "adm-input", value: form.name, oninput: e => { form.name = e.target.value; } });
      const animeInput = h("input", { class: "adm-input", value: form.anime, oninput: e => {
        if (e.target.value !== form.anime) {
          form.anime = e.target.value;
          form.name = "";
          nameInput.value = "";
        }
      } });
      const rankBox = [];
      const rl = fld => { const n = fld; if (isRankless(form.media_type)) n.style.display = "none"; rankBox.push(n); return n; };
      const mediaSelect = h("select", { class: "adm-select", onchange: e => {
        form.media_type = e.target.value;
        rankBox.forEach(n => { n.style.display = isRankless(form.media_type) ? "none" : ""; });
        form.anime = "";
        form.name = "";
        animeInput.value = "";
        nameInput.value = "";
        form.i18n = {};
      } }, ...MEDIA_TYPES.map(m => h("option", { value: m, selected: form.media_type === m }, m)));
      replaceFile.onchange = async () => {
        const f = replaceFile.files?.[0];
        if (!f) return;
        try {
          const fd = new FormData();
          fd.append("file", f);
          const up = await admApi("/api/admin/upload", "POST", fd);
          form.image_ref = up.ref;
          preview.src = up.preview;
          notify("Yangi rasm yuklandi — Saqlash bosing.");
        } catch (e) { notify(e.message); }
      };

      const edGrid = h("div", { class: "adm-ed-grid" },
        h("div", {},
          preview, replaceFile,
          h("button", { class: "adm-btn ghost sm", style: "width:100%;margin-top:8px", onclick: () => replaceFile.click() }, "🖼 Rasmni almashtir")
        ),
        h("div", { class: "adm-form-grid", style: "align-content:start" },
          field("Personaj nomi", nameInput),
          rl(field("Anime", animeInput)),
          field("Media turi", mediaSelect),
          rl(field("Rank", h("select", { class: "adm-select", onchange: e => { form.rarity = e.target.value; } },
            ...A.ranks.map(r => h("option", { value: r.name, selected: form.rarity === r.name }, r.name))
          ))),
          powerField,
          rl(field("Narx", h("input", { class: "adm-input adm-num", type: "number", value: form.base_value, oninput: e => { form.base_value = Number(e.target.value || 0); } }))),
          rl(field("Drop limit", h("input", { class: "adm-input adm-num", type: "number", value: form.drop_limit, oninput: e => { form.drop_limit = Number(e.target.value || 0); } }))),
          rl(field("Vazn (weight)", h("input", { class: "adm-input adm-num", type: "number", value: form.drop_weight, oninput: e => { form.drop_weight = Number(e.target.value || 0); } }))),
          field("Alias", h("input", { class: "adm-input", value: form.aliases, oninput: e => { form.aliases = e.target.value; } })),
          h("div", { style: "grid-column:1/-1" },
            field("Tavsif", h("textarea", { class: "adm-textarea", value: form.description, oninput: e => { form.description = e.target.value; } }))
          ),
          h("div", { style: "grid-column:1/-1" },
            field("EN personaj | anime", h("input", { class: "adm-input", value: `${form.i18n?.en?.character_name || ""}${form.i18n?.en?.character_name || form.i18n?.en?.anime_name ? " | " : ""}${form.i18n?.en?.anime_name || ""}`, oninput: e => {
              form.i18n.en = form.i18n.en || {};
              const parts = e.target.value.split("|").map(x => x.trim());
              form.i18n.en.character_name = parts[0] || "";
              form.i18n.en.anime_name = parts[1] || "";
            } }))
          ),
          h("div", { style: "grid-column:1/-1" },
            field("RU personaj | anime", h("input", { class: "adm-input", value: `${form.i18n?.ru?.character_name || ""}${form.i18n?.ru?.character_name || form.i18n?.ru?.anime_name ? " | " : ""}${form.i18n?.ru?.anime_name || ""}`, oninput: e => {
              form.i18n.ru = form.i18n.ru || {};
              const parts = e.target.value.split("|").map(x => x.trim());
              form.i18n.ru.character_name = parts[0] || "";
              form.i18n.ru.anime_name = parts[1] || "";
            } }))
          ),
          h("div", { style: "grid-column:1/-1" },
            field("EN tavsif", h("textarea", { class: "adm-textarea", value: form.i18n?.en?.description || "", oninput: e => {
              form.i18n.en = form.i18n.en || {};
              form.i18n.en.description = e.target.value;
            } }))
          ),
          h("div", { style: "grid-column:1/-1" },
            field("RU tavsif", h("textarea", { class: "adm-textarea", value: form.i18n?.ru?.description || "", oninput: e => {
              form.i18n.ru = form.i18n.ru || {};
              form.i18n.ru.description = e.target.value;
            } }))
          ),
          h("label", { style: "grid-column:1/-1;display:flex;gap:8px;align-items:center;font-size:13px" },
            h("input", { type: "checkbox", checked: form.is_available, style: "width:auto;margin:0", onchange: e => { form.is_available = e.target.checked; } }),
            "Drop uchun ochiq"
          )
        )
      );

      // Quick actions bar (Give, Event, Auction, Store, Priority, Duplicate, Delete)
      const qActions = h("div", { style: "display:flex;flex-wrap:wrap;gap:6px;margin-top:14px;padding-top:12px;border-top:1px solid var(--adm-line)" },
        h("button", { class: "adm-btn ghost sm", onclick: () => {
          askInput("Kimga berilsin?", "@username yoki Telegram ID", "", async who => {
            const give = async price => {
              try { const r = await admApi(`/api/admin/cards/${cardId}/give`, "POST", { to: who, price }); notify(r.message); }
              catch (e) { notify(e.message); }
            };
            if (!RANKLESS.includes(String(c.media_type || "").toLowerCase())) return give(undefined);
            askInput("Karta narxi (coin)?", "Masalan: 50000", "", async p => {
              const price = Number(String(p).replace(/[ ,]/g, ""));
              if (!Number.isInteger(price) || price <= 0) return notify("Narxni musbat son bilan yozing.");
              give(price);
            });
          });
        } }, "🎁 Userga berish"),
        h("button", { class: "adm-btn ghost sm", onclick: async () => {
          try { const r = await admApi(`/api/admin/cards/${cardId}/drop`, "POST", {}); notify(r.message); }
          catch (e) { notify(e.message); }
        } }, "⏭ Navbatdagi drop"),
        h("button", { class: "adm-btn ghost sm", onclick: () => {
          askInput("Bot do‘koniga narx (coin)", "Narx", String(c.base_value || 1000), async val => {
            const price = Number(val);
            if (!price || price <= 0) return;
            try { const r = await admApi(`/api/admin/cards/${cardId}/store`, "POST", { price }); notify(r.message); }
            catch (e) { notify(e.message); }
          }, "number");
        } }, "🏛 Do‘konga"),
        h("button", { class: "adm-btn ghost sm", onclick: () => {
          const pIn = h("input", { class: "adm-input adm-num", type: "number", value: String(c.base_value || 1000), placeholder: "Boshlang‘ich narx" });
          const hIn = h("input", { class: "adm-input adm-num", type: "number", value: "24", placeholder: "Soat" });
          openDlg("🔨 Auksionga qo‘yish", [field("Boshlang‘ich narx (coin)", pIn), h("div", { style: "height:8px" }), field("Davomiyligi (soat)", hIn)], [
            h("button", { class: "adm-btn ghost sm", onclick: closeDlg }, "Bekor"),
            h("button", { class: "adm-btn gold sm", onclick: async () => {
              const start = Number(pIn.value || 0), hrs = Number(hIn.value || 0);
              if (!start || !hrs) return;
              closeDlg();
              try { const r = await admApi(`/api/admin/cards/${cardId}/auction`, "POST", { start_price: start, hours: hrs }); notify(r.message); }
              catch (e) { notify(e.message); }
            } }, "Boshlash"),
          ]);
        } }, "🔨 Auksionga"),
        h("button", { class: "adm-btn ghost sm", onclick: async () => {
          try {
            const { groups } = await admApi("/api/admin/groups");
            const active = (groups || []).filter(g => g.active && !g.blocked);
            if (!active.length) return notify("Faol guruhlar yo‘q.");
            const sel = h("select", { class: "adm-select" },
              ...active.map(g => h("option", { value: String(g.id) }, `${g.title} (${fmtNum(g.members)})`))
            );
            openDlg("Guruhga hozir tashlash", [field("Guruhni tanlang", sel)], [
              h("button", { class: "adm-btn ghost sm", onclick: closeDlg }, "Bekor"),
              h("button", { class: "adm-btn gold sm", onclick: async () => {
                const gid = Number(sel.value);
                closeDlg();
                try { const r = await admApi(`/api/admin/cards/${cardId}/drop`, "POST", { group_id: gid }); notify(r.message); }
                catch (e) { notify(e.message); }
              } }, "🎁 Tashlash"),
            ]);
          } catch (e) { notify(e.message); }
        } }, "📢 Guruhga drop"),
        h("button", { class: "adm-btn ghost sm", onclick: () => {
          openBatchEventDialog([cardId], [c], () => { loadCards(main); closeDlg(); });
        } }, "🎯 Eventga"),
        h("button", { class: "adm-btn ghost sm", onclick: async () => {
          try { const r = await admApi(`/api/admin/cards/${cardId}/duplicate`, "POST", {}); notify(r.message || "Nusxalandi ✅"); loadCards(main); closeDlg(); }
          catch (e) { notify(e.message); }
        } }, "📄 Nusxalash"),
        c.is_deleted
          ? h("button", { class: "adm-btn ok sm", onclick: async () => {
              const r = await admApi(`/api/admin/cards/${cardId}/restore`, "POST", {});
              notify(r.message); loadCards(main); closeDlg();
            } }, "♻️ Tiklash")
          : h("button", { class: "adm-btn danger sm", onclick: () => {
              openDlg("Kartani o‘chirish", [
                h("p", { style: "font-size:13px;color:#d6d0ef;margin:0" }, "Arxivlash — mavjud egalarida qoladi. Qaytarish (refund) — egalaridan olib tanga qaytariladi.")
              ], [
                h("button", { class: "adm-btn ghost sm", onclick: closeDlg }, "Bekor"),
                h("button", { class: "adm-btn danger sm", onclick: async () => {
                  const r = await admApi(`/api/admin/cards/${cardId}/delete`, "POST", { mode: "refund" });
                  notify(`${r.message} (Refund: ${r.affected})`); loadCards(main); closeDlg();
                } }, "💰 Refund bilan"),
                h("button", { class: "adm-btn danger sm", onclick: async () => {
                  const r = await admApi(`/api/admin/cards/${cardId}/delete`, "POST", { mode: "archive" });
                  notify(r.message); loadCards(main); closeDlg();
                } }, "🗑 Arxivlash"),
              ]);
            } }, "🗑 O‘chirish")
      );

      // Owners preview
      const ownersBox = (c.owners && c.owners.length)
        ? h("div", { style: "margin-top:12px;font-size:12.5px;color:#a49dca" },
            h("b", { style: "color:#fff;display:block;margin-bottom:4px" }, `Egalari (${c.owners_count ?? c.owners.length}):`),
            c.owners.slice(0, 15).map(o => `${o.username ? "@" + o.username : o.name} (${o.level}lvl)`).join(" · ")
          )
        : null;

      // Prev / Next preserving active filter & page!
      const prevBtn = h("button", { class: "adm-btn ghost sm", disabled: idxInPage <= 0, onclick: () => {
        const prevCard = A.cm.cards[idxInPage - 1];
        if (prevCard) openCardEditor(prevCard.id, idxInPage - 1, main);
      } }, "‹ Oldingi");
      const nextBtn = h("button", { class: "adm-btn ghost sm", disabled: idxInPage >= A.cm.cards.length - 1, onclick: () => {
        const nextCard = A.cm.cards[idxInPage + 1];
        if (nextCard) openCardEditor(nextCard.id, idxInPage + 1, main);
      } }, "Keyingi ›");
      const saveBtn = h("button", { class: "adm-btn ok", onclick: async () => {
        saveBtn.disabled = true;
        try {
          await admApi(`/api/admin/cards/${cardId}`, "PUT", form);
          haptic("ok");
          notify("Saqlandi ✅");
          loadCards(main);
        } catch (e) { notify(e.message); }
        saveBtn.disabled = false;
      } }, "💾 Saqlash");

      openDlg(`#${c.id} · ${cName}`, [edGrid, qActions, ownersBox], [h("div", { style: "display:flex;gap:6px" }, prevBtn, nextBtn), saveBtn]);
    } catch (e) {
      notify(e.message);
    }
  }

  function field(label, control) {
    return h("div", { class: "adm-field" }, h("label", { class: "adm-label" }, label), control);
  }

  function prettySettingLabel(key) {
    const labels = {
      enabled: "Yoqilgan",
      min_amount: "Minimal summa",
      daily_limit: "Kunlik limit",
      fee_percent: "Komissiya foizi",
      drop_probability: "Tushish ehtimoli",
      drop_limit: "Drop limiti",
      base_value: "Bazaviy qiymat",
      per_member: "Har a'zo uchun",
      per_member_coins: "A'zo uchun coin",
      flat_coins: "Bir martalik coin",
      min_members: "Minimal a'zolar",
      give_epic_card: "Epic karta berish",
      inviter_coins: "Taklif qilgan foydalanuvchi",
      invitee_coins: "Taklif qilingan foydalanuvchi",
      base_power: "Bazaviy kuch",
      win_coins: "G'alaba coin",
      daily_limit_games: "Kunlik o'yin limiti",
      max_level: "Maksimal daraja",
      coin_cost_factor: "Daraja narxi omili",
      dup_refund_percent: "Dublikat qaytim foizi",
      bot_sell_level_bonus_pct: "Bot sotuv daraja bonusi",
      stars_per_level: "Daraja boshiga Stars",
      stars_max_level: "Stars maksimal daraja",
      power_step: "Daraja kuchi o‘sishi",
    };
    return labels[key] || String(key)
      .replace(/_/g, " ")
      .replace(/\b\w/g, ch => ch.toUpperCase());
  }

  /* ==================== 4. USERS MANAGER ==================== */
  async function renderUsers(main) {
    const qIn = h("input", { class: "adm-input", placeholder: "Ism, @username yoki Telegram ID...", value: A.users.q });
    const fSel = h("select", { class: "adm-select", style: "width:auto", onchange: e => { A.users.filter = e.target.value; A.users.page = 1; loadUsers(); } },
      ...[ ["all", "Barchasi"], ["vip", "VIP"], ["banned", "Bloklangan"], ["frozen", "Muzlatilgan"] ].map(([v, l]) => h("option", { value: v, selected: A.users.filter === v }, l))
    );
    let t;
    qIn.oninput = () => { A.users.q = qIn.value; A.users.page = 1; clearTimeout(t); t = setTimeout(loadUsers, 280); };
    const listBox = h("div", { id: "admUsersList", class: "adm-list" });
    const pagerBox = h("div", { class: "cm-pager" });
    main.replaceChildren(
      h("div", { class: "adm-section-head" }, h("div", {}, h("h3", {}, "Foydalanuvchilar"), h("p", {}, "Balans, VIP, bloklash, muzlatish va shaxsiy xabar."))),
      h("div", { style: "display:flex;gap:8px;margin-bottom:12px" }, qIn, fSel),
      listBox, pagerBox
    );
    async function loadUsers() {
      listBox.replaceChildren(h("div", { class: "adm-empty" }, "Yuklanmoqda..."));
      try {
        const d = await admApi(`/api/admin/users?q=${encodeURIComponent(A.users.q)}&status=${A.users.filter}&page=${A.users.page}`);
        const users = d.users || [];
        const pages = Number(d.pages || 1);
        if (!users.length) {
          pagerBox.replaceChildren();
          return listBox.replaceChildren(h("div", { class: "adm-empty" }, "Foydalanuvchi topilmadi."));
        }
        listBox.replaceChildren(...users.map(u =>
          h("div", { class: "adm-row adm-person" },
            imgEl(u.avatar, "adm-avatar", u.name || "?"),
            h("div", { class: "adm-row-main" },
              h("b", {}, u.name),
              h("small", {}, `${u.username ? "@" + u.username + " · " : ""}ID ${u.tg_id}`),
              h("div", { class: "adm-badges" },
                badge(`🪙 ${fmtNum(u.coins)}`), badge(`🎴 ${u.cards} (${u.unique} xil)`), badge(`⭐ ${u.level}-daraja`),
                u.locked ? badge(`🔒 ${fmtNum(u.locked)}`) : null,
                u.vip ? badge(`💎 ${u.vip_tier || "VIP"}`, "gold") : null,
                u.frozen ? badge("❄️ Muzlatilgan", "cyan") : null,
                u.banned ? badge("🚫 Bloklangan", "rose") : null
              ),
              u.last_activity ? h("small", {}, `Oxirgi faollik: ${u.last_activity.slice(0, 16).replace("T", " ")}`) : null
            ),
            h("div", { class: "adm-row-actions" },
              h("button", { class: "adm-btn ghost sm", onclick: () => {
                askInput(`${u.name} — coin o‘zgartirish`, "+ qo‘shish / - ayirish", "1000", async val => {
                  const amt = Number(val);
                  if (!amt) return;
                  const r = await admApi(`/api/admin/users/${u.id}/action`, "POST", { action: "coins", delta: amt });
                  notify(r.message); loadUsers();
                }, "number");
              } }, "🪙 Coin"),
              h("button", { class: u.vip ? "adm-btn gold sm" : "adm-btn ghost sm", onclick: () => {
                if (u.vip) {
                  openDlg(`${u.name} — VIP boshqaruvi`, [h("p", { style: "margin:0;color:#d6d0ef;font-size:13px" }, `Joriy status: ${u.vip_tier || "VIP"}`)], [
                    h("button", { class: "adm-btn danger sm", onclick: async () => {
                      closeDlg();
                      const r = await admApi(`/api/admin/users/${u.id}/action`, "POST", { action: "revoke_vip" });
                      notify(r.message); loadUsers();
                    } }, "VIP olish"),
                    h("button", { class: "adm-btn ok sm", onclick: async () => {
                      closeDlg();
                      const r = await admApi(`/api/admin/users/${u.id}/action`, "POST", { action: "vip", tier: u.vip_tier || "Gold", days: 30 });
                      notify(r.message); loadUsers();
                    } }, "+30 kun"),
                  ]);
                } else {
                  const tSel = h("select", { class: "adm-select" },
                    ...["Silver", "Gold", "Diamond"].map(x => h("option", { value: x, selected: x === "Gold" }, x))
                  );
                  const dIn = h("input", { class: "adm-input adm-num", type: "number", value: "30" });
                  openDlg(`${u.name} — VIP berish`, [field("Daraja", tSel), h("div", { style: "height:8px" }), field("Kun", dIn)], [
                    h("button", { class: "adm-btn ghost sm", onclick: closeDlg }, "Bekor"),
                    h("button", { class: "adm-btn gold sm", onclick: async () => {
                      closeDlg();
                      const r = await admApi(`/api/admin/users/${u.id}/action`, "POST", { action: "vip", tier: tSel.value, days: Number(dIn.value || 30) });
                      notify(r.message); loadUsers();
                    } }, "Berish"),
                  ]);
                }
              } }, "💎 VIP"),
              h("button", { class: "adm-btn ghost sm", onclick: () => {
                askInput(`${u.name} ga xabar`, "Xabar matni...", "", async txt => {
                  const r = await admApi(`/api/admin/users/${u.id}/action`, "POST", { action: "message", text: txt });
                  notify(r.message);
                });
              } }, "✉️ Xabar"),
              h("button", { class: "adm-btn ghost sm", onclick: async () => {
                const r = await admApi(`/api/admin/users/${u.id}/action`, "POST", { action: u.frozen ? "unfreeze" : "freeze" });
                notify(r.message); loadUsers();
              } }, u.frozen ? "🔥 Eritish" : "❄️ Muzlatish"),
              h("button", { class: u.banned ? "adm-btn ok sm" : "adm-btn danger sm", onclick: async () => {
                const r = await admApi(`/api/admin/users/${u.id}/action`, "POST", { action: u.banned ? "unban" : "ban" });
                notify(r.message); loadUsers();
              } }, u.banned ? "Ochish" : "Ban")
            )
          )
        ));
        pagerBox.replaceChildren(
          h("button", { class: "adm-btn ghost sm", disabled: A.users.page <= 1, onclick: () => { A.users.page--; loadUsers(); } }, "‹"),
          `${A.users.page} / ${pages} (${fmtNum(d.total || 0)})`,
          h("button", { class: "adm-btn ghost sm", disabled: A.users.page >= pages, onclick: () => { A.users.page++; loadUsers(); } }, "›")
        );
      } catch (e) { listBox.replaceChildren(h("div", { class: "adm-empty" }, e.message)); }
    }
    loadUsers();
  }

  /* ==================== 5. MARKET / AUCTIONS / EVENTS / STORE ==================== */
  async function renderMarket(main) {
    const tabs = [["listings", "Bozor"], ["auctions", "Auksion"], ["events", "Event"], ["store", "Bot do‘koni"]];
    const bar = h("div", { class: "adm-subtabs" }, ...tabs.map(([k, l]) =>
      h("button", { class: A.mktTab === k ? "on" : "", onclick: () => { A.mktTab = k; renderMarket(main); } }, l)
    ));
    const listBox = h("div", { class: "adm-list" }, h("div", { class: "adm-empty" }, "Yuklanmoqda..."));
    main.replaceChildren(
      h("div", { class: "adm-section-head" }, h("div", {}, h("h3", {}, "Bozor, Auksion va Eventlar"))),
      bar, listBox
    );
    try {
      const d = await admApi("/api/admin/market");
      const items = d[A.mktTab] || [];
      if (!items.length) return listBox.replaceChildren(h("div", { class: "adm-empty" }, "Faol yozuv yo‘q."));
      listBox.replaceChildren(...items.map(it =>
        h("div", { class: "adm-row" },
          it.img ? imgEl(it.img, "adm-row-thumb", it.name || it.card || "Carta") : null,
          h("div", { class: "adm-row-main" },
            h("b", {}, `${it.name || it.card || "#" + it.id}`),
          h("small", { class: "adm-num" }, `${fmtNum(it.price || it.coins || 0)} 🪙${it.stars ? ` · ${fmtNum(it.stars)} ⭐` : ""}${it.seller ? ` · ${it.seller}` : ""}${it.bids !== undefined ? ` · ${it.bids} stavka` : ""}${it.sold !== undefined ? ` · ${it.sold}/${it.total}` : ""}${it.target ? ` · ${it.target}` : ""}`)
          ),
          h("div", { class: "adm-row-actions" },
            A.mktTab === "auctions" ? h("button", { class: "adm-btn ok sm", onclick: async () => {
              await admApi("/api/admin/market/action", "POST", { kind: "auction", action: "finalize", id: it.id });
              notify("Yakunlandi ✅"); renderMarket(main);
            } }, "Yakunlash") : null,
            h("button", { class: "adm-btn danger sm", onclick: async () => {
              const kind = A.mktTab === "listings" ? "listing" : A.mktTab === "auctions" ? "auction" : A.mktTab === "events" ? "event" : "store";
              await admApi("/api/admin/market/action", "POST", { kind, action: "cancel", id: it.id });
              notify("Bekor qilindi ✅"); renderMarket(main);
            } }, "Bekor")
          )
        )
      ));
    } catch (e) { listBox.replaceChildren(h("div", { class: "adm-empty" }, e.message)); }
  }

  /* ==================== 6. SETTINGS & RANKS ==================== */
  async function renderSettings(main) {
    const tabs = [
      ["ranks", "Ranklar"], ["drop_rules", "Drop"], ["coin_gift", "Coin sovg‘a"],
      ["daily_bonus", "Kunlik"], ["referral", "Referal"], ["commissions", "Komissiya"],
      ["bot_store", "Do‘kon"], ["merge", "🔮 Birlashtirish"], ["card_level", "Daraja"],
      ["passive_income", "Daromad"],
      ["group_reward", "Guruh bonusi"], ["battle", "Jang"], ["games", "O‘yinlar"],
      ["welcome_text", "Salomlashish"], ["maintenance", "Texnik"]
    ];
    const bar = h("div", { class: "adm-subtabs" }, ...tabs.map(([k, l]) =>
      h("button", { class: A.setTab === k ? "on" : "", onclick: () => { A.setTab = k; renderSettings(main); } }, l)
    ));
    const body = h("div", { class: "adm-panel" }, h("div", { class: "adm-empty" }, "Yuklanmoqda..."));
    main.replaceChildren(
      h("div", { class: "adm-section-head" }, h("div", {}, h("h3", {}, "Sozlamalar va Iqtisodiyot"))),
      bar, body
    );

    if (A.setTab === "ranks") {
      try {
        const d = await admApi("/api/admin/ranks");
        const ranks = d.ranks || [];
        const rows = ranks.map(rk => {
          const name = h("input", { class: "adm-input", value: rk.name || "", style: "min-width:110px" });
          const emoji = h("input", { class: "adm-input", value: rk.emoji || "⭐", style: "width:54px;text-align:center" });
          const prob = h("input", { class: "adm-input adm-num", type: "number", value: rk.drop_probability ?? 0, style: "width:68px" });
          const lim = h("input", { class: "adm-input adm-num", type: "number", value: rk.drop_limit ?? 1, style: "width:64px" });
          const val = h("input", { class: "adm-input adm-num", type: "number", value: rk.base_value ?? 1000, style: "width:92px" });
          const mult = h("input", { class: "adm-input adm-num", type: "number", min: "0", step: "0.05", value: rk.drop_mult ?? 0, style: "width:72px" });
          return h("div", { class: "adm-row" },
            h("div", { class: "adm-row-main" },
              h("b", { style: `color:${rankColor(rk.name)}` }, `${rk.emoji || "⭐"} ${rk.name}`),
              h("small", {}, `Ehtimol % · Tushish limiti · Coin · Drop ko‘paytiruvchi`)
            ),
            h("div", { class: "adm-row-actions", style: "align-items:center;flex-wrap:wrap" },
              emoji, name, prob, lim, val, mult,
              h("button", { class: "adm-btn ok sm", title: "Saqlash", onclick: async () => {
                try {
                  await admApi("/api/admin/ranks", "POST", {
                    action: "edit", rank_name: rk.name, new_name: name.value.trim(),
                    emoji: emoji.value.trim(), order: Number(rk.order),
                    drop_probability: Number(prob.value), drop_limit: Number(lim.value),
                    base_value: Number(val.value), drop_mult: Number(mult.value)
                  });
                  notify("Rank yangilandi ✅"); renderSettings(main);
                } catch (e) { notify(e.message); }
              } }, "💾"),
              ranks.length > 1 ? h("button", { class: "adm-btn danger sm", title: "O‘chirish", onclick: async () => {
                try {
                  await admApi("/api/admin/ranks", "POST", { action: "delete", name: rk.name });
                  notify(`${rk.name} o‘chirildi.`); renderSettings(main);
                } catch (e) { notify(e.message); }
              } }, "🗑") : null
            )
          );
        });
        body.replaceChildren(
          h("div", { style: "display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;margin-bottom:10px" },
            h("b", {}, `Rank tizimi (${ranks.length} ta)`),
            h("div", { style: "display:flex;gap:6px" },
              h("button", { class: "adm-btn gold sm", onclick: () => {
                const nm = h("input", { class: "adm-input", placeholder: "Rank nomi (masalan: Immortal)" });
                const em = h("input", { class: "adm-input", value: "✨" });
                const pr = h("input", { class: "adm-input adm-num", type: "number", value: "2" });
                const lm = h("input", { class: "adm-input adm-num", type: "number", value: "1" });
                const bv = h("input", { class: "adm-input adm-num", type: "number", value: "15000" });
                openDlg("➕ Yangi rank qo‘shish", [
                  field("Nomi", nm), h("div", { style: "height:6px" }),
                  field("Emoji", em), h("div", { style: "height:6px" }),
                  field("Drop ehtimoli (%)", pr), h("div", { style: "height:6px" }),
                  field("Drop limit", lm), h("div", { style: "height:6px" }),
                  field("Bazaviy qiymat", bv),
                ], [
                  h("button", { class: "adm-btn ghost sm", onclick: closeDlg }, "Bekor"),
                  h("button", { class: "adm-btn ok sm", onclick: async () => {
                    if (!nm.value.trim()) return;
                    closeDlg();
                    try {
                      await admApi("/api/admin/ranks", "POST", { action: "add", name: nm.value.trim(), emoji: em.value.trim(), drop_probability: Number(pr.value), drop_limit: Number(lm.value), base_value: Number(bv.value) });
                      notify("Yangi rank qo‘shildi ✅"); renderSettings(main);
                    } catch (e) { notify(e.message); }
                  } }, "Qo‘shish"),
                ]);
              } }, "➕ Yangi"),
              h("button", { class: "adm-btn ghost sm", onclick: async () => {
                await admApi("/api/admin/ranks", "POST", { action: "normalize" });
                notify("100% ga normallashtirildi ✅"); renderSettings(main);
              } }, "⚖️ 100%")
            )
          ),
          h("div", { class: "adm-list" }, ...rows)
        );
      } catch (e) { body.replaceChildren(h("div", { class: "adm-empty" }, e.message)); }
      return;
    }

    try {
      const all = await admApi("/api/admin/settings");
      if (A.setTab === "merge") {
        const rankData = await admApi("/api/admin/ranks");
        const level = all.card_level || {};
        const edited = {
          merge_enabled: Boolean(level.merge_enabled),
          merge_daily_limit: Number(level.merge_daily_limit ?? 5),
          merge_count: Number(level.merge_count ?? 3),
          merge_pairs: { ...(level.merge_pairs || {}) }
        };
        const enabled = h("input", {
          type: "checkbox", checked: edited.merge_enabled,
          style: "width:auto;margin:0", onchange: e => { edited.merge_enabled = e.target.checked; }
        });
        const daily = h("input", {
          class: "adm-input adm-num", type: "number", min: "0", max: "50",
          value: edited.merge_daily_limit,
          oninput: e => { edited.merge_daily_limit = Number(e.target.value || 0); }
        });
        const fallback = h("input", {
          class: "adm-input adm-num", type: "number", min: "2", max: "20",
          value: edited.merge_count,
          oninput: e => { edited.merge_count = Number(e.target.value || 2); }
        });
        const ranks = (rankData.ranks || []).slice().sort((a, b) => Number(a.order || 99) - Number(b.order || 99));
        const pairRows = ranks.slice(0, -1).map((rank, index) => {
          const next = ranks[index + 1];
          const order = Number(rank.order || index + 1);
          const key = `merge_cost_${order}`;
          edited[key] = Number(level[key] ?? edited.merge_count);
          const pairOn = h("input", {
            type: "checkbox", checked: Boolean(edited.merge_pairs[String(order)] ?? true),
            style: "width:auto;margin:0",
            onchange: e => { edited.merge_pairs[String(order)] = e.target.checked; }
          });
          const cost = h("input", {
            class: "adm-input adm-num", type: "number", min: "0", max: "20",
            value: edited[key], style: "width:84px",
            oninput: e => { edited[key] = Number(e.target.value || 0); }
          });
          return h("div", { class: "adm-row" },
            h("label", { style: "display:flex;align-items:center;gap:8px;font-weight:800" },
              pairOn, `${rank.emoji || "⭐"} ${rank.name} → ${next.emoji || "⭐"} ${next.name}`),
            h("div", { style: "display:flex;align-items:center;gap:7px" }, cost, h("small", {}, "ta karta"))
          );
        });
        const save = h("button", { class: "adm-btn ok", style: "margin-top:12px", onclick: async () => {
          try {
            await admApi("/api/admin/settings", "POST", { section: "card_level", data: edited });
            haptic("ok"); notify("Birlashtirish sozlamalari saqlandi ✅"); renderSettings(main);
          } catch (e) { notify(e.message); }
        } }, "💾 Birlashtirishni saqlash");
        body.replaceChildren(
          h("div", { class: "adm-settings-note" },
            "Kunlik limitni 0 qilsangiz cheklov o‘chadi. Rank o‘tishidagi kartalar sonini 0 qilsangiz, shu o‘tish o‘chadi."
          ),
          h("div", { class: "adm-form-grid", style: "margin:12px 0" },
            h("label", { style: "display:flex;align-items:center;gap:8px;padding:10px;font-weight:800" }, enabled, "Birlashtirish tizimi"),
            field("Kuniga ruxsat (0 = cheklovsiz)", daily),
            field("Standart karta soni", fallback)
          ),
          h("div", { class: "adm-list" }, ...pairRows),
          save
        );
        return;
      }
      if (A.setTab === "welcome_text") {
        const ta = h("textarea", { class: "adm-textarea", style: "min-height:140px", value: String(all.welcome_text || "") });
        const saveBtn = h("button", { class: "adm-btn ok", style: "margin-top:10px", onclick: async () => {
          await admApi("/api/admin/settings", "POST", { section: "welcome_text", data: ta.value });
          haptic("ok"); notify("Salomlashish matni saqlandi ✅");
        } }, "💾 Saqlash");
        body.replaceChildren(field("Bot /start salomlashish matni", ta), saveBtn);
        return;
      }
      if (A.setTab === "commissions") {
        const comm = all.commissions || {};
        const edited = JSON.parse(JSON.stringify(comm));
        const rows = Object.entries(edited).map(([key, obj]) => {
          if (!obj || typeof obj !== "object") return null;
          const chk = h("input", { type: "checkbox", checked: Boolean(obj.enabled), style: "width:auto;margin:0", onchange: e => { obj.enabled = e.target.checked; } });
          const pct = h("input", { class: "adm-input adm-num", type: "number", value: Number(obj.percent || 0), style: "width:80px", oninput: e => { obj.percent = Number(e.target.value || 0); } });
          return h("div", { class: "adm-row" },
            h("label", { style: "display:flex;align-items:center;gap:8px;font-weight:700" }, chk, prettySettingLabel(key)),
            h("div", { style: "display:flex;align-items:center;gap:6px" }, pct, "%")
          );
        }).filter(Boolean);
        const saveBtn = h("button", { class: "adm-btn ok", style: "margin-top:12px", onclick: async () => {
          await admApi("/api/admin/settings", "POST", { section: "commissions", data: edited });
          haptic("ok"); notify("Komissiyalar saqlandi ✅");
        } }, "💾 Saqlash");
        body.replaceChildren(h("div", { class: "adm-list" }, ...rows), saveBtn);
        return;
      }
      const sec = all[A.setTab] || {};
      const edited = { ...sec };
      const grid = h("div", { class: "adm-form-grid" });
      for (const [k, v] of Object.entries(sec)) {
        if (A.setTab === "card_level" && (k.startsWith("merge_") || k.startsWith("_"))) continue;
        if (typeof v === "boolean") {
          const chk = h("input", { type: "checkbox", checked: v, style: "width:auto;margin:0", onchange: e => { edited[k] = e.target.checked; } });
          grid.append(h("label", { style: "display:flex;align-items:center;gap:8px;padding:10px;border-radius:12px;background:rgba(255,255,255,.04);border:1px solid var(--adm-line);font-size:13px" }, chk, prettySettingLabel(k)));
        } else if (typeof v === "number" || typeof v === "string") {
          grid.append(field(prettySettingLabel(k), h("input", {
            class: "adm-input" + (typeof v === "number" ? " adm-num" : ""),
            type: typeof v === "number" ? "number" : "text",
            value: v,
            oninput: e => { edited[k] = typeof v === "number" ? Number(e.target.value || 0) : e.target.value; }
          })));
        }
      }
      const saveBtn = h("button", { class: "adm-btn ok", style: "margin-top:12px", onclick: async () => {
        await admApi("/api/admin/settings", "POST", { section: A.setTab, data: edited });
        haptic("ok"); notify("Sozlamalar saqlandi ✅");
      } }, "💾 Saqlash");
      body.replaceChildren(grid, saveBtn);
    } catch (e) { body.replaceChildren(h("div", { class: "adm-empty" }, e.message)); }
  }

  /* ==================== 7. GROUPS ==================== */
  function badge(text, tone) {
    return h("span", { class: "adm-badge" + (tone ? " " + tone : "") }, text);
  }

  async function renderGroups(main) {
    let all = [];
    let filter = "all";
    const listBox = h("div", { class: "adm-list" }, h("div", { class: "adm-empty" }, "Yuklanmoqda..."));
    const summary = h("div", { class: "adm-badges", style: "margin-bottom:10px" });
    const qIn = h("input", { class: "adm-input", placeholder: "Guruh nomi, @username yoki ID..." });
    const fSel = h("select", { class: "adm-select", style: "width:auto" },
      ...[["all", "Barchasi"], ["active", "Faol"], ["inactive", "Nofaol"], ["blocked", "Bloklangan"], ["off", "Drop o‘chiq"]]
        .map(([v, l]) => h("option", { value: v }, l)));
    qIn.oninput = () => draw();
    fSel.onchange = () => { filter = fSel.value; draw(); };
    main.replaceChildren(
      h("div", { class: "adm-section-head" }, h("div", {}, h("h3", {}, "Guruhlar"), h("p", {}, "Drop, avto-rejim, limit, bloklash va hozir tashlash."))),
      summary,
      h("div", { style: "display:flex;gap:8px;margin-bottom:12px" }, qIn, fSel),
      listBox
    );

    async function act(g, action, extra) {
      try {
        const r = await admApi(`/api/admin/groups/${g.id}/action`, "POST", { action, ...(extra || {}) });
        notify(r.message);
        if (action !== "drop_now") await load();
      } catch (e) { notify(e.message); }
    }

    function row(g) {
      return h("div", { class: "adm-row adm-person" },
        imgEl(g.avatar, "adm-avatar", g.title),
        h("div", { class: "adm-row-main" },
          h("b", {}, g.title),
          h("small", {}, g.username ? "@" + g.username : `ID ${g.chat_id}`),
          h("div", { class: "adm-badges" },
            badge(`👥 ${fmtNum(g.members)}`), badge(`📦 ${g.daily_limit}/kun`),
            badge(g.auto_drop ? "🤖 Avto" : "✋ Qo‘lda"),
            badge(g.drop_enabled ? "Drop yoqiq" : "Drop o‘chiq", g.drop_enabled ? "cyan" : ""),
            g.active ? null : badge("Nofaol", "gold"),
            g.blocked ? badge("🚫 Bloklangan", "rose") : null
          )
        ),
        h("div", { class: "adm-row-actions" },
          h("button", { class: "adm-btn gold sm", onclick: () => act(g, "drop_now") }, "🎁 Tashlash"),
          h("button", { class: "adm-btn ghost sm", onclick: () => act(g, "toggle_drop") }, g.drop_enabled ? "⏸ Drop o‘chirish" : "▶️ Drop yoqish"),
          h("button", { class: "adm-btn ghost sm", onclick: () => act(g, "toggle_auto") }, g.auto_drop ? "✋ Qo‘lda rejim" : "🤖 Avto rejim"),
          h("button", { class: "adm-btn ghost sm", onclick: () => {
            askInput(`${g.title} — kunlik limit`, "Limit (0–500)", String(g.daily_limit || 5), async val => {
              const l = Number(val);
              if (!Number.isFinite(l) || l < 0) return;
              await act(g, "set_limit", { limit: l });
            }, "number");
          } }, "📦 Limit"),
          h("button", { class: g.blocked ? "adm-btn ok sm" : "adm-btn danger sm", onclick: () => act(g, "toggle_block") }, g.blocked ? "Blokdan ochish" : "Bloklash")
        )
      );
    }

    function draw() {
      const q = qIn.value.trim().toLowerCase().replace(/^@/, "");
      const shown = all.filter(g =>
        (!q || `${g.title} ${g.username} ${g.chat_id}`.toLowerCase().includes(q)) &&
        (filter === "all" || (filter === "active" && g.active) || (filter === "inactive" && !g.active) ||
          (filter === "blocked" && g.blocked) || (filter === "off" && !g.drop_enabled)));
      if (!shown.length) return listBox.replaceChildren(h("div", { class: "adm-empty" }, "Guruh topilmadi."));
      listBox.replaceChildren(...shown.map(row));
    }

    async function load() {
      try {
        const { groups } = await admApi("/api/admin/groups");
        all = groups || [];
        summary.replaceChildren(
          badge(`Jami: ${all.length}`), badge(`Faol: ${all.filter(g => g.active).length}`, "cyan"),
          badge(`A‘zolar: ${fmtNum(all.reduce((n, g) => n + (g.members || 0), 0))}`),
          badge(`Bloklangan: ${all.filter(g => g.blocked).length}`, "rose"));
        draw();
      } catch (e) { listBox.replaceChildren(h("div", { class: "adm-empty" }, e.message)); }
    }
    await load();
  }

  /* ==================== 8. SUPPORT TICKETS ==================== */
  async function renderSupport(main) {
    const listBox = h("div", { class: "adm-list" }, h("div", { class: "adm-empty" }, "Yuklanmoqda..."));
    main.replaceChildren(h("div", { class: "adm-section-head" }, h("div", {}, h("h3", {}, "Murojaatlar"), h("p", {}, "Javob foydalanuvchiga Telegram DM orqali boradi."))), listBox);
    try {
      const { tickets } = await admApi("/api/admin/support");
      if (!tickets?.length) return listBox.replaceChildren(h("div", { class: "adm-empty" }, "Murojaatlar yo‘q."));
      listBox.replaceChildren(...tickets.map(t =>
        h("div", { class: "adm-row", style: "cursor:pointer", onclick: () => openTicket(t.id, main) },
          h("div", { class: "adm-row-main" },
            h("b", {}, `#${t.id} · ${t.subject}`),
            h("small", {}, `${t.status} · ${(t.at || "").slice(0, 16).replace("T", " ")}`)
          ),
          h("button", { class: "adm-btn ghost sm" }, "Ochish")
        )
      ));
    } catch (e) { listBox.replaceChildren(h("div", { class: "adm-empty" }, e.message)); }
  }

  async function openTicket(tid, main) {
    const d = await admApi(`/api/admin/support/${tid}`);
    const chat = h("div", { class: "adm-chat" },
      ...(d.messages || []).map(m => h("div", { class: "adm-msg " + (m.mine ? "admin" : "user") }, m.text))
    );
    const replyIn = h("textarea", { class: "adm-textarea", placeholder: "Javobingiz..." });
    const sendBtn = h("button", { class: "adm-btn ok", onclick: async () => {
      if (replyIn.value.trim().length < 2) return;
      await admApi(`/api/admin/support/${tid}`, "POST", { text: replyIn.value.trim() });
      notify("Javob yuborildi ✅");
      openTicket(tid, main);
    } }, "📨 Yuborish");
    const closeBtn = h("button", { class: "adm-btn danger sm", onclick: async () => {
      await admApi(`/api/admin/support/${tid}`, "POST", { action: "close" });
      notify("Murojaat yopildi."); closeDlg(); renderSupport(main);
    } }, "Yopish");
    openDlg(`#${d.id} · ${d.subject}`, [chat, replyIn], [closeBtn, sendBtn]);
  }

  /* ==================== 9. HISTORY ==================== */
  async function renderHistory(main) {
    const bar = h("div", { class: "adm-subtabs" },
      h("button", { class: A.histKind === "actions" ? "on" : "", onclick: () => { A.histKind = "actions"; renderHistory(main); } }, "Admin amallari"),
      h("button", { class: A.histKind === "tx" ? "on" : "", onclick: () => { A.histKind = "tx"; renderHistory(main); } }, "Tanga tarixi")
    );
    const listBox = h("div", { class: "adm-list" }, h("div", { class: "adm-empty" }, "Yuklanmoqda..."));
    main.replaceChildren(h("div", { class: "adm-section-head" }, h("div", {}, h("h3", {}, "Tarix va audit"))), bar, listBox);
    try {
      const { items } = await admApi(`/api/admin/history?kind=${A.histKind}`);
      if (!items?.length) return listBox.replaceChildren(h("div", { class: "adm-empty" }, "Tarix bo‘sh."));
      listBox.replaceChildren(...items.map(it =>
        h("div", { class: "adm-row" },
          h("div", { class: "adm-row-main" },
            A.histKind === "tx"
              ? h("b", {}, `${it.user} · ${it.type} (${it.amount >= 0 ? "+" : ""}${fmtNum(it.amount)} 🪙)`)
              : h("b", {}, `${it.action} · ${it.target}`),
            h("small", {}, `${it.desc || `Admin ${it.admin_id}`} · ${(it.at || "").slice(0, 16).replace("T", " ")}`)
          )
        )
      ));
    } catch (e) { listBox.replaceChildren(h("div", { class: "adm-empty" }, e.message)); }
  }

  /* ==================== 10. BROADCAST ==================== */
  function renderBroadcast(main) {
    let target = "all";
    const textIn = h("textarea", { class: "adm-textarea", style: "min-height:140px", placeholder: "Barcha foydalanuvchilarga yuboriladigan xabar matni..." });
    const tSel = h("select", { class: "adm-select", onchange: e => { target = e.target.value; } },
      h("option", { value: "all" }, "Barcha foydalanuvchilar"),
      h("option", { value: "active" }, "Faol (so‘nggi 7 kun)"),
      h("option", { value: "vip" }, "Faqat VIP")
    );
    const sendBtn = h("button", { class: "adm-btn gold", onclick: async () => {
      if (textIn.value.trim().length < 2) return notify("Xabar matnini yozing.");
      sendBtn.disabled = true;
      try {
        const r = await admApi("/api/admin/broadcast", "POST", { target, text: textIn.value.trim() });
        haptic("ok"); notify(r.message); textIn.value = "";
      } catch (e) { notify(e.message); }
      sendBtn.disabled = false;
    } }, "📣 Yuborishni boshlash");

    main.replaceChildren(
      h("div", { class: "adm-section-head" }, h("div", {}, h("h3", {}, "Ommaviy xabar"), h("p", {}, "Xabarlar fonda sekin va xavfsiz yuboriladi."))),
      h("div", { class: "adm-panel" },
        field("Auditoriya", tSel),
        h("div", { style: "height:10px" }),
        field("Xabar matni", textIn),
        h("div", { style: "margin-top:12px" }, sendBtn)
      )
    );
  }

  // Expose extensions for index.html hooks
  window.AC_EXT = {
    injectHomeExtras,
    openCardDetailOwners,
    openAdmin,
    openBattle,
    openPuzzles,
    openArcade,
    openBonusChannels,
    openSeason,
    openStars,
  };
})();

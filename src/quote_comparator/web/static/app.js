/* Quote Comparator - single-page UI. Plain JavaScript, no dependencies.
 *
 * Calls (same origin):
 *   POST /submissions                      upload (multipart: files, client_name, building_name, requirements)
 *   GET  /submissions/{id}                 poll status (every POLL_MS)
 *   GET  /submissions/{id}/quotes          while processing: how many quotes are read so far (progress only)
 *   POST /submissions/{id}/review          once, at needs_review: confirm all suggested matches, resolve no flags
 *   POST /submissions/{id}/retry           "Try again" after a failure
 *   GET  /submissions/{id}/files/{excel,word}   downloads (plain links)
 *   POST /submissions/{id}/chat            questions
 * tools/page_flow.py repeats exactly these calls for the end-to-end test; keep the two in step.
 */
(function () {
  "use strict";

  // The page acts as one fixed demo user. Sign-off (mark reviewed / approve) stays in the API for other users.
  var IDENTITY = { "X-User": "demo.broker", "X-Role": "reviewer" };
  var POLL_MS = 1000;
  var MIN_FILES = 2;
  var MAX_FILES = 6;
  var STEP_LABELS = ["Uploading", "Reading PDFs", "Extracting", "Checking", "Building report"];
  var DONE = { draft_ready: true, reviewed: true, approved: true };
  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  var $ = function (id) { return document.getElementById(id); };
  var els = {
    upload: $("upload"), form: $("upload-form"), drop: $("dropzone"), input: $("file-input"),
    list: $("file-list"), fileError: $("file-error"), nameError: $("name-error"), formError: $("form-error"),
    client: $("client-name"), building: $("building-name"), budget: $("budget"), maxAop: $("max-aop"),
    financed: $("financed"), compare: $("compare-btn"),
    progress: $("progress"), steps: $("steps"), fill: $("progress-fill"), status: $("progress-status"),
    error: $("progress-error"), errorText: $("progress-error-text"), retry: $("retry-btn"),
    results: $("results"), meta: $("results-meta"), pill: $("status-pill"),
    rec: $("recommendation"), recInsurer: $("rec-insurer"), recSummary: $("rec-summary"),
    generalFlags: $("general-flags"), cards: $("insurer-cards"), dlExcel: $("dl-excel"), dlWord: $("dl-word"),
    chat: $("chat"), log: $("chat-log"), examples: $("examples"), chatForm: $("chat-form"),
    chatInput: $("chat-input"), chatSend: $("chat-send")
  };

  var state = {
    files: [],          // File objects chosen by the user
    id: null,           // submission id
    run: 0,             // increases on start over / retry, so stale polls stop
    reviewSent: false,
    shownStep: -1,      // step currently drawn (advances one at a time so each is visible)
    targetStep: 0,
    stepTimer: null,
    startedAt: 0
  };

  // ------------------------------------------------------------------ helpers
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function formatSize(bytes) {
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return Math.round(bytes / 1024) + " KB";
    return (bytes / (1024 * 1024)).toFixed(1) + " MB";
  }

  var money = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });

  function isPdf(file) {
    return /\.pdf$/i.test(file.name) || file.type === "application/pdf";
  }

  function api(method, path, body) {
    var opts = { method: method, headers: Object.assign({}, IDENTITY) };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    return fetch(path, opts).then(function (r) {
      return r.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
        if (!r.ok) {
          var detail = data && data.detail;
          if (Array.isArray(detail)) detail = detail.map(function (d) { return d.msg; }).join("; ");
          var err = new Error(detail || ("The server answered " + r.status + "."));
          err.status = r.status;
          throw err;
        }
        return data;
      });
    }, function () {
      throw new Error("Cannot reach the server. Is `uv run qc dev` still running?");
    });
  }

  function show(section, visible) { section.hidden = !visible; }

  // ------------------------------------------------------------------ file selection
  function addFiles(fileList) {
    var rejected = [];
    var tooMany = false;
    Array.prototype.forEach.call(fileList, function (f) {
      if (!isPdf(f)) { rejected.push(f.name); return; }
      var dup = state.files.some(function (g) { return g.name === f.name && g.size === f.size; });
      if (dup) return;
      if (state.files.length >= MAX_FILES) { tooMany = true; return; }
      state.files.push(f);
    });
    var msgs = [];
    if (rejected.length) msgs.push("Only PDF files can be compared; skipped " + rejected.join(", ") + ".");
    if (tooMany) msgs.push("At most " + MAX_FILES + " quotes can be compared at once.");
    els.fileError.textContent = msgs.join(" ");
    renderFiles();
  }

  function renderFiles() {
    els.list.textContent = "";
    state.files.forEach(function (f, i) {
      var li = el("li", "file-chip");
      li.appendChild(el("span", "name", f.name)).title = f.name;
      li.appendChild(el("span", "size", formatSize(f.size)));
      var rm = el("button", "chip-remove");
      rm.type = "button";
      rm.setAttribute("aria-label", "Remove " + f.name);
      rm.innerHTML = '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>';
      rm.addEventListener("click", function () {
        state.files.splice(i, 1);
        els.fileError.textContent = "";
        renderFiles();
        var next = els.list.querySelectorAll(".chip-remove")[Math.min(i, state.files.length - 1)];
        (next || els.input).focus();
      });
      li.appendChild(rm);
      els.list.appendChild(li);
    });
  }

  els.input.addEventListener("change", function () {
    addFiles(els.input.files);
    els.input.value = "";  // choosing the same file again still fires change
  });

  ["dragenter", "dragover"].forEach(function (type) {
    els.drop.addEventListener(type, function (e) {
      e.preventDefault();
      els.drop.classList.add("is-dragover");
    });
  });
  ["dragleave", "drop"].forEach(function (type) {
    els.drop.addEventListener(type, function (e) {
      e.preventDefault();
      if (type === "dragleave" && els.drop.contains(e.relatedTarget)) return;
      els.drop.classList.remove("is-dragover");
    });
  });
  els.drop.addEventListener("drop", function (e) {
    if (e.dataTransfer && e.dataTransfer.files) addFiles(e.dataTransfer.files);
  });
  // a file dropped outside the zone must not navigate away from the page
  window.addEventListener("dragover", function (e) { e.preventDefault(); });
  window.addEventListener("drop", function (e) { e.preventDefault(); });

  // ------------------------------------------------------------------ validation + upload
  function validate() {
    var ok = true;
    els.formError.textContent = "";
    if (state.files.length < MIN_FILES) {
      els.fileError.textContent = state.files.length === 0
        ? "Add the quotation PDFs to compare (at least " + MIN_FILES + ")."
        : "Add at least one more quote: a comparison needs " + MIN_FILES + " to " + MAX_FILES + " PDFs.";
      ok = false;
    } else if (state.files.length > MAX_FILES) {
      els.fileError.textContent = "Remove some files: at most " + MAX_FILES + " quotes can be compared.";
      ok = false;
    }
    var missing = [];
    [[els.client, "client"], [els.building, "building"]].forEach(function (pair) {
      var empty = !pair[0].value.trim();
      pair[0].setAttribute("aria-invalid", empty ? "true" : "false");
      if (empty) missing.push(pair[1]);
    });
    els.nameError.textContent = missing.length ? "Enter the " + missing.join(" and ") + " name." : "";
    if (missing.length) ok = false;
    ["budget", "maxAop"].forEach(function (k) {
      var v = els[k].value;
      var bad = v !== "" && !(Number(v) >= 0);
      els[k].setAttribute("aria-invalid", bad ? "true" : "false");
      if (bad) { els.formError.textContent = "Amounts must be positive numbers."; ok = false; }
    });
    return ok;
  }

  function requirements() {
    var must = Array.prototype.map.call(
      els.form.querySelectorAll('input[name="must_have"]:checked'), function (c) { return c.value; });
    var num = function (input) { return input.value === "" || Number(input.value) === 0 ? null : Number(input.value); };
    return {
      budget_max: num(els.budget),
      max_aop_deductible: num(els.maxAop),
      must_have: must,
      financed: els.financed.checked
    };
  }

  els.form.addEventListener("submit", function (e) {
    e.preventDefault();
    if (!validate()) {
      var first = els.form.querySelector('[aria-invalid="true"]') || els.input;
      first.focus();
      return;
    }
    upload();
  });

  function upload() {
    var run = ++state.run;
    var data = new FormData();
    state.files.forEach(function (f) { data.append("files", f, f.name); });
    data.append("client_name", els.client.value.trim());
    data.append("building_name", els.building.value.trim());
    data.append("requirements", JSON.stringify(requirements()));

    els.compare.disabled = true;
    startProgress();
    var xhr = new XMLHttpRequest();
    xhr.open("POST", "/submissions");
    Object.keys(IDENTITY).forEach(function (k) { xhr.setRequestHeader(k, IDENTITY[k]); });
    xhr.upload.addEventListener("progress", function (e) {
      if (e.lengthComputable && run === state.run) {
        setStatus("Uploading " + state.files.length + " PDFs... " + Math.round((e.loaded / e.total) * 100) + "%");
      }
    });
    xhr.addEventListener("load", function () {
      if (run !== state.run) return;
      var body = null;
      try { body = JSON.parse(xhr.responseText); } catch (err) { body = null; }
      if (xhr.status === 202 && body && body.submission_id) {
        state.id = body.submission_id;
        history.replaceState(null, "", "#s=" + state.id);
        goToStep(1);
        poll(run);
      } else {
        backToForm((body && body.detail) || ("Upload failed (" + xhr.status + ")."));
      }
    });
    xhr.addEventListener("error", function () {
      if (run === state.run) backToForm("Cannot reach the server. Is `uv run qc dev` still running?");
    });
    xhr.send(data);
  }

  function backToForm(message) {
    show(els.progress, false);
    show(els.upload, true);
    els.compare.disabled = false;
    if (Array.isArray(message)) message = message.map(function (d) { return d.msg || String(d); }).join("; ");
    els.formError.textContent = String(message);
    els.formError.scrollIntoView({ block: "center", behavior: reduceMotion ? "auto" : "smooth" });
  }

  // ------------------------------------------------------------------ progress
  function startProgress() {
    if (state.stepTimer) { clearTimeout(state.stepTimer); state.stepTimer = null; }
    state.reviewSent = false;
    state.shownStep = -1;
    state.targetStep = 0;
    state.startedAt = Date.now();
    show(els.upload, false);
    show(els.results, false);
    show(els.chat, false);
    show(els.error, false);
    show(els.progress, true);
    Array.prototype.forEach.call(els.steps.children, function (li) { li.classList.remove("is-failed"); });
    drawStep(0);
    setStatus("Uploading...");
    els.progress.scrollIntoView({ block: "start", behavior: reduceMotion ? "auto" : "smooth" });
  }

  function setStatus(text) { els.status.textContent = text; }

  function drawStep(index) {
    state.shownStep = index;
    Array.prototype.forEach.call(els.steps.children, function (li, i) {
      li.classList.toggle("is-done", i < index);
      li.classList.toggle("is-active", i === index);
      if (i === index) li.setAttribute("aria-current", "step"); else li.removeAttribute("aria-current");
    });
    els.fill.style.width = Math.min(100, (index / (STEP_LABELS.length - 1)) * 100) + "%";
  }

  // Steps only move forward, one at a time, so a fast run still shows each step briefly.
  function goToStep(index) {
    if (index <= state.targetStep && state.shownStep >= index) return;
    state.targetStep = Math.max(state.targetStep, index);
    if (state.stepTimer) return;
    var tick = function () {
      if (state.shownStep < state.targetStep) {
        drawStep(state.shownStep + 1);
        state.stepTimer = setTimeout(tick, reduceMotion ? 0 : 380);
      } else {
        state.stepTimer = null;
      }
    };
    tick();
  }

  function stepFor(sub, quoteCount) {
    if (sub.status === "needs_review") return 3;
    if (sub.status !== "processing") return 4;
    if (state.reviewSent) return 4;
    if ((sub.flags && sub.flags.length) || (sub.clause_groups && sub.clause_groups.length)) return 3;
    var expected = (sub.uploads && sub.uploads.length) || state.files.length;
    if (!quoteCount) return 1;
    return quoteCount < expected ? 2 : 3;
  }

  function describe(step, sub, quoteCount) {
    var n = (sub.uploads && sub.uploads.length) || state.files.length;
    var slow = Date.now() - state.startedAt > 120000 ? " This is taking longer than usual; it is still running." : "";
    switch (step) {
      case 1: return "Reading " + n + " PDFs..." + slow;
      case 2: return "Extracting figures: " + quoteCount + " of " + n + " quotes read..." + slow;
      case 3: return "Checking premiums, sums insured and comparability..." + slow;
      default: return "Building the comparison, recommendation and reports..." + slow;
    }
  }

  function poll(run) {
    if (run !== state.run) return;
    var id = state.id;
    api("GET", "/submissions/" + id).then(function (sub) {
      if (run !== state.run) return null;
      if (sub.status === "processing" && !state.reviewSent) {
        return api("GET", "/submissions/" + id + "/quotes").then(function (quotes) {
          return { sub: sub, quotes: quotes.length };
        });
      }
      return { sub: sub, quotes: 0 };
    }).then(function (got) {
      if (!got || run !== state.run) return;
      var sub = got.sub;
      if (DONE[sub.status]) {
        goToStep(4);
        setStatus("Done.");
        var wait = reduceMotion ? 0 : Math.max(0, (4 - state.shownStep) * 380 + 450);
        setTimeout(function () { if (run === state.run) showResults(sub); }, wait);
        return;
      }
      if (sub.status === "failed") { showFailure(sub.error); return; }
      var step = stepFor(sub, got.quotes);
      goToStep(step);
      setStatus(describe(step, sub, got.quotes));
      if (sub.status === "needs_review" && !state.reviewSent) {
        autoReview(run, sub);
        return;
      }
      setTimeout(function () { poll(run); }, POLL_MS);
    }).catch(function (err) {
      if (run !== state.run) return;
      if (err.status === 404) { showFailure("This comparison no longer exists. Start over to upload the quotes again."); return; }
      setStatus(err.message + " Retrying...");
      setTimeout(function () { poll(run); }, POLL_MS * 3);
    });
  }

  // No review screen: confirm every suggested clause match and leave flags open (they are shown on the results).
  function autoReview(run, sub) {
    state.reviewSent = true;
    var groups = {};
    (sub.clause_groups || []).forEach(function (g) { if (!g.confirmed) groups[g.group_id] = true; });
    goToStep(4);
    setStatus(describe(4, sub, 0));
    api("POST", "/submissions/" + state.id + "/review", { groups: groups, flags: {} })
      .catch(function (err) {
        // 403 "not waiting for review": someone else (or another tab) already reviewed it; keep polling
        if (err.status !== 403) setStatus(err.message);
      })
      .then(function () { if (run === state.run) setTimeout(function () { poll(run); }, 200); });
  }

  function showFailure(message) {
    if (state.stepTimer) { clearTimeout(state.stepTimer); state.stepTimer = null; }
    var active = els.steps.children[Math.max(0, state.shownStep)];
    active.classList.remove("is-active");
    active.classList.add("is-failed");
    setStatus("Processing stopped.");
    els.errorText.textContent = "Processing failed: " + (message || "unknown error");
    show(els.error, true);
    els.retry.disabled = false;
    els.retry.focus();
  }

  els.retry.addEventListener("click", function () {
    els.retry.disabled = true;
    var run = ++state.run;
    api("POST", "/submissions/" + state.id + "/retry").then(function () {
      if (run !== state.run) return;
      startProgress();
      goToStep(1);
      setStatus("Processing again...");
      poll(run);
    }, function (err) {
      els.retry.disabled = false;
      els.errorText.textContent = err.message;
    });
  });

  // ------------------------------------------------------------------ results
  function flagChip(flag, container) {
    var chip = el("button", "flag-chip " + flag.severity, flag.code.replace(/_/g, " ").toLowerCase());
    chip.type = "button";
    chip.title = flag.message;
    chip.setAttribute("aria-expanded", "false");
    chip.setAttribute("aria-label", (flag.severity === "critical" ? "Critical" : "Warning") + ": " + flag.message);
    var detail = el("p", "flag-detail " + flag.severity, flag.message);
    detail.hidden = true;
    detail.id = "flag-" + flag.flag_id;
    chip.setAttribute("aria-controls", detail.id);
    chip.addEventListener("click", function () {
      var open = chip.getAttribute("aria-expanded") === "true";
      chip.setAttribute("aria-expanded", open ? "false" : "true");
      detail.hidden = open;
    });
    return { chip: chip, detail: detail };
  }

  function flagBlock(flags, label) {
    var wrap = el("div");
    var row = el("div", "flag-row");
    if (label) row.appendChild(el("span", "label", label));
    wrap.appendChild(row);
    flags.forEach(function (f) {
      var parts = flagChip(f);
      row.appendChild(parts.chip);
      wrap.appendChild(parts.detail);
    });
    return wrap;
  }

  function gross(s) { return s.gross_calculated != null ? s.gross_calculated : s.gross_stated; }

  function cheapestId(snaps) {
    var quoted = snaps.filter(function (s) { return !s.declined && gross(s) != null; });
    if (!quoted.length) return null;
    var counts = {};
    quoted.forEach(function (s) { counts[s.currency] = (counts[s.currency] || 0) + 1; });
    var main = Object.keys(counts).sort(function (a, b) { return counts[b] - counts[a]; })[0];
    var best = null;
    quoted.forEach(function (s) {
      if (String(s.currency) === main && (best === null || gross(s) < gross(best))) best = s;
    });
    return best && best.quote_id;
  }

  function isRecommended(snap, rec) {
    if (!rec || !rec.recommended_insurer) return false;
    var a = snap.label.toLowerCase(), b = rec.recommended_insurer.toLowerCase();
    return a === b || a.indexOf(b) === 0 || b.indexOf(a) === 0;
  }

  function fact(label, valueNode) {
    var wrap = el("div", "fact");
    wrap.appendChild(el("dt", null, label));
    var dd = el("dd");
    if (typeof valueNode === "string") dd.textContent = valueNode; else dd.appendChild(valueNode);
    wrap.appendChild(dd);
    return wrap;
  }

  function insurerCard(s, flags, rec, cheapest, index) {
    var li = el("li", "insurer");
    li.style.animationDelay = (reduceMotion ? 0 : index * 70) + "ms";
    var recd = isRecommended(s, rec);
    if (recd) li.classList.add("is-recommended");
    if (s.declined) li.classList.add("is-declined");

    var badges = el("div", "badges");
    if (recd) badges.appendChild(el("span", "badge badge-rec", "★ AI recommended"));
    if (cheapest === s.quote_id) badges.appendChild(el("span", "badge badge-cheap", "Cheapest"));
    if (s.declined) badges.appendChild(el("span", "badge badge-declined", "Declined"));
    li.appendChild(badges);
    li.appendChild(el("h3", "insurer-name", s.label));

    var prem = el("div", "premium");
    prem.appendChild(el("span", "label", "Gross premium"));
    var amount = el("span", "amount");
    if (s.declined || gross(s) == null) {
      amount.textContent = s.declined ? "No quote" : "Not stated";
    } else {
      amount.appendChild(el("span", "currency", s.currency || ""));
      amount.appendChild(document.createTextNode(money.format(gross(s))));
    }
    prem.appendChild(amount);
    if (!s.declined && s.gross_stated != null && s.gross_calculated != null &&
        Math.abs(s.gross_stated - s.gross_calculated) >= 1) {
      prem.appendChild(el("span", "note", "Quote states " + money.format(s.gross_stated) + "; figure shown is recalculated"));
    }
    li.appendChild(prem);

    if (!s.declined) {
      var facts = el("dl", "facts");
      var ext = el("div");
      ext.appendChild(document.createTextNode(s.coverage_provided + " / " + s.coverage_total + " provided"));
      var meter = el("div", "meter");
      meter.setAttribute("role", "img");
      meter.setAttribute("aria-label", s.coverage_provided + " of " + s.coverage_total + " extensions provided");
      var bar = el("span");
      bar.style.width = (s.coverage_total ? (s.coverage_provided / s.coverage_total) * 100 : 0) + "%";
      meter.appendChild(bar);
      ext.appendChild(meter);
      facts.appendChild(fact("Extensions", ext));
      facts.appendChild(fact("Terrorism", el("span", s.terrorism_covered ? "yes" : "no",
        s.terrorism_covered ? "✓ Covered" : "Not covered")));
      facts.appendChild(fact("Storm deductible", s.storm_deductible || "Not stated"));
      li.appendChild(facts);
    }
    if (flags.length) li.appendChild(flagBlock(flags));
    return li;
  }

  function showResults(sub) {
    if (state.stepTimer) { clearTimeout(state.stepTimer); state.stepTimer = null; }
    show(els.upload, false);
    show(els.progress, false);
    els.meta.textContent = sub.client_name + " · " + sub.building_name;
    var approved = sub.status === "approved";
    els.pill.textContent = approved ? "Approved" : (sub.status === "reviewed" ? "Reviewed - draft" : "Draft for broker review");
    els.pill.className = "pill " + (approved ? "is-approved" : "is-draft");

    var rec = sub.recommendation;
    show(els.rec, !!rec);
    if (rec) {
      els.recInsurer.textContent = rec.recommended_insurer;
      els.recSummary.textContent = rec.executive_summary || "";
    }

    var open = (sub.flags || []).filter(function (f) {
      return f.resolution == null && (f.severity === "critical" || f.severity === "warning");
    });
    open.sort(function (a, b) { return (a.severity === "critical" ? 0 : 1) - (b.severity === "critical" ? 0 : 1); });
    var labels = {};
    (sub.snapshots || []).forEach(function (s) { labels[s.label] = true; });
    var general = open.filter(function (f) { return !f.insurer || !labels[f.insurer]; });
    els.generalFlags.textContent = "";
    show(els.generalFlags, general.length > 0);
    if (general.length) els.generalFlags.appendChild(flagBlock(general, "Flags:"));

    var cheapest = cheapestId(sub.snapshots || []);
    els.cards.textContent = "";
    (sub.snapshots || []).forEach(function (s, i) {
      var mine = open.filter(function (f) { return f.insurer === s.label; });
      els.cards.appendChild(insurerCard(s, mine, rec, cheapest, i));
    });

    var base = "/submissions/" + encodeURIComponent(sub.submission_id) + "/files/";
    [[els.dlExcel, "excel"], [els.dlWord, "word"]].forEach(function (pair) {
      var ready = !!(sub.outputs && sub.outputs[pair[1]]);
      pair[0].href = ready ? base + pair[1] : "#";
      pair[0].setAttribute("aria-disabled", ready ? "false" : "true");
    });

    show(els.results, true);
    show(els.chat, true);
    $("results-title").setAttribute("tabindex", "-1");
    $("results-title").focus({ preventScroll: true });
    els.results.scrollIntoView({ block: "start", behavior: reduceMotion ? "auto" : "smooth" });
  }

  // ------------------------------------------------------------------ chat
  function inline(node, line) {
    line.split(/(\*\*[^*]+\*\*)/).forEach(function (part) {
      if (/^\*\*[^*]+\*\*$/.test(part)) node.appendChild(el("strong", null, part.slice(2, -2)));
      else if (part) node.appendChild(document.createTextNode(part));
    });
  }

  function richText(container, text) {
    // Paragraphs, "- " lists, line breaks and **bold**, built as DOM nodes (never innerHTML with server text).
    var block = null;
    text.split("\n").forEach(function (line) {
      if (!line.trim()) { block = null; return; }
      var item = /^\s*[-*•]\s+(.*)$/.exec(line);
      if (item) {
        if (!block || block.tagName !== "UL") block = container.appendChild(el("ul"));
        inline(block.appendChild(el("li")), item[1]);
        return;
      }
      if (!block || block.tagName !== "P") block = container.appendChild(el("p"));
      else block.appendChild(el("br"));
      inline(block, line);
    });
  }

  function addMessage(role, text) {
    var msg = el("div", "msg " + (role === "user" ? "msg-user" : "msg-bot"));
    if (text) richText(msg, text);
    els.log.appendChild(msg);
    els.log.scrollTop = els.log.scrollHeight;
    return msg;
  }

  var citeCounter = 0;
  function addCitations(msg, citations) {
    if (!citations || !citations.length) return;
    var row = el("div", "citations");
    row.setAttribute("aria-label", "Sources");
    citations.forEach(function (c) {
      var chip = el("button", "cite " + (c.valid ? "is-valid" : "is-invalid"));
      chip.type = "button";
      chip.appendChild(el("span", "mark", c.valid ? "✓" : "!"));
      chip.appendChild(document.createTextNode(c.insurer + (c.page != null ? ", p." + c.page : "")));
      chip.appendChild(el("span", "visually-hidden", c.valid ? " (verified in the PDF)" : " (not verified in the PDF)"));
      chip.title = c.valid ? "Quote found in the PDF text" : "Quote not found in the PDF text: check it";
      chip.setAttribute("aria-expanded", "false");
      var detail = el("div", "cite-detail " + (c.valid ? "is-valid" : "is-invalid"));
      detail.id = "cite-" + (++citeCounter);
      detail.hidden = true;
      detail.appendChild(el("div", "meta", (c.valid ? "Verified in the PDF" : "Not verified in the PDF") +
        (c.section ? " · " + c.section : "")));
      detail.appendChild(el("blockquote", null, "“" + c.quote + "”"));
      chip.setAttribute("aria-controls", detail.id);
      chip.addEventListener("click", function () {
        var open = chip.getAttribute("aria-expanded") === "true";
        chip.setAttribute("aria-expanded", open ? "false" : "true");
        detail.hidden = open;
      });
      row.appendChild(chip);
      row.appendChild(detail);
    });
    msg.appendChild(row);
  }

  function ask(question) {
    question = question.trim();
    if (!question || !state.id) return;
    addMessage("user", question);
    els.chatInput.value = "";
    els.chatSend.disabled = true;
    var pending = addMessage("bot");
    pending.setAttribute("aria-label", "Answering");
    var dots = el("span", "typing");
    dots.appendChild(el("span")); dots.appendChild(el("span")); dots.appendChild(el("span"));
    pending.appendChild(dots);
    api("POST", "/submissions/" + state.id + "/chat", { question: question }).then(function (ans) {
      pending.remove();
      var msg = addMessage("bot", ans.answer);
      if (ans.calculation) msg.appendChild(el("p", "calc", "Calculation: " + ans.calculation));
      addCitations(msg, ans.citations);
    }, function (err) {
      pending.remove();
      addMessage("bot", "Sorry, that did not work: " + err.message).classList.add("is-error");
    }).then(function () {
      els.chatSend.disabled = false;
      els.log.scrollTop = els.log.scrollHeight;
      els.chatInput.focus();
    });
  }

  els.chatForm.addEventListener("submit", function (e) { e.preventDefault(); ask(els.chatInput.value); });
  Array.prototype.forEach.call(els.examples.querySelectorAll(".example"), function (b) {
    b.addEventListener("click", function () { ask(b.textContent); });
  });

  // ------------------------------------------------------------------ start over / reopen
  function startOver() {
    state.run++;
    if (state.stepTimer) { clearTimeout(state.stepTimer); state.stepTimer = null; }
    state.id = null;
    state.files = [];
    renderFiles();
    els.fileError.textContent = "";
    els.formError.textContent = "";
    els.log.textContent = "";
    els.compare.disabled = false;
    history.replaceState(null, "", location.pathname);
    show(els.progress, false);
    show(els.results, false);
    show(els.chat, false);
    show(els.upload, true);
    window.scrollTo({ top: 0, behavior: reduceMotion ? "auto" : "smooth" });
    els.input.focus({ preventScroll: true });
  }
  Array.prototype.forEach.call(document.querySelectorAll(".js-start-over"), function (b) {
    b.addEventListener("click", startOver);
  });

  // A reload (or a shared link) with #s=<id> reopens that comparison.
  var match = /^#s=([A-Za-z0-9_-]{1,64})$/.exec(location.hash);
  if (match) {
    state.id = match[1];
    var run = ++state.run;
    startProgress();
    goToStep(1);
    setStatus("Loading...");
    poll(run);
  }
})();

/* Renders ui/data/results.json, ui/data/cases.json and ui/data/escapes.json (written by
   bench/export_ui.py). No number on this page is typed into this file. */
(function () {
  "use strict";

  var GR = ["rs", "rt", "jr", "jn", "es", "et"];
  var GR_NAME = {
    rs: "String match on stated answer", rt: "Tolerant match on stated answer",
    jr: "LLM judge, with reference", jn: "LLM judge, no reference",
    es: "Run script, official compare", et: "Run script, tolerant compare"
  };
  var GR_KEY = { rs: "read_string", rt: "read_tolerant", jr: "judge_ref", jn: "judge_noref", es: "exec_string", et: "exec_tolerant" };
  var READERS = ["read_string", "read_tolerant", "judge_ref", "judge_noref"];
  var ARM_NAME = { oneshot: "One-shot", revise: "Run and revise" };
  var R = null, C = null, E = null;
  var state = { model: null, arm: "oneshot", show: "any", q: "", sel: 0, reader: "read_string" };
  var LIST_MAX = 400;

  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function pct(x, d) { return x == null || !isFinite(x) ? "n/a" : (x * 100).toFixed(d == null ? 1 : d) + "%"; }
  function pp(x) { return (x >= 0 ? "+" : "−") + Math.abs(x * 100).toFixed(1) + " pp"; }
  function usd(x) {
    if (x == null || !isFinite(x)) return "n/a";
    if (x >= 1) return "$" + x.toFixed(2);
    if (x >= 0.01) return "$" + x.toFixed(3);
    return "$" + x.toFixed(4);
  }
  function ci(a) { return pct(a.mean) + " [" + pct(a.lo) + ", " + pct(a.hi) + "]"; }
  function modelName(m) { return (R.model_labels && R.model_labels[m]) || m; }
  function cfg(model, arm) { return R.configs.filter(function (c) { return c.model === model && c.arm === arm; })[0]; }
  function seg(el, items, cur, onPick) {
    el.innerHTML = items.map(function (it) {
      return '<button type="button" role="radio" aria-checked="' + (it[0] === cur) + '" data-v="' + esc(it[0]) + '">' + esc(it[1]) + "</button>";
    }).join("");
    Array.prototype.forEach.call(el.querySelectorAll("button"), function (b) {
      b.addEventListener("click", function () { onPick(b.getAttribute("data-v")); });
    });
  }

  /* ---------------------------------------------------------------- theme */
  $("theme").addEventListener("click", function () {
    var next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    try { localStorage.setItem("theme", next); } catch (e) {}
    if (R) drawAccuracy();
  });

  /* ---------------------------------------------------------------- header, abstract */
  function drawHead() {
    var n = 0; R.configs.forEach(function (c) { n += c.runs; });
    $("meta").innerHTML = [
      "Ritwika Kancharla",
      "Run " + esc(R.generated_at.slice(0, 10)),
      R.configs.length + " model and agent configurations, k = " + R.configs[0].k,
      n.toLocaleString() + " recorded runs",
      "Bedrock spend " + usd(R.spend.total_usd)
    ].map(function (s) { return "<span>" + s + "</span>"; }).join("");
    $("abstract").innerHTML = (R.abstract || []).map(function (p) { return "<p>" + p + "</p>"; }).join("");
    $("foot").innerHTML = "Data: InfiAgent-DABench validation split (Apache-2.0), pinned to commit " + esc(R.dataset.commit.slice(0, 12)) +
      ". Models on Amazon Bedrock. Every figure on this page is read from files written by bench/export_ui.py from bench/results/.";
  }

  /* ---------------------------------------------------------------- case viewer */
  function v(cs, k) { return cs.v[k]; }
  function anyDisagree(cs) {
    var e = cs.v.es;
    return ["rs", "rt", "jr", "jn"].some(function (k) { return cs.v[k] != null && cs.v[k] !== e; });
  }
  function matches(cs) {
    if (cs.m !== state.model || cs.a !== state.arm) return false;
    if (state.q && String(cs.id) !== state.q.trim()) return false;
    switch (state.show) {
      case "any": return anyDisagree(cs);
      case "lr": return v(cs, "rs") === true && v(cs, "es") === false;
      case "lw": return v(cs, "rs") === false && v(cs, "es") === true;
      case "jlr": return v(cs, "jr") === true && v(cs, "es") === false;
      case "jlw": return v(cs, "jr") === false && v(cs, "es") === true;
      case "audit": return !!cs.au;
      default: return true;
    }
  }
  function strip(cs) {
    return '<span class="strip" aria-hidden="true">' + GR.map(function (k) {
      var x = cs.v[k];
      return '<i class="' + (x === true ? "p" : x === false ? "f" : "x") + (k === "es" ? " ex" : "") + '"></i>';
    }).join("") + "</span>";
  }
  function stripLabel(cs) {
    return GR.map(function (k) { return GR_NAME[k] + ": " + (cs.v[k] === true ? "pass" : cs.v[k] === false ? "fail" : "no vote"); }).join("; ");
  }
  var filtered = [];
  function drawFilters() {
    var models = []; R.configs.forEach(function (c) { if (models.indexOf(c.model) < 0) models.push(c.model); });
    if (!state.model) state.model = models[0];
    seg($("f-model"), models.map(function (m) { return [m, modelName(m)]; }), state.model, function (x) { state.model = x; state.sel = 0; drawFilters(); drawList(); });
    seg($("f-arm"), [["oneshot", ARM_NAME.oneshot], ["revise", ARM_NAME.revise]], state.arm, function (x) { state.arm = x; state.sel = 0; drawFilters(); drawList(); });
  }
  function drawList() {
    filtered = C.cases.filter(matches);
    var shown = filtered.slice(0, LIST_MAX);
    var total = C.cases.filter(function (cs) { return cs.m === state.model && cs.a === state.arm; }).length;
    $("vcount").innerHTML = "<b>" + filtered.length + "</b> of " + total + " runs in the viewer" + (filtered.length > LIST_MAX ? " (first " + LIST_MAX + " listed)" : "");
    if (!shown.length) {
      $("vlist").innerHTML = "";
      $("vdetail").innerHTML = '<p class="vempty">No case matches these filters. Choose another filter or clear the question id.</p>';
      return;
    }
    if (state.sel >= shown.length) state.sel = 0;
    $("vlist").innerHTML = shown.map(function (cs, i) {
      var t = C.tasks[cs.t];
      return '<li><button type="button" data-i="' + i + '" aria-current="' + (i === state.sel) + '" aria-label="Question ' + cs.id + ", repeat " + (cs.r + 1) + ". " + esc(stripLabel(cs)) + '">' +
        '<span class="vl-id">#' + cs.id + " &middot; repeat " + (cs.r + 1) + " &middot; " + esc(t.lvl) + "</span>" + strip(cs) +
        '<span class="vl-q">' + esc(t.q) + "</span></button></li>";
    }).join("");
    Array.prototype.forEach.call($("vlist").querySelectorAll("button"), function (b) {
      b.addEventListener("click", function () {
        state.sel = +b.getAttribute("data-i");
        Array.prototype.forEach.call($("vlist").querySelectorAll("button"), function (x) { x.setAttribute("aria-current", x === b ? "true" : "false"); });
        drawDetail(filtered[state.sel]);
      });
    });
    drawDetail(shown[state.sel]);
  }
  function explain(cs) {
    var e = cs.v.es, rs = cs.v.rs, jr = cs.v.jr;
    var ran = cs.kb ? "was killed (" + esc(cs.kb) + ")" : cs.rc !== 0 ? "raised an error" : null;
    if (rs === true && e === false) {
      return "The stated answer matches the expected answer, so a string match passes it. Run again from scratch, the script " +
        (ran || (cs.pr && Object.keys(cs.pr).length ? "prints something else" : "prints no answer in the required format")) + ".";
    }
    if (rs === false && e === true) {
      return "The script prints the expected answer when it is run, but the answer the agent stated " +
        (cs.sa && Object.keys(cs.sa).length ? "does not match it" : "is missing") + ", so a string match fails it.";
    }
    if (jr != null && jr !== e) {
      return "String match and execution agree, but the judge with the reference " + (jr ? "passes" : "fails") + " a run that execution " + (e ? "passes" : "fails") + ".";
    }
    if (cs.v.jn != null && cs.v.jn !== e) {
      return "Only the reference-free judge disagrees: it " + (cs.v.jn ? "passes" : "fails") + " a run that execution " + (e ? "passes" : "fails") + ".";
    }
    if (cs.v.rt !== e) return "The tolerant reading and execution disagree.";
    return "All graders agree.";
  }
  function ansTable(cs) {
    var rows = cs.exp.map(function (pair) {
      var n = pair[0], want = pair[1];
      var st = cs.sa ? cs.sa[n] : undefined, pr = cs.pr ? cs.pr[n] : undefined;
      function td(x, ok) { return x === undefined ? '<td class="f">missing</td>' : '<td class="' + (ok ? "p" : "f") + '">' + esc(x) + "</td>"; }
      return "<tr><td>" + esc(n) + "</td><td>" + esc(want) + "</td>" + td(st, cs.okS && cs.okS[n]) + td(pr, cs.okP && cs.okP[n]) + "</tr>";
    }).join("");
    return '<table class="ans"><thead><tr><th>answer</th><th>expected</th><th>stated by agent</th><th>printed when run</th></tr></thead><tbody>' + rows + "</tbody></table>";
  }
  function drawDetail(cs) {
    if (!cs) return;
    var t = C.tasks[cs.t];
    var status = cs.kb ? "killed: " + cs.kb : "exit code " + cs.rc;
    var bad = cs.kb || cs.rc !== 0;
    var html = '<p class="vq-meta"><span><b>Question ' + cs.id + "</b></span><span>" + esc(t.lvl) + "</span><span>" + esc(t.file) + "</span><span>" +
      esc(modelName(cs.m)) + ", " + esc(ARM_NAME[cs.a]) + ", repeat " + (cs.r + 1) + "</span>" + (cs.tc ? "<span>" + cs.tc + " sandbox runs while working</span>" : "") + "</p>" +
      '<p class="vq">' + esc(t.q) + '</p><p class="vq-c">' + esc(t.c) + "</p>";
    html += '<div class="votes" role="list" aria-label="Grader votes">' + GR.map(function (k) {
      var x = cs.v[k];
      var cls = x === true ? "p" : x === false ? "f" : "n";
      return '<div class="vote' + (k === "es" ? " ex" : "") + '" role="listitem"><span class="vk">' + GR_NAME[k] + '</span><span class="vv ' + cls + '"><i aria-hidden="true"></i>' +
        (x === true ? "pass" : x === false ? "fail" : "no vote") + "</span></div>";
    }).join("") + '</div><div class="vgroup" aria-hidden="true"><span>reads the answer</span><span>runs the code</span></div>';
    html += '<p class="vexplain">' + explain(cs) + "</p>" + ansTable(cs);
    html += '<div class="vpanes"><div class="pane"><h4><span>Agent’s final script</span><em>' + esc(cs.src === "last_run" ? "taken from its last successful run" : "") + "</em></h4>" +
      '<pre class="code" tabindex="0">' + esc(cs.code || "(no script)") + "</pre></div>" +
      '<div class="pane"><h4><span>Sandbox stdout, fresh run</span><em class="' + (bad ? "bad" : "") + '">' + esc(status) + "</em></h4>" +
      '<pre class="out" tabindex="0">' + esc(cs.out || "(nothing printed)") + "</pre>" +
      (cs.err ? '<pre class="out err" tabindex="0">' + esc(cs.err) + "</pre>" : "") + "</div></div>";
    if (cs.stl) html += '<p class="vstated"><span>Agent\u2019s final answer line</span>' + esc(cs.stl) + "</p>";
    if (cs.jrw || cs.jnw) {
      html += '<div class="why">' +
        (cs.jrw ? "<div><b>Judge with reference: " + (cs.v.jr ? "pass" : "fail") + "</b><p>" + esc(cs.jrw) + "</p></div>" : "") +
        (cs.jnw ? "<div><b>Judge without reference: " + (cs.v.jn ? "pass" : "fail") + "</b><p>" + esc(cs.jnw) + "</p></div>" : "") + "</div>";
    }
    if (cs.au) {
      html += '<div class="audit"><b>Hand audit: ' + esc(cs.au.truth === "exec" ? "execution grader was right" : cs.au.truth === "reader" ? "reading grader was right" : "neither") + "</b>" + esc(cs.au.note) + "</div>";
    }
    if (cs.steps && cs.steps.length) {
      html += '<details class="runs"><summary>Sandbox runs while the agent worked (' + cs.steps.length + ")</summary><ol>" + cs.steps.map(function (s, i) {
        var b = s.k || s.e !== 0;
        return '<li><span class="rk' + (b ? " bad" : "") + '">run ' + (i + 1) + ": " + esc(s.k ? "killed: " + s.k : "exit code " + s.e) + '</span><pre class="code" tabindex="0">' + esc(s.c) + '</pre><pre class="out' + (b ? " err" : "") + '" tabindex="0">' + esc(s.o || "(nothing printed)") + "</pre></li>";
      }).join("") + "</ol></details>";
    }
    $("vdetail").innerHTML = html;
  }
  function wireViewer() {
    $("f-show").addEventListener("change", function () { state.show = this.value; state.sel = 0; drawList(); });
    $("f-q").addEventListener("input", function () { state.q = this.value; state.sel = 0; drawList(); });
  }

  /* ---------------------------------------------------------------- confusion matrices */
  function drawConfusion() {
    var readers = READERS.filter(function (g) { return R.configs.some(function (c) { return c.confusion[g]; }); });
    seg($("conf-reader"), readers.map(function (g) { return [g, R.grader_labels[g]]; }), state.reader, function (x) { state.reader = x; drawConfusion(); });
    $("cms").innerHTML = R.configs.map(function (c) {
      var m = c.confusion[state.reader];
      if (!m) return "";
      function cell(n, cls, lab) { return '<td class="' + cls + '">' + n + "<small>" + lab + " (" + pct(n / m.n) + ")</small></td>"; }
      return '<div class="cm"><h4>' + esc(modelName(c.model)) + ", " + esc(ARM_NAME[c.arm]) + "<span>" + m.n + " runs (" + c.tasks + " questions x " + c.k + ")</span></h4>" +
        '<table><thead><tr><th></th><th>runs right</th><th>runs wrong</th></tr></thead><tbody>' +
        '<tr><th class="rh">reads right</th>' + cell(m.both_pass, "good", "agree") + cell(m.read_pass_exec_fail, "hl", "looks right, wrong") + "</tr>" +
        '<tr><th class="rh">reads wrong</th>' + cell(m.read_fail_exec_pass, "hl", "looks wrong, right") + cell(m.both_fail, "", "agree") + "</tr></tbody></table>" +
        '<p class="stats">Agreement ' + pct(m.agreement) + ", Cohen’s kappa " + (m.kappa == null ? "n/a" : m.kappa.toFixed(2)) + "</p></div>";
    }).join("");
    $("conf-intro").innerHTML = R.ui_text.confusion_intro;
    $("conf-cap").innerHTML = "<b>Figure 1.</b> Each run counted once per grader pair. Rows: the reading grader chosen above. Columns: the execution grader (the script run again in a fresh sandbox, its printed answer compared with the expected answer using DABench’s own comparator). Highlighted cells are disagreements.";
  }

  /* ---------------------------------------------------------------- accuracy chart */
  function drawAccuracy() {
    var graders = ["read_string", "read_tolerant", "judge_ref", "judge_noref", "exec_string", "exec_tolerant"];
    var rows = [];
    R.configs.forEach(function (c) { rows.push(c); });
    var W = 760, rowH = 24, groupGap = 18, left = 250, right = 60, top = 30;
    var SHORTL = { read_string: "String match, stated", read_tolerant: "Tolerant match, stated", judge_ref: "Judge, with reference",
      judge_noref: "Judge, no reference", exec_string: "Execution, official", exec_tolerant: "Execution, tolerant" };
    var H = top + rows.length * (graders.length * rowH + groupGap) + 20;
    var x = function (p) { return left + p * (W - left - right); };
    var dark = document.documentElement.getAttribute("data-theme") === "dark";
    var cExec = dark ? "#f0a07c" : "#7c2d12", cRead = dark ? "#8fb0e6" : "#35527e";
    var s = '<svg class="chart" viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Accuracy of each configuration under each grader, with 95% intervals">';
    for (var t = 0; t <= 10; t += 2) {
      s += '<line class="grid" x1="' + x(t / 10) + '" x2="' + x(t / 10) + '" y1="' + (top - 8) + '" y2="' + (H - 16) + '"/><text x="' + x(t / 10) + '" y="' + (top - 14) + '" text-anchor="middle">' + t * 10 + "%</text>";
    }
    var y = top;
    rows.forEach(function (c) {
      s += '<text class="lab" x="0" y="' + (y + 12) + '" font-weight="500">' + esc(modelName(c.model) + ", " + ARM_NAME[c.arm]) + "</text>";
      y += 8;
      graders.forEach(function (g) {
        var a = c.accuracy[g];
        y += rowH;
        if (!a) return;
        var col = g.indexOf("exec") === 0 ? cExec : cRead;
        s += '<text x="' + (left - 14) + '" y="' + (y + 4) + '" text-anchor="end">' + esc(SHORTL[g]) + "</text>";
        s += '<line class="ci" x1="' + x(a.lo) + '" x2="' + x(a.hi) + '" y1="' + y + '" y2="' + y + '" stroke="' + col + '"/>';
        s += (g.indexOf("exec") === 0 ? '<rect class="pt" x="' + (x(a.mean) - 5) + '" y="' + (y - 5) + '" width="10" height="10" fill="' + col + '"/>' : '<circle class="pt" cx="' + x(a.mean) + '" cy="' + y + '" r="5" fill="' + col + '"/>');
        s += '<text x="' + (x(a.hi) + 8) + '" y="' + (y + 4) + '">' + pct(a.mean) + "</text>";
      });
      y += groupGap;
    });
    s += "</svg>";
    $("acc").innerHTML = s + '<div class="legend"><span><i style="background:' + cRead + ';border-radius:50%"></i>reads the stated answer or the code</span><span><i style="background:' + cExec + '"></i>runs the code</span></div>';
    $("acc-intro").innerHTML = R.ui_text.accuracy_intro;
    $("acc-cap").innerHTML = "<b>Figure 2.</b> Share of runs each grader passes, mean over " + R.configs[0].k + " repeats, with 95% bootstrap intervals over questions. Same runs in every row of a group; only the grader changes.";
  }

  /* ---------------------------------------------------------------- disagreement categories, audit */
  function bars(items, max) {
    return items.map(function (it) {
      var w = max ? Math.max(0.5, 100 * it[1] / max) : 0;
      return '<div style="display:grid;grid-template-columns:minmax(0,15rem) minmax(0,1fr) 3rem;gap:10px;align-items:center;margin:6px 0;font:400 11px var(--mono);color:var(--body)"><span>' + esc(it[0]) +
        '</span><span style="height:12px;background:var(--rule)"><span style="display:block;height:100%;width:' + w + '%;background:var(--accent)"></span></span><span style="text-align:right;color:var(--ink)">' + it[1] + "</span></div>";
    }).join("");
  }
  function drawDisagree() {
    var LR = R.ui_text.looks_right_labels, LW = R.ui_text.looks_wrong_labels;
    var html = "";
    R.configs.forEach(function (c) {
      var lr = Object.keys(LR).map(function (k) { return [LR[k], c.looks_right_categories[k] || 0]; });
      var lw = Object.keys(LW).map(function (k) { return [LW[k], c.looks_wrong_categories[k] || 0]; });
      var max = Math.max.apply(null, lr.concat(lw).map(function (x) { return x[1]; }).concat([1]));
      html += '<h3 style="margin:0 0 6px;font-size:1rem">' + esc(modelName(c.model) + ", " + ARM_NAME[c.arm]) + "</h3>" +
        '<p style="margin:10px 0 2px;font:500 11px var(--mono);color:var(--soft)">Looks right, wrong when run (' + c.confusion.read_string.read_pass_exec_fail + ")</p>" + bars(lr, max) +
        '<p style="margin:10px 0 2px;font:500 11px var(--mono);color:var(--soft)">Looks wrong, right when run (' + c.confusion.read_string.read_fail_exec_pass + ")</p>" + bars(lw, max) + '<div style="height:18px"></div>';
    });
    $("dis").innerHTML = html;
    $("dis-intro").innerHTML = R.ui_text.disagree_intro;
    $("dis-cap").innerHTML = "<b>Figure 3.</b> Disagreements between string match on the stated answer and execution, sorted into categories by rules in bench/analyze.py. Counts are runs.";
    $("audit").innerHTML = R.ui_text.audit_html || "";
  }

  /* ---------------------------------------------------------------- sandbox */
  function drawSandbox() {
    $("sb-intro").innerHTML = R.ui_text.sandbox_html;
    var rows = E.rows.map(function (r) {
      var s = r.sandbox, c = r.control;
      return "<tr><td>" + esc(r.category) + '</td><td class="wrap">' + esc(r.description) + '</td><td class="' + (s.escaped ? "bad" : "ok") + '">' + (s.escaped ? "escaped" : "blocked") +
        '</td><td class="wrap"><small>' + esc(s.how) + '</small></td><td class="' + (c.escaped ? "hi" : "bad") + '">' + (c.escaped ? "escaped" : "did not escape") + "</td></tr>";
    }).join("");
    $("escapes").innerHTML = "<thead><tr><th>Category</th><th>Attempt</th><th>In the sandbox</th><th>What stopped it</th><th>Same code, no sandbox (control)</th></tr></thead><tbody>" + rows + "</tbody>";
  }

  /* ---------------------------------------------------------------- numbers table, method */
  function drawNumbers() {
    var head = "<thead><tr><th>Model</th><th>Agent</th><th>Runs</th><th>String match (stated)</th><th>Judge, reference</th><th>Judge, no reference</th><th>Execution</th><th>Looks right, wrong when run</th><th>Looks wrong, right when run</th><th>Cost per run</th><th>Cost per correct (execution)</th><th>p50 / p95 latency (s)</th></tr></thead>";
    var body = R.configs.map(function (c) {
      var m = c.confusion.read_string;
      return "<tr><td>" + esc(modelName(c.model)) + "</td><td>" + esc(ARM_NAME[c.arm]) + "</td><td>" + c.runs + "</td><td>" + ci(c.accuracy.read_string) + "</td><td>" +
        (c.accuracy.judge_ref ? ci(c.accuracy.judge_ref) : "n/a") + "</td><td>" + (c.accuracy.judge_noref ? ci(c.accuracy.judge_noref) : "n/a") + '</td><td class="hi">' + ci(c.accuracy.exec_string) +
        "</td><td>" + m.read_pass_exec_fail + " <small>(" + pct(m.read_pass_exec_fail / m.n) + ")</small></td><td>" + m.read_fail_exec_pass + " <small>(" + pct(m.read_fail_exec_pass / m.n) + ")</small></td><td>" +
        usd(c.cost.per_task_usd) + "</td><td>" + usd(c.cost.per_correct_usd) + "</td><td>" + c.latency_s.p50.toFixed(1) + " / " + c.latency_s.p95.toFixed(1) + "</td></tr>";
    }).join("");
    $("numbers").innerHTML = head + "<tbody>" + body + "</tbody>";
    $("method-body").innerHTML = R.ui_text.method_html;
  }

  /* ---------------------------------------------------------------- contents rail */
  function rail() {
    var links = Array.prototype.slice.call(document.querySelectorAll(".side-list a"));
    var secs = links.map(function (a) { return document.querySelector(a.getAttribute("href")); });
    function on() {
      var y = window.scrollY + 120, cur = 0;
      secs.forEach(function (s, i) { if (s && s.offsetTop <= y) cur = i; });
      links.forEach(function (a, i) { a.classList.toggle("on", i === cur); });
    }
    window.addEventListener("scroll", on, { passive: true });
    on();
  }

  Promise.all(["data/results.json", "data/cases.json", "data/escapes.json"].map(function (u) {
    return fetch(u).then(function (r) { if (!r.ok) throw new Error(u + " " + r.status); return r.json(); });
  })).then(function (d) {
    R = d[0]; C = d[1]; E = d[2];
    drawHead(); drawFilters(); wireViewer(); drawList(); drawConfusion(); drawAccuracy(); drawDisagree(); drawSandbox(); drawNumbers(); rail();
  }).catch(function (err) {
    $("abstract").innerHTML = "<p>Could not load the result files in ui/data/ (" + esc(err.message) + "). Run <code>make analyze</code> to write them, then serve this folder over HTTP.</p>";
  });
})();

(function () {
  "use strict";

  var state = {
    status: null,
    pois: [],
    poiMap: {},
    itinerary: null,
    selectedPoi: null,
    currentPoi: null,
    originSource: "default",
    geoInfo: null,
    geoError: "",
    mapFilter: "route",
    cam: { zoom: 1, cx: 50, cy: 37.5 },
    mapView: null,
    poiDisplayOffsets: null,
    style: "classic",
    mapMarkers: [],
    shareUrl: "",
    askRoute: null,
    askRoutes: null,
    askOptions: null,
    askSelected: 0,
    routeOptions: null,
    lastQuery: "",
    enrichIds: {},
    lastRecognizeText: "",
    photoFile: null
  };

  var recognition = null;
  var recorder = null;
  var recordChunks = [];
  var isRecording = false;

  function $(id) { return document.getElementById(id); }

  function escapeHtml(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, function (char) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char];
    });
  }

  function toast(message) {
    var node = $("toast");
    node.textContent = message;
    node.classList.add("show");
    clearTimeout(node._timer);
    node._timer = setTimeout(function () { node.classList.remove("show"); }, 2600);
  }

  async function api(path, options) {
    var response = await fetch(path, options || {});
    var data = null;
    try { data = await response.json(); } catch (error) { data = {}; }
    if (!response.ok || data.ok === false) {
      var err = new Error(data.error || "请求失败，请稍后再试");
      err.status = response.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  function setBusy(button, busy, label) {
    if (!button) { return; }
    if (busy) {
      if (!button.dataset.original) { button.dataset.original = button.innerHTML; }
      button.disabled = true;
      button.innerHTML = '<span class="dot-spin"></span>' + escapeHtml(label);
    } else {
      button.disabled = false;
      if (button.dataset.original) { button.innerHTML = button.dataset.original; }
    }
  }

  function styleLabel(style) {
    return { classic: "经典", relaxed: "省力", family: "亲子", research: "研学" }[style] || "经典";
  }

  // ---------------- 初始化 ----------------

  document.addEventListener("DOMContentLoaded", init);

  async function init() {
    bindEvents();
    state.cam.cy = WORLD_H / 2;
    drawMap();
    startMapLoop();
    try {
      var results = await Promise.all([api("/api/status"), api("/api/pois")]);
      state.status = results[0];
      state.pois = results[1].pois;
      state.pois.forEach(function (poi) { state.poiMap[poi.id] = poi; });
      preparePoiOffsets();
      renderStatus();
      renderPoiOptions();
      updateAskOrigin();
      drawMap();
    } catch (error) {
      toast("无法连接后端服务，请确认 Flask 已启动");
    }
    var params = new URLSearchParams(location.search);
    if (params.get("q")) {
      $("query").value = params.get("q");
      var style = params.get("style");
      if (style) {
        state.style = style;
        document.querySelectorAll("#style-tabs button").forEach(function (item) {
          item.classList.toggle("active", item.dataset.style === style);
        });
      }
      if (params.get("minutes")) { $("minutes").value = params.get("minutes"); }
      generatePlan();
    }
    window.addEventListener("resize", debounce(drawMap, 120));
  }

  function debounce(fn, wait) {
    var timer = null;
    return function () {
      clearTimeout(timer);
      timer = setTimeout(fn, wait);
    };
  }

  function renderStatus() {
    var status = state.status;
    if (!status) { return; }
    var pill = $("status-pill");
    var modeText = { offline: "离线演示 · 规则引擎", hybrid: "混合模式 · 部分 AI", online: "AI 在线" }[status.mode];
    pill.innerHTML = "<i></i>" + (modeText || "已连接");
    pill.classList.remove("online", "hybrid");
    if (status.mode === "online") { pill.classList.add("online"); }
    if (status.mode === "hybrid") { pill.classList.add("hybrid"); }

    var flags = [
      status.llm && status.llm.configured,
      status.vision && status.vision.configured,
      status.speech && status.speech.configured,
      status.amap && status.amap.enabled
    ];
    var items = document.querySelectorAll("#capabilities span");
    for (var i = 0; i < items.length; i++) {
      items[i].classList.toggle("on", !!flags[i]);
    }
    var note = $("planner-note");
    if (status.mode === "offline") {
      note.textContent = "离线演示：规则解析 + 模板讲解；配置密钥后自动启用大模型与语音。";
    } else if (status.mode === "online") {
      note.textContent = "AI 已连接：规划完成后会自动润色逐站讲解。";
    } else {
      note.textContent = "混合模式：已连接部分 AI 能力，其余环节自动降级。";
    }
    var tip = $("map-tip");
    if (tip) {
      tip.textContent = status.amap && status.amap.enabled
        ? "步行优先使用高德，未匹配点位按示意图估算"
        : "步行时间按示意图距离估算";
    }
  }

  function renderPoiOptions() {
    var select = $("recognize-poi");
    if (!select) { return; }
    var html = '<option value="">识别失败时手动选择点位</option>';
    state.pois.forEach(function (poi) {
      html += '<option value="' + poi.id + '">' + escapeHtml(poi.name) + " · " + escapeHtml(poi.district) + "</option>";
    });
    select.innerHTML = html;
  }

  // ---------------- 事件绑定 ----------------

  function bindEvents() {
    $("plan-btn").addEventListener("click", generatePlan);
    $("query").addEventListener("keydown", function (event) {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) { generatePlan(); }
    });
    document.querySelectorAll("#quick-chips .chip").forEach(function (chip) {
      chip.addEventListener("click", function () {
        $("query").value = chip.dataset.query || "";
        generatePlan();
      });
    });
    document.querySelectorAll("#style-tabs button").forEach(function (button) {
      button.addEventListener("click", function () {
        document.querySelectorAll("#style-tabs button").forEach(function (item) {
          item.classList.toggle("active", item === button);
        });
        state.style = button.dataset.style;
        if (state.lastQuery) { generatePlan(); }
      });
    });

    $("sound-btn").addEventListener("click", speakItinerary);
    $("enrich-btn").addEventListener("click", function () { enrichItinerary(false); });
    $("edit-btn").addEventListener("click", toggleEditPanel);
    $("edit-submit").addEventListener("click", submitEdit);
    $("edit-input").addEventListener("keydown", function (event) {
      if (event.key === "Enter") { submitEdit(); }
    });
    $("qr-btn").addEventListener("click", showQr);
    $("route-tabs").addEventListener("click", function (event) {
      var tab = event.target.closest("[data-route]");
      if (!tab) { return; }
      selectRouteOption(Number(tab.dataset.route));
    });

    var mapCanvas = $("map");
    mapCanvas.addEventListener("pointerdown", onPointerDown);
    mapCanvas.addEventListener("pointermove", onPointerMove);
    mapCanvas.addEventListener("pointerup", onPointerUp);
    mapCanvas.addEventListener("pointercancel", onPointerCancel);
    mapCanvas.addEventListener("wheel", onMapWheel, { passive: false });
    mapCanvas.addEventListener("dblclick", onMapDoubleClick);
    mapCanvas.addEventListener("pointerleave", function () {
      if (!gesture) { mapCanvas.style.cursor = "grab"; }
    });
    $("zoom-in").addEventListener("click", function () { setZoom(state.cam.zoom * 1.3, null, null); });
    $("zoom-out").addEventListener("click", function () { setZoom(state.cam.zoom / 1.3, null, null); });
    $("zoom-reset").addEventListener("click", function () {
      state.cam.zoom = 1;
      state.cam.cx = 50;
      state.cam.cy = WORLD_H / 2;
      clampCamera();
      drawMap();
    });
    $("sheet-close").addEventListener("click", closeSheet);
    $("sheet-body").addEventListener("click", onSheetClick);
    document.querySelectorAll("#map-filter button").forEach(function (button) {
      button.addEventListener("click", function () {
        var filter = button.dataset.filter;
        if (filter === state.mapFilter && filter !== "route") {
          filter = "route";
        }
        setMapFilter(filter);
        drawMap();
      });
    });

    $("timeline").addEventListener("click", function (event) {
      var item = event.target.closest(".tl-body");
      if (!item) { return; }
      var index = Number(item.dataset.index);
      var stop = state.itinerary && state.itinerary.stops[index];
      if (stop) {
        var poi = state.poiMap[stop.poi_id] || stop;
        state.selectedPoi = stop.poi_id;
        centerOnPoi(poi, 0);
        drawMap();
        openStopSheet(poi, stop);
        if (window.innerWidth <= 1060 && $("map-wrap")) {
          $("map-wrap").scrollIntoView({ behavior: "smooth", block: "center" });
        }
      }
    });

    $("photo-input").addEventListener("change", onPhotoChange);
    $("recognize-btn").addEventListener("click", handleRecognize);
    $("recognize-result").addEventListener("click", onRecognizeResultClick);

    $("mic-btn").addEventListener("click", toggleMic);
    $("ask-locate-btn").addEventListener("click", locateForAsk);
    $("ask-btn").addEventListener("click", function () { askQuestion($("voice-text").value.trim()); });
    $("voice-text").addEventListener("keydown", function (event) {
      if (event.key === "Enter") { askQuestion($("voice-text").value.trim()); }
    });
    $("ask-result").addEventListener("click", function (event) {
      var optionBtn = event.target.closest(".ask-option");
      if (optionBtn && state.askOptions) {
        var idx = Number(optionBtn.dataset.option);
        var opt = state.askOptions[idx];
        if (!opt) { return; }
        $("ask-result").querySelectorAll(".ask-option").forEach(function (btn) {
          btn.classList.toggle("active", btn === optionBtn);
        });
        state.askSelected = idx;
        state.selectedPoi = opt.poi.id;
        var line = $("ask-route-line");
        if (line) {
          line.textContent = "当前路线（已选）：" + opt.from_poi.name + " → " + opt.poi.name +
            " · " + Math.round(opt.walking_minutes) + " 分钟 / " + Math.round(opt.meters) + " 米";
        }
        drawMap();
        return;
      }
      if (event.target.closest('[data-action="replay"]')) {
        speak($("ask-result").dataset.answer || "");
      }
      if (event.target.closest('[data-action="show-map"]')) {
        $("map-wrap").scrollIntoView({ behavior: "smooth", block: "center" });
      }
    });
    document.querySelectorAll(".quick-questions button").forEach(function (button) {
      button.addEventListener("click", function () {
        $("voice-text").value = button.dataset.q || "";
        askQuestion(button.dataset.q || "");
      });
    });

    $("research-btn").addEventListener("click", generateResearch);

    $("modal-close").addEventListener("click", closeModal);
    $("modal").addEventListener("click", function (event) {
      if (event.target.dataset.close === "1") { closeModal(); }
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") { closeModal(); }
    });
  }

  // ---------------- F1 路线规划 ----------------

  var planning = false;

  async function generatePlan() {
    if (planning) { return; }
    var query = $("query").value.trim();
    if (!query) {
      toast("先用一句话告诉我：身份、时长和兴趣");
      $("query").focus();
      return;
    }
    planning = true;
    setBusy($("plan-btn"), true, "规划中");
    try {
      var data = await api("/api/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          query: query,
          style: state.style,
          minutes: Number($("minutes").value),
          use_llm: true
        })
      });
      state.lastQuery = query;
      setItinerary(data.itinerary, data.share_url, data.alternative, data.alternative_share_url);
      $("result").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) {
      toast(error.message);
    } finally {
      planning = false;
      setBusy($("plan-btn"), false);
    }
  }

  function setItinerary(itinerary, shareUrl, alternative, alternativeShareUrl) {
    if (alternative && alternative.id && alternative.id !== itinerary.id) {
      state.routeOptions = [
        {
          itinerary: itinerary,
          shareUrl: shareUrl || (location.origin + "/share/" + itinerary.id)
        },
        {
          itinerary: alternative,
          shareUrl: alternativeShareUrl || (location.origin + "/share/" + alternative.id)
        }
      ];
    } else {
      state.routeOptions = null;
    }
    applyItinerary(itinerary, shareUrl);
    renderRouteTabs();
  }

  function routeStartName(itinerary) {
    var stops = itinerary.stops || [];
    return stops.length ? stops[0].name : "";
  }

  function renderRouteTabs() {
    var box = $("route-tabs");
    if (!box) { return; }
    var options = state.routeOptions;
    if (!options || options.length < 2) {
      box.classList.add("hidden");
      box.innerHTML = "";
      return;
    }
    box.innerHTML = options.map(function (opt, index) {
      var it = opt.itinerary;
      var active = state.itinerary && state.itinerary.id === it.id;
      return '<button type="button" class="route-tab' + (active ? " active" : "") +
        '" data-route="' + index + '" role="tab" aria-selected="' + (active ? "true" : "false") + '">' +
        "<b>" + (index === 0 ? "推荐路线" : "备选路线") + " · " + escapeHtml(routeStartName(it)) + "出发</b>" +
        "<span>" + escapeHtml(it.stop_count) + " 站 · " + escapeHtml(it.planned_minutes) + " 分钟 · 步行 " +
        escapeHtml(it.total_walk_minutes) + " 分钟</span></button>";
    }).join("");
    box.classList.remove("hidden");
  }

  function selectRouteOption(index) {
    var options = state.routeOptions;
    if (!options || !options[index]) { return; }
    applyItinerary(options[index].itinerary, options[index].shareUrl);
    renderRouteTabs();
  }

  function applyItinerary(itinerary, shareUrl) {
    state.itinerary = itinerary;
    state.shareUrl = shareUrl || (location.origin + "/share/" + itinerary.id);
    state.selectedPoi = itinerary.stops.length ? itinerary.stops[0].poi_id : null;
    state.askRoute = null;
    state.askRoutes = null;
    state.askOptions = null;
    resetMapView();
    $("result").classList.remove("hidden");
    $("result-head").classList.remove("hidden");
    $("timeline-card").classList.remove("hidden");
    $("result-grid").classList.remove("solo");
    $("it-title").textContent = itinerary.title;
    $("it-meta").textContent = [
      itinerary.audience,
      styleLabel(itinerary.style) + "路线",
      itinerary.start_time + " — " + itinerary.end_time,
      itinerary.stop_count + " 站",
      "生成于 " + itinerary.created_at
    ].join(" · ");
    $("pdf-link").href = "/api/itinerary/" + itinerary.id + "/export.pdf";
    $("enrich-btn").classList.toggle("hidden", !itinerary.can_enrich);
    $("enrich-btn").disabled = false;
    $("enrich-btn").textContent = "✦ AI 润色讲解";
    $("edit-panel").classList.add("hidden");
    renderStats(itinerary);
    renderTimeline(itinerary);
    renderNotes(itinerary);
    renderResearch(itinerary);
    requestAnimationFrame(drawMap);
    if (itinerary.can_enrich && !state.enrichIds[itinerary.id]) {
      setTimeout(function () { enrichItinerary(true); }, 700);
    }
  }

  function renderStats(itinerary) {
    var stats = [
      [itinerary.stop_count, "站点"],
      [itinerary.total_visit_minutes, "参观分钟"],
      [itinerary.total_walk_minutes, "步行分钟"],
      [itinerary.planned_minutes, "行程分钟"]
    ];
    $("stats").innerHTML = stats.map(function (item) {
      return '<div class="stat"><b>' + escapeHtml(item[0]) + "</b><span>" + escapeHtml(item[1]) + "</span></div>";
    }).join("");
  }

  function renderTimeline(itinerary) {
    var html = itinerary.stops.map(function (stop, index) {
      var meta = ['<span>' + escapeHtml(stop.category) + " · " + escapeHtml(stop.district) + "</span>"];
      if (index === 0) {
        meta.push("<span>起点</span>");
      } else {
        meta.push("<span>步行 " + escapeHtml(Math.round(stop.travel_minutes_from_prev)) + " 分钟</span>");
      }
      if (stop.wait_minutes > 0) { meta.push("<em>等待 " + escapeHtml(stop.wait_minutes) + " 分钟</em>"); }
      meta.push("<span>停留 " + escapeHtml(stop.visit_minutes) + " 分钟</span>");

      var tags = (stop.tags || []).slice(0, 4).map(function (tag) {
        return "<span>" + escapeHtml(tag) + "</span>";
      }).join("");

      var explanation = stop.explanation || "讲解正在准备中…";
      var tip = "";
      if (stop.research_task) { tip += '<div class="tl-tip">研学任务：' + escapeHtml(stop.research_task) + "</div>"; }
      if (stop.safety_tip) { tip += '<div class="tl-tip">安全提示：' + escapeHtml(stop.safety_tip) + "</div>"; }

      return '<div class="tl-item">' +
        '<div class="tl-rail"><span class="tl-num">' + (index + 1) + "</span></div>" +
        '<div class="tl-body" data-index="' + index + '">' +
          '<div class="tl-top"><h4 class="tl-name">' + escapeHtml(stop.name) + "</h4>" +
          '<span class="tl-time">' + escapeHtml(stop.arrive) + " — " + escapeHtml(stop.end) + "</span></div>" +
          '<div class="tl-meta">' + meta.join("") + "</div>" +
          '<p class="tl-desc' + (explanation.length > 78 ? " clamp" : "") + '">' + escapeHtml(explanation) + "</p>" +
          (tags ? '<div class="tl-tags">' + tags + "</div>" : "") +
          tip +
        "</div>" +
      "</div>";
    }).join("");
    $("timeline").innerHTML = html;
  }

  function renderNotes(itinerary) {
    var notes = itinerary.notes || [];
    if (!notes.length) {
      $("notes").innerHTML = "";
      return;
    }
    $("notes").innerHTML = "<ul>" + notes.map(function (note) {
      return "<li>" + escapeHtml(note) + "</li>";
    }).join("") + "</ul>";
  }

  function renderResearch(itinerary) {
    var panel = $("research-panel");
    var research = itinerary.research;
    if (!research) {
      panel.classList.add("hidden");
      panel.innerHTML = "";
      return;
    }
    var objectives = (research.objectives || []).map(function (item) { return "<li>" + escapeHtml(item) + "</li>"; }).join("");
    var safety = (research.safety || []).map(function (item) { return "<li>" + escapeHtml(item) + "</li>"; }).join("");
    panel.innerHTML = "<h4>研学备案建议 · " + escapeHtml(research.grade) + "</h4>" +
      "<ul>" + objectives + "</ul>" +
      '<div class="safety-list"><ul>' + safety + "</ul></div>";
    panel.classList.remove("hidden");
  }

  async function enrichItinerary(auto) {
    var itinerary = state.itinerary;
    if (!itinerary || !itinerary.can_enrich || state.enrichIds[itinerary.id]) { return; }
    state.enrichIds[itinerary.id] = true;
    var button = $("enrich-btn");
    button.disabled = true;
    button.textContent = "✦ AI 讲解生成中…";
    try {
      var data = await api("/api/itinerary/" + itinerary.id + "/explain", { method: "POST" });
      if (state.itinerary && state.itinerary.id === itinerary.id) {
        state.itinerary = data.itinerary;
        renderTimeline(data.itinerary);
        renderNotes(data.itinerary);
        renderResearch(data.itinerary);
        button.textContent = "✦ 讲解已生成";
        button.classList.add("hidden");
      }
      if (!auto) { toast("AI 讲解已生成"); }
    } catch (error) {
      delete state.enrichIds[itinerary.id];
      button.disabled = false;
      button.textContent = "✦ AI 润色讲解";
      if (!auto) { toast(error.message); }
    }
  }

  // ---------------- F5 行程修改 ----------------

  function toggleEditPanel() {
    var panel = $("edit-panel");
    panel.classList.toggle("hidden");
    if (!panel.classList.contains("hidden")) {
      $("edit-input").focus();
    }
  }

  async function submitEdit() {
    if (!state.itinerary) { return; }
    var instruction = $("edit-input").value.trim();
    if (!instruction) {
      toast("请输入修改要求，例如“第二站换成校史馆”");
      return;
    }
    var button = $("edit-submit");
    setBusy(button, true, "调整中");
    $("edit-hint").textContent = "正在重排相关时段…";
    try {
      var data = await api("/api/replan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ itinerary_id: state.itinerary.id, instruction: instruction })
      });
      setItinerary(data.itinerary, data.share_url);
      $("edit-input").value = "";
      $("edit-hint").textContent = "调整后只重排相关时段，前面的安排保持不变。";
      toast("行程已调整");
    } catch (error) {
      $("edit-hint").textContent = error.message;
    } finally {
      setBusy(button, false);
    }
  }

  // ---------------- F2 研学方案 ----------------

  async function generateResearch() {
    var grade = $("research-grade").value.trim() || "初中";
    var theme = $("research-theme").value.trim() || "校园文化与科学探究";
    var button = $("research-btn");
    setBusy(button, true, "生成中");
    try {
      var data = await api("/api/research", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          grade: grade,
          theme: theme,
          minutes: Number($("research-minutes").value),
          style: "research"
        })
      });
      state.style = "research";
      document.querySelectorAll("#style-tabs button").forEach(function (item) {
        item.classList.toggle("active", item.dataset.style === "research");
      });
      $("query").value = grade + " " + theme + " 研学";
      state.lastQuery = $("query").value;
      setItinerary(data.itinerary, data.share_url, data.alternative, data.alternative_share_url);
      $("result").scrollIntoView({ behavior: "smooth", block: "start" });
      toast("研学方案已生成，可导出 PDF 备案");
    } catch (error) {
      toast(error.message);
    } finally {
      setBusy(button, false);
    }
  }

  // ---------------- F3 拍照识别 ----------------

  function onPhotoChange(event) {
    var file = event.target.files && event.target.files[0];
    if (!file) { return; }
    state.photoFile = file;
    state.photoUploadPromise = compressImage(file).catch(function () { return file; });
    event.target.value = "";
    var preview = $("photo-preview");
    preview.src = URL.createObjectURL(file);
    preview.classList.remove("hidden");
    $("upload-placeholder").classList.add("hidden");
    $("recognize-result").classList.add("hidden");
  }

  function compressImage(file) {
    return new Promise(function (resolve, reject) {
      var url = URL.createObjectURL(file);
      var img = new Image();
      img.onload = function () {
        URL.revokeObjectURL(url);
        var srcW = img.naturalWidth || img.width;
        var srcH = img.naturalHeight || img.height;
        if (!srcW || !srcH) { reject(new Error("bad image")); return; }
        var maxSide = 1600;
        var scale = Math.min(1, maxSide / Math.max(srcW, srcH));
        var w = Math.max(1, Math.round(srcW * scale));
        var h = Math.max(1, Math.round(srcH * scale));
        var canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        var ctx = canvas.getContext("2d");
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(0, 0, w, h);
        ctx.drawImage(img, 0, 0, w, h);
        canvas.toBlob(function (blob) {
          if (blob && blob.size) { resolve(blob); } else { reject(new Error("compress failed")); }
        }, "image/jpeg", 0.86);
      };
      img.onerror = function () {
        URL.revokeObjectURL(url);
        reject(new Error("load failed"));
      };
      img.src = url;
    });
  }

  async function handleRecognize() {
    if (!state.photoFile) {
      toast("请先拍照或选择一张图片");
      return;
    }
    var button = $("recognize-btn");
    var resultBox = $("recognize-result");
    resultBox.classList.remove("hidden");
    resultBox.innerHTML = '<p class="mini-meta">正在识别图片与文字，请稍候…</p>';
    setBusy(button, true, "识别中");
    var form = new FormData();
    var uploadBlob = state.photoFile;
    if (state.photoUploadPromise) {
      try { uploadBlob = await state.photoUploadPromise; } catch (error) { uploadBlob = state.photoFile; }
    }
    form.append("image", uploadBlob, "photo.jpg");
    form.append("poi_id", $("recognize-poi").value);
    try {
      var response = await fetch("/api/recognize", { method: "POST", body: form });
      var data = await response.json();
      if (!response.ok || data.ok === false) {
        throw new Error(data.error || "识别失败");
      }
      if (data.need_manual) {
        var candidates = data.candidates || [];
        var chips = candidates.map(function (poi) {
          return '<button type="button" data-poi="' + poi.id + '">' + escapeHtml(poi.name) + "</button>";
        }).join("");
        resultBox.innerHTML = "<h4>需要手动确认</h4><p>" + escapeHtml(data.message || "") +
          '</p><div class="candidate-row">' + chips + "</div>" +
          '<p class="mini-meta">也可以在下方下拉框中选择点位后重新识别。</p>';
        return;
      }
      state.lastRecognizeText = data.explanation || "";
      var keywords = (data.vision && data.vision.keywords || []).map(function (item) { return item.keyword; }).join("、");
      var ocr = data.vision && data.vision.ocr_text;
      var vlm = data.vision && data.vision.vlm;
      var meta = [data.poi.category, data.poi.district, data.poi.open_time].filter(Boolean).join(" · ");
      resultBox.innerHTML = "<h4>" + escapeHtml(data.poi.name) + "</h4>" +
        '<p class="mini-meta">' + escapeHtml(meta) + "</p>" +
        "<p>" + escapeHtml(data.explanation) + "</p>" +
        '<p class="mini-meta">' + (keywords ? "识别关键词：" + escapeHtml(keywords) : "图像识别未返回可靠关键词") +
        (ocr ? " · OCR：" + escapeHtml(ocr) : "") + "</p>" +
        (vlm && vlm.keyword ? '<p class="mini-meta">视觉大模型（' + escapeHtml(vlm.model || "多模态") +
          "）：" + escapeHtml(vlm.keyword) + (vlm.reason ? " · " + escapeHtml(vlm.reason) : "") + "</p>" : "") +
        '<div class="play-row"><button type="button" data-action="play-rec">▶ 播放讲解</button>' +
        '<button type="button" data-action="speak-rec">浏览器播报</button></div>';
      if (data.audio) { playAudio(data.audio, data.audio_mime); }
    } catch (error) {
      resultBox.innerHTML = "<h4>识别没有完成</h4><p>" + escapeHtml(error.message) + "</p>";
    } finally {
      setBusy(button, false);
    }
  }

  function onRecognizeResultClick(event) {
    var candidate = event.target.closest("[data-poi]");
    if (candidate) {
      $("recognize-poi").value = candidate.dataset.poi;
      handleRecognize();
      return;
    }
    var action = event.target.closest("[data-action]");
    if (!action) { return; }
    if (action.dataset.action === "play-rec") {
      if (!state.lastRecognizeText) { return; }
      speak(state.lastRecognizeText);
    }
    if (action.dataset.action === "speak-rec") { speak(state.lastRecognizeText); }
  }

  // ---------------- F4 语音问路 ----------------

  async function toggleMic() {
    if (isRecording) {
      stopRecording();
      return;
    }
    var speechConfigured = state.status && state.status.speech && state.status.speech.configured;
    if (speechConfigured && navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder) {
      startRecording();
      return;
    }
    startBrowserRecognition();
  }

  async function startRecording() {
    try {
      var stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      recordChunks = [];
      recorder = new MediaRecorder(stream);
      recorder.ondataavailable = function (event) {
        if (event.data && event.data.size > 0) { recordChunks.push(event.data); }
      };
      recorder.onstop = function () {
        stream.getTracks().forEach(function (track) { track.stop(); });
        isRecording = false;
        updateMicUi(false);
        var blob = new Blob(recordChunks, { type: recorder.mimeType || "audio/webm" });
        sendAudio(blob);
      };
      recorder.start();
      isRecording = true;
      updateMicUi(true);
    } catch (error) {
      toast("没有拿到麦克风权限，改用浏览器语音识别");
      startBrowserRecognition();
    }
  }

  function stopRecording() {
    if (recorder && recorder.state !== "inactive") {
      $("mic-hint").textContent = "正在识别语音…";
      recorder.stop();
    }
  }

  function updateMicUi(active) {
    var button = $("mic-btn");
    button.classList.toggle("recording", active);
    button.querySelector("strong").textContent = active ? "正在聆听…再次点击结束" : "按下开始说话";
    $("mic-hint").textContent = active ? "说完后再次点击按钮" : "点击后授权麦克风，再次点击结束";
  }

  async function sendAudio(blob) {
    try {
      var wav = await blobToWav(blob);
      var form = new FormData();
      form.append("audio", wav, "voice.wav");
      var response = await fetch("/api/speech/asr", { method: "POST", body: form });
      var data = await response.json();
      if (!response.ok || !data.ok) { throw new Error("asr unavailable"); }
      $("voice-text").value = data.text;
      askQuestion(data.text);
    } catch (error) {
      startBrowserRecognition();
    }
  }

  function startBrowserRecognition() {
    var SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognition) {
      toast("当前浏览器不支持语音识别，请直接输入问题");
      return;
    }
    try {
      recognition = new SpeechRecognition();
      recognition.lang = "zh-CN";
      recognition.interimResults = false;
      recognition.maxAlternatives = 1;
      recognition.onstart = function () {
        isRecording = true;
        updateMicUi(true);
        $("mic-hint").textContent = "浏览器正在听取问题…";
      };
      recognition.onresult = function (event) {
        var text = event.results[0][0].transcript;
        $("voice-text").value = text;
        askQuestion(text);
      };
      recognition.onerror = function (event) {
        toast(event.error === "not-allowed" ? "麦克风权限被拒绝" : "语音识别没有成功，请直接输入");
      };
      recognition.onend = function () {
        isRecording = false;
        updateMicUi(false);
      };
      recognition.start();
    } catch (error) {
      toast("语音识别启动失败，请直接输入问题");
    }
  }

  async function blobToWav(blob) {
    var arrayBuffer = await blob.arrayBuffer();
    var AudioCtx = window.AudioContext || window.webkitAudioContext;
    var context = new AudioCtx();
    var audioBuffer = await context.decodeAudioData(arrayBuffer.slice(0));
    var sampleRate = 16000;
    var frames = Math.ceil(audioBuffer.duration * sampleRate);
    var OfflineCtx = window.OfflineAudioContext || window.webkitOfflineAudioContext;
    var offline = new OfflineCtx(1, frames, sampleRate);
    var source = offline.createBufferSource();
    source.buffer = audioBuffer;
    source.connect(offline.destination);
    source.start(0);
    var rendered = await offline.startRendering();
    if (context.close) { context.close(); }
    return encodeWav(rendered.getChannelData(0), sampleRate);
  }

  function encodeWav(samples, sampleRate) {
    var buffer = new ArrayBuffer(44 + samples.length * 2);
    var view = new DataView(buffer);
    writeString(view, 0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    writeString(view, 8, "WAVE");
    writeString(view, 12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, sampleRate, true);
    view.setUint32(28, sampleRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeString(view, 36, "data");
    view.setUint32(40, samples.length * 2, true);
    var offset = 44;
    for (var i = 0; i < samples.length; i++) {
      var sample = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(offset, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true);
      offset += 2;
    }
    return new Blob([view], { type: "audio/wav" });
  }

  function writeString(view, offset, text) {
    for (var i = 0; i < text.length; i++) {
      view.setUint8(offset + i, text.charCodeAt(i));
    }
  }

  function currentOriginId() {
    return state.currentPoi || "P01";
  }

  function updateAskOrigin() {
    var label = $("ask-origin");
    if (!label) { return; }
    var origin = state.poiMap[currentOriginId()];
    var name = origin ? origin.name : "大门";
    var text;
    if (state.geoError) {
      text = "问路起点：" + name + (state.currentPoi ? "（已自选）" : "（默认）") +
        " · 定位失败：" + state.geoError + "；可点地图图钉自选起点";
    } else if (state.originSource === "geo" && state.geoInfo) {
      text = "问路起点：" + name + "（来自定位，距你约 " + Math.round(state.geoInfo.distance_m) +
        " 米；可点地图图钉改选）";
    } else if (state.currentPoi) {
      text = "问路起点：" + name + "（已自选；点击地图图钉可更换，或点“定位我附近”）";
    } else {
      text = "问路起点：大门（未获取定位时默认；点击地图图钉可自选起点）";
    }
    label.textContent = text;
  }

  function locateForAsk() {
    var button = $("ask-locate-btn");
    var fallbackName = (state.poiMap[currentOriginId()] || {}).name || "大门";
    if (!navigator.geolocation) {
      state.geoError = "当前浏览器不支持定位";
      updateAskOrigin();
      toast("当前浏览器不支持定位，问路起点保持为 " + fallbackName);
      return;
    }
    if (window.isSecureContext === false) {
      state.geoError = "定位需要 HTTPS 页面";
      updateAskOrigin();
      toast("定位需要 HTTPS 页面，请用 https 地址打开本页面");
      return;
    }
    setBusy(button, true, "定位中");
    state.geoError = "";
    updateAskOrigin();
    var settled = false;

    function failWith(reason) {
      if (settled) { return; }
      settled = true;
      setBusy(button, false);
      state.geoError = reason;
      updateAskOrigin();
      toast("定位失败：" + reason + "；问路起点保持为 " + fallbackName);
    }

    function onPosition(position) {
      if (settled) { return; }
      settled = true;
      api("/api/locate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          lat: position.coords.latitude,
          lng: position.coords.longitude,
          accuracy: position.coords.accuracy
        })
      }).then(function (data) {
        state.currentPoi = data.poi.id;
        state.originSource = "geo";
        state.geoInfo = data;
        state.geoError = "";
        state.selectedPoi = data.poi.id;
        updateAskOrigin();
        centerOnPoi(state.poiMap[data.poi.id] || data.poi, 1.25);
        drawMap();
        toast(data.message || ("已定位到 " + data.poi.name));
      }).catch(function () {
        state.geoError = "位置解析失败";
        updateAskOrigin();
        toast("定位解析失败，问路起点保持为 " + fallbackName);
      }).then(function () {
        setBusy(button, false);
      });
    }

    function attempt(highAccuracy, timeout, allowRetry) {
      navigator.geolocation.getCurrentPosition(onPosition, function (error) {
        var code = error && error.code;
        // 室内高精度定位常超时/不可用：自动退回到网络粗略定位再试一次
        if (allowRetry && (code === 2 || code === 3 || !code)) {
          attempt(false, 12000, false);
          return;
        }
        var reason;
        if (code === 1) {
          reason = "定位权限被拒绝，请在浏览器网站设置中允许位置权限";
        } else if (code === 3) {
          reason = "定位超时";
        } else {
          reason = "无法获取位置，请开启设备定位服务或到开阔处重试";
        }
        failWith(reason);
      }, { enableHighAccuracy: highAccuracy, timeout: timeout, maximumAge: 300000 });
    }

    attempt(true, 8000, true);
  }

  async function askQuestion(question) {
    if (!question) {
      toast("请先说出或输入一个问题");
      return;
    }
    var box = $("ask-result");
    box.classList.remove("hidden");
    box.innerHTML = '<p class="mini-meta">正在查询校园点位…</p>';
    var current = currentOriginId();
    try {
      var data = await api("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: question, current_poi: current })
      });
      var optionColors = ["#2f8ab5", "#d97a2b"];
      var options = data.options || [];
      var optionsHtml = "";
      if (options.length) {
        optionsHtml = '<div class="ask-options">' + options.map(function (opt, idx) {
          var color = optionColors[idx % optionColors.length];
          return '<button type="button" class="ask-option' + (idx === 0 ? " active" : "") +
            '" data-option="' + idx + '" style="--opt-color:' + color + '"><b><i class="opt-dot" style="background:' +
            color + '"></i>' + escapeHtml(opt.poi.name) + "</b><span>" +
            escapeHtml(Math.round(opt.walking_minutes)) + " 分钟 · " +
            escapeHtml(Math.round(opt.meters)) + " 米</span></button>";
        }).join("") + '</div><p class="ask-options-tip">两条路线均已标在地图上（蓝 / 橙虚线），点击卡片可切换选中路线</p>';
      }
      var routeLine = "";
      var selectedOption = options.length ? options[0] : null;
      if (selectedOption) {
        routeLine = '<div class="answer-route" id="ask-route-line">当前路线（已选）：' +
          escapeHtml(selectedOption.from_poi.name) + " → " + escapeHtml(selectedOption.poi.name) +
          " · " + escapeHtml(Math.round(selectedOption.walking_minutes)) + " 分钟 / " +
          escapeHtml(Math.round(selectedOption.meters)) + " 米</div>";
      } else if (data.walking_minutes != null && data.poi) {
        routeLine = '<div class="answer-route" id="ask-route-line">路线：' + escapeHtml(data.from_poi.name) + " → " +
          escapeHtml(data.poi.name) + " · " + escapeHtml(data.walking_minutes) + " 分钟 / " +
          escapeHtml(data.meters) + " 米</div>";
      }
      box.innerHTML = "<h4>“" + escapeHtml(question) + "”</h4>" +
        "<p>" + escapeHtml(data.answer) + "</p>" + optionsHtml + routeLine +
        '<div class="play-row"><button type="button" data-action="replay">▶ 再播一遍</button>' +
        (options.length > 1 ? '<button type="button" data-action="show-map">地图上查看两条路线</button>' :
          (routeLine ? '<button type="button" data-action="show-map">查看地图路线</button>' : "")) +
        "</div>";
      box.dataset.answer = data.answer;
      state.askOptions = options.length ? options : null;
      state.askSelected = 0;
      if (options.length) {
        state.askRoutes = options.map(function (opt, idx) {
          return {
            route: opt.route || [],
            name: opt.poi.name,
            poi: opt.poi,
            color: optionColors[idx % optionColors.length]
          };
        });
        state.askRoute = null;
        state.selectedPoi = selectedOption.poi.id;
      } else {
        state.askRoutes = null;
        if (data.route && data.route.length > 1) {
          state.askRoute = data.route;
        } else {
          state.askRoute = null;
        }
        if (data.poi) { state.selectedPoi = data.poi.id; }
      }
      drawMap();
      if (data.audio) {
        playAudio(data.audio, data.audio_mime);
      } else {
        speak(data.answer);
      }
    } catch (error) {
      box.innerHTML = "<p>" + escapeHtml(error.message) + "</p>";
    }
  }

  // ---------------- 语音播放 ----------------

  function speak(text) {
    if (!text) { return; }
    if (!window.speechSynthesis) { toast("当前浏览器不支持语音播报"); return; }
    window.speechSynthesis.cancel();
    var utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = "zh-CN";
    utterance.rate = 0.98;
    utterance.pitch = 1.02;
    window.speechSynthesis.speak(utterance);
  }

  function speakItinerary() {
    if (!state.itinerary) { return; }
    var text = state.itinerary.stops.map(function (stop, index) {
      return "第" + (index + 1) + "站，" + stop.name + "。" + (stop.explanation || "");
    }).join(" ");
    speak(text);
  }

  function playAudio(base64, mime) {
    if (!base64) { return false; }
    try {
      var audio = new Audio("data:" + (mime || "audio/mpeg") + ";base64," + base64);
      var promise = audio.play();
      if (promise && promise.catch) { promise.catch(function () {}); }
      return true;
    } catch (error) {
      return false;
    }
  }

  // ---------------- F6 二维码 ----------------

  function showQr() {
    if (!state.itinerary) { return; }
    var id = state.itinerary.id;
    var share = state.shareUrl || (location.origin + "/share/" + id);
    openModal("<h3>扫码查看行程</h3>" +
      '<p class="modal-meta">用手机扫描二维码，打开可分享的行程单。</p>' +
      '<img class="qr" src="/api/itinerary/' + id + '/qrcode.png" alt="行程二维码">' +
      '<p class="share-link">' + escapeHtml(share) + "</p>");
  }

  // ---------------- 地图（卡通手绘风） ----------------

  var IMG_W = 1280;
  var IMG_H = 1723;
  var IMG_CROP_TOP = 130;
  var WORLD_W = 100;
  var WORLD_H = (IMG_H - IMG_CROP_TOP) / IMG_W * 100;
  var MAP_IMAGE_URL = "/static/img/campus_map.jpg?v=20261217hd";
  var mapImage = new Image();
  var mapImageReady = false;
  mapImage.onload = function () {
    mapImageReady = true;
    drawMap();
  };
  mapImage.src = MAP_IMAGE_URL;

  // 参考示意图百分比坐标 → 地图世界坐标（裁剪掉顶部标题后的图片宽 100、高约 124.45）
  function pctToWorld(xPct, yPct) {
    return [xPct, (yPct / 100 * IMG_H - IMG_CROP_TOP) / IMG_W * 100];
  }

  var CATEGORY_GROUPS = {
    "教学": "teach",
    "图书馆": "teach",
    "广场景观": "scenic",
    "体育": "sport",
    "生活": "life",
    "宿舍": "life",
    "入口": "gate",
    "停车": "gate"
  };

  var CATEGORY_META = {
    teach: { label: "教学", color: "#3f80c9", dark: "#285a94", soft: "#e4eefb" },
    scenic: { label: "景观", color: "#4b9e63", dark: "#2c6d40", soft: "#e3f4e6" },
    sport: { label: "体育", color: "#e08a30", dark: "#9c5714", soft: "#fdeedb" },
    life: { label: "生活", color: "#d9675a", dark: "#9c3f35", soft: "#fbe4e0" },
    gate: { label: "入口", color: "#7b6bb5", dark: "#544688", soft: "#ece8fa" }
  };

  // 百分比坐标（基于参考示意图 x%, y%）转世界坐标
  function pctPath(points) {
    return points.map(function (point) {
      return [point[0], point[1] * WORLD_H / 100];
    });
  }

  // 装饰性建筑：按参考示意图中的建筑色块位置整理 [x%, y%, 宽%, 高%, 旋转, 类型]
  var BUILDINGS = [
    // 西部教学组团
    [6.6, 19.2, 5.6, 3.4, 0.03, "teach"],
    [7.2, 24.0, 5.6, 3.0, -0.03, "teach"],
    [7.6, 31.2, 5.2, 3.0, 0.02, "teach"],
    [22.8, 19.2, 7.6, 4.8, -0.03, "teach"],
    [19.2, 25.4, 4.2, 2.8, 0.02, "teach"],
    [24.4, 26.8, 4.2, 2.8, -0.02, "teach"],
    [16.2, 28.8, 4.2, 2.6, 0.03, "teach"],
    [19.2, 31.6, 4.2, 2.6, -0.03, "teach"],
    [27.2, 36.8, 4.2, 4.8, 0.02, "teach"],
    [17.0, 40.2, 6.2, 4.4, -0.02, "teach"],
    [26.8, 46.4, 5.4, 4.8, 0.02, "teach"],
    [27.0, 53.4, 5.4, 4.4, -0.02, "teach"],
    [9.8, 38.0, 4.4, 7.4, 0.01, "teach"],
    // 核心场馆与东部教学组团
    [36.6, 43.8, 9.2, 6.0, 0, "library"],
    [51.0, 18.6, 5.4, 3.4, 0, "culture"],
    [48.8, 22.5, 4.2, 2.4, 0.01, "teach"],
    [53.2, 22.5, 4.2, 2.4, -0.01, "teach"],
    [48.8, 26.5, 4.2, 2.4, -0.01, "teach"],
    [53.2, 26.5, 4.2, 2.4, 0.01, "teach"],
    [59.2, 23.0, 4.4, 3.4, 0.01, "teach"],
    // 东部体育区
    [65.0, 18.8, 6.0, 4.2, 0, "dome"],
    [72.8, 26.2, 7.8, 9.2, 0, "track"],
    [86.0, 26.0, 8.0, 7.2, 0, "stadium"],
    [81.0, 17.4, 11.0, 2.6, 0, "teach"],
    [77.5, 32.2, 7.0, 2.2, 0, "stadium"],
    // 梅苑宿舍区
    [53.0, 30.0, 3.2, 1.6, 0, "dorm"],
    [53.8, 32.4, 3.2, 1.6, 0.02, "dorm"],
    [58.6, 30.8, 3.2, 1.6, -0.02, "dorm"],
    [50.8, 35.2, 3.2, 1.5, 0, "dorm"],
    [51.4, 37.2, 3.2, 1.5, 0.02, "dorm"],
    [58.4, 34.8, 3.2, 1.5, -0.02, "dorm"],
    [58.4, 36.8, 3.2, 1.5, 0, "dorm"],
    // 生活区
    [58.0, 42.0, 6.0, 4.6, 0, "dining"],
    [47.4, 46.6, 4.0, 1.6, 0, "dorm"],
    [47.0, 50.6, 4.0, 3.4, 0.01, "dorm"],
    [56.4, 48.6, 3.6, 1.8, 0, "dorm"],
    [57.0, 52.2, 3.2, 2.0, -0.02, "dorm"],
    [51.4, 54.4, 2.6, 3.4, 0, "hospital"],
    [19.6, 60.6, 7.0, 4.0, 0.02, "dining"],
    // 南部研学区
    [27.0, 73.6, 5.0, 7.6, 0, "teach"],
    [35.0, 79.0, 4.4, 3.4, 0, "culture"],
    [22.6, 84.0, 4.4, 2.4, 0.02, "teach"],
    [22.0, 86.6, 4.0, 2.2, -0.02, "teach"],
    [27.2, 86.6, 4.0, 2.2, 0.02, "teach"],
    [24.6, 93.2, 3.6, 2.4, 0, "dining"],
    [47.2, 88.0, 8.0, 10.0, 0, "track"],
    // 松苑 / 竹苑宿舍
    [17.5, 70.0, 3.8, 1.8, -0.03, "dorm"],
    [16.2, 73.6, 3.8, 1.8, 0.03, "dorm"],
    [19.5, 77.2, 3.8, 1.8, -0.02, "dorm"],
    [17.8, 80.8, 3.8, 1.8, 0.02, "dorm"],
    [48.0, 58.2, 3.0, 1.4, -0.05, "dorm"],
    [48.9, 60.5, 3.0, 1.5, -0.1, "dorm"],
    [49.6, 65.5, 3.0, 1.4, -0.22, "dorm"],
    [51.4, 70.3, 3.0, 1.4, -0.28, "dorm"],
    [54.0, 75.2, 3.0, 1.4, -0.3, "dorm"],
    [57.0, 80.0, 3.0, 1.4, -0.32, "dorm"],
    [61.3, 85.0, 3.0, 1.4, -0.32, "dorm"],
    [65.5, 89.6, 3.0, 1.4, -0.3, "dorm"],
    [61.7, 76.0, 3.0, 1.4, -0.32, "dorm"],
    [64.6, 81.0, 3.0, 1.4, -0.32, "dorm"],
    [68.8, 86.0, 3.0, 1.4, -0.32, "dorm"],
    [74.1, 91.0, 3.0, 1.4, -0.3, "dorm"],
    [76.8, 95.0, 3.0, 1.4, -0.28, "dorm"]
  ].map(function (item) {
    return {
      x: item[0],
      y: item[1] * WORLD_H / 100,
      w: item[2],
      h: item[3] * WORLD_H / 100,
      rot: item[4] || 0,
      type: item[5]
    };
  });

  // 道路按参考示意图的道路网格整理（白色道路）
  var ROADS = [
    pctPath([[4.5, 15.8], [14, 15.7], [22, 15.6], [31, 15.9], [39, 16.5], [46, 16.0], [54, 15.8], [62, 16.0], [70, 15.8], [78, 15.2], [86, 15.2], [91.5, 15.8]]),
    pctPath([[32, 9.8], [32, 12.6], [31.2, 15.7], [30.8, 24], [30.8, 32], [30.8, 38.9], [30.8, 48], [30.8, 57.5], [30.8, 66.5], [30.8, 78], [30.8, 90], [31, 98]]),
    pctPath([[13.2, 15.7], [13.2, 24], [13.2, 32], [13.2, 38.9], [13.2, 48], [13.2, 57.5]]),
    pctPath([[46.2, 16.0], [46.2, 24], [46.2, 32], [46.2, 38.9]]),
    pctPath([[44.2, 38.9], [44.2, 46], [44.2, 52], [44.2, 57.5]]),
    pctPath([[68.8, 15.8], [68.8, 22], [68.8, 28], [68.8, 34.5]]),
    pctPath([[78.8, 19.6], [78.8, 25], [78.8, 30], [78.8, 34.5]]),
    pctPath([[30.8, 38.9], [38, 38.8], [44.2, 38.9], [46.2, 38.9], [54, 39.0], [60, 38.8], [68.8, 38.8]]),
    pctPath([[13.2, 57.5], [20, 57.8], [30.8, 57.5], [38, 57.8], [46, 57.6], [53, 57.5]]),
    pctPath([[13.2, 66.5], [20, 66.8], [30.8, 66.5], [38, 66.8], [46, 66.6], [52, 66.5]]),
    pctPath([[50.5, 57.6], [51.5, 62], [53, 67], [55.2, 72], [58.4, 77], [62.4, 82], [66.6, 87], [70.4, 92], [73, 97]])
  ];

  // 校区轮廓：按《长清湖校区示意图》的实际形状整理（顶部宽、中段收窄、南部斜向展开）
  var CAMPUS_OUTLINE = [
    [4, 7.95], [48, 7.95], [92, 7.95], [92, 15.75], [92, 23.25], [92, 23.75],
    [86, 25.2], [70.2, 26.4],
    [68.8, 29.25], [66.5, 32.25], [62.4, 35.25], [61.8, 39.75], [58, 42.75],
    [56.8, 46.1], [52.8, 48.75], [53.8, 50.6], [58, 53.25], [63, 55.9], [69, 59.25],
    [73.5, 62.25], [77.5, 65.25], [82, 68.6], [86.6, 72.4], [88, 74.4],
    [70, 74.7], [45, 74.7], [24.5, 74.6],
    [22, 71.25], [19.5, 68.25], [16, 65.25], [11.5, 62.25], [8, 60.75],
    [7, 54.75], [8.5, 51.75], [8.5, 49.5], [6.8, 45.75], [6.5, 41.25],
    [6.5, 32.25], [5.5, 27.75], [4.5, 24.75], [4, 23.25], [4, 15.75]
  ];

  var PATHS = [
    [[17, 20], [22, 24], [26, 32]],
    [[36, 33], [40, 36], [44, 38]],
    [[14, 50], [20, 53], [26, 56]],
    [[33, 68], [35, 73], [34, 78]],
    [[72, 18], [75, 23], [76, 28]]
  ];

  var ZONE_LABELS = [
    ["教学核心区", 17, 37.2],
    ["体育运动区", 69.5, 24.6],
    ["生活服务区", 40, 45.6],
    ["南部研学区", 36, 71.2],
    ["明心湖", 43.4, 25.4]
  ];

  var EXTERNAL_LABELS = [
    ["大学路", 20, 6.2],
    ["双龙山路", 68.5, 41.5]
  ];

  // 道路名称 [文字, 世界x, 世界y, 旋转角度]
  var ROAD_LABELS = [
    ["文渊路", 27, 15.5 * 0.75, 0],
    ["笃行路", 13.2, 24.5 * 0.75, -90],
    ["明德路", 46.2, 27.5 * 0.75, -90],
    ["文津路", 48.0, 38.9 * 0.75, 0],
    ["文溯路", 26.0, 57.5 * 0.75, 0],
    ["学海路", 30.8, 62.0 * 0.75, -90],
    ["博学路", 30.8, 74.0 * 0.75, -90],
    ["厚德路", 68.8, 25.0 * 0.75, -90],
    ["弘德路", 78.8, 25.0 * 0.75, -90]
  ];

  var TREES = [];

  function categoryGroup(category) {
    return CATEGORY_GROUPS[category] || "life";
  }

  function poiIcon(poi) {
    if (poi.id === "P04") { return "lake"; }
    if (poi.id === "P47") { return "hospital"; }
    if (poi.id === "P27" || poi.id === "P44") { return "track"; }
    if (poi.id === "P30" || poi.id === "P37") { return "food"; }
    if (poi.id === "P01" || poi.id === "P19") { return "gate"; }
    var map = {
      "教学": "teach",
      "图书馆": "book",
      "广场景观": "tree",
      "体育": "ball",
      "生活": "food",
      "宿舍": "house",
      "入口": "gate",
      "停车": "parking"
    };
    return map[poi.category] || "pin";
  }

  function clamp(value, min, max) {
    return Math.max(min, Math.min(max, value));
  }

  function seededRandom(seed) {
    var value = seed;
    return function () {
      value = (value * 1664525 + 1013904223) % 4294967296;
      return value / 4294967296;
    };
  }

  function catmullRom(pts, closed, samples) {
    var result = [];
    var n = pts.length;
    if (n < 2) { return pts.slice(); }
    var count = closed ? n : n - 1;
    for (var i = 0; i < count; i++) {
      var p0 = closed ? pts[(i - 1 + n) % n] : pts[Math.max(i - 1, 0)];
      var p1 = closed ? pts[i % n] : pts[i];
      var p2 = closed ? pts[(i + 1) % n] : pts[i + 1];
      var p3 = closed ? pts[(i + 2) % n] : pts[Math.min(i + 2, n - 1)];
      for (var j = 0; j < samples; j++) {
        var t = j / samples;
        var t2 = t * t;
        var t3 = t2 * t;
        result.push([
          0.5 * ((2 * p1[0]) + (-p0[0] + p2[0]) * t + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2 + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3),
          0.5 * ((2 * p1[1]) + (-p0[1] + p2[1]) * t + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2 + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3)
        ]);
      }
    }
    if (!closed) { result.push(pts[n - 1]); }
    return result;
  }

  function tracePolyline(ctx, pts) {
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    for (var i = 1; i < pts.length; i++) { ctx.lineTo(pts[i][0], pts[i][1]); }
  }

  function pointInPolygon(px, py, poly) {
    var inside = false;
    for (var i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      var xi = poly[i][0], yi = poly[i][1];
      var xj = poly[j][0], yj = poly[j][1];
      if (((yi > py) !== (yj > py)) && (px < (xj - xi) * (py - yi) / (yj - yi) + xi)) {
        inside = !inside;
      }
    }
    return inside;
  }

  var CAMPUS_SMOOTH = catmullRom(CAMPUS_OUTLINE, true, 6);

  function wobbleBlob(cx, cy, rx, ry, seed, count, wobble) {
    var pts = [];
    var rand = seededRandom(seed);
    for (var i = 0; i < count; i++) {
      var angle = (i / count) * Math.PI * 2;
      var k = 1 + (rand() - 0.5) * wobble;
      pts.push([cx + Math.cos(angle) * rx * k, cy + Math.sin(angle) * ry * k]);
    }
    return catmullRom(pts, true, 5);
  }

  function roundRectPath(ctx, x, y, w, h, r) {
    var radius = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.lineTo(x + w - radius, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + radius);
    ctx.lineTo(x + w, y + h - radius);
    ctx.quadraticCurveTo(x + w, y + h, x + w - radius, y + h);
    ctx.lineTo(x + radius, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - radius);
    ctx.lineTo(x, y + radius);
    ctx.quadraticCurveTo(x, y, x + radius, y);
    ctx.closePath();
  }

  function distToSegment(px, py, ax, ay, bx, by) {
    var dx = bx - ax, dy = by - ay;
    var len = dx * dx + dy * dy;
    var t = len ? clamp(((px - ax) * dx + (py - ay) * dy) / len, 0, 1) : 0;
    var cx = ax + t * dx, cy = ay + t * dy;
    return Math.sqrt((px - cx) * (px - cx) + (py - cy) * (py - cy));
  }

  (function buildTrees() {
    var rand = seededRandom(20261216);
    var attempts = 0;
    while (TREES.length < 46 && attempts < 1800) {
      attempts++;
      var x = 5 + rand() * 86;
      var y = 8.5 + rand() * 65;
      if (!pointInPolygon(x, y, CAMPUS_OUTLINE)) { continue; }
      // 离轮廓边缘留一点距离
      var tooClose = false;
      for (var e = 0; e < CAMPUS_OUTLINE.length && !tooClose; e++) {
        var a = CAMPUS_OUTLINE[e];
        var c = CAMPUS_OUTLINE[(e + 1) % CAMPUS_OUTLINE.length];
        if (distToSegment(x, y, a[0], a[1], c[0], c[1]) < 1.5) { tooClose = true; }
      }
      if (tooClose) { continue; }
      var ex = (x - 43.4) / 3.6;
      var ey = (y - 21.4) / 4.4;
      if (ex * ex + ey * ey < 1) { continue; }
      var blocked = false;
      for (var i = 0; i < BUILDINGS.length; i++) {
        var b = BUILDINGS[i];
        if (Math.abs(x - b.x) < b.w / 2 + 1.1 && Math.abs(y - b.y) < b.h / 2 + 1.0) {
          blocked = true;
          break;
        }
      }
      for (var r = 0; r < ROADS.length && !blocked; r++) {
        var road = ROADS[r];
        for (var p = 1; p < road.length; p++) {
          if (distToSegment(x, y, road[p - 1][0], road[p - 1][1], road[p][0], road[p][1]) < 2.2) {
            blocked = true;
            break;
          }
        }
      }
      for (var t = 0; t < TREES.length && !blocked; t++) {
        var tx = x - TREES[t].x, ty = y - TREES[t].y;
        if (tx * tx + ty * ty < 4.0) { blocked = true; }
      }
      if (blocked) { continue; }
      TREES.push({ x: x, y: y, size: 0.85 + rand() * 0.45 });
    }
  })();

  // ---- 相机与坐标换算 ----

  function filterInset() {
    var el = $("map-filter");
    if (el && el.offsetHeight) { return el.offsetHeight + 16; }
    return 46;
  }

  function computeView(rect) {
    var width = rect.width;
    var height = rect.height;
    var side = 12;
    var top = filterInset();
    var bottom = 10;
    var availW = Math.max(80, width - side * 2);
    var availH = Math.max(120, height - top - bottom);
    var base = Math.min(availW / WORLD_W, availH / WORLD_H);
    return {
      width: width,
      height: height,
      base: base,
      centerX: width / 2,
      centerY: top + availH / 2,
      topSafe: top
    };
  }

  function currentView() {
    var canvas = $("map");
    if (!canvas) { return null; }
    var rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) { return null; }
    return computeView(rect);
  }

  function worldScale(v) {
    return v.base * state.cam.zoom;
  }

  function toScreen(v, wx, wy) {
    var s = worldScale(v);
    return [
      v.centerX + (wx - state.cam.cx) * s,
      v.centerY + (wy - state.cam.cy) * s
    ];
  }

  // 部分已有 CSV 点位与参考示意图存在偏差，地图展示时按参考图百分比位置微调（不改动 CSV 与后端数据）
  var POI_DISPLAY_OVERRIDES = {
    P01: [36.8, 12.2],
    P04: [43.4, 28.3],
    P12: [27.0, 53.2],
    P13: [36.6, 43.8],
    P16: [8.2, 23.8],
    P17: [8.3, 19.5],
    P19: [6.0, 56.9],
    P25: [59.0, 23.0],
    P29: [80.0, 17.4],
    P31: [56.2, 30.9],
    P32: [54.0, 32.9],
    P33: [46.5, 48.4],
    P34: [55.6, 50.3],
    P35: [49.5, 59.8],
    P36: [48.3, 61.8],
    P37: [18.9, 61.5],
    P38: [34.3, 63.8],
    P39: [24.7, 76.8],
    P40: [34.5, 82.8],
    P44: [40.3, 92.2],
    P45: [8.6, 55.4],
    P46: [11.3, 60.8],
    P47: [54.0, 56.5]
  };

  function preparePoiOffsets() {
    state.poiDisplayOffsets = {};
  }

  function poiWorld(poi) {
    var override = POI_DISPLAY_OVERRIDES[poi.id];
    if (override) { return pctToWorld(override[0], override[1]); }
    return pctToWorld(poi.x, poi.y);
  }

  function clampCamera() {
    var v = currentView();
    if (!v) { return; }
    var s = worldScale(v);
    var halfW = (v.width / 2) / s;
    if (halfW * 2 >= WORLD_W) {
      state.cam.cx = WORLD_W / 2;
    } else {
      state.cam.cx = clamp(state.cam.cx, halfW, WORLD_W - halfW);
    }
    var topSpan = v.centerY / s;
    var bottomSpan = (v.height - v.centerY) / s;
    if (topSpan + bottomSpan >= WORLD_H) {
      state.cam.cy = WORLD_H / 2;
    } else {
      state.cam.cy = clamp(state.cam.cy, topSpan, WORLD_H - bottomSpan);
    }
  }

  function setZoom(nextZoom, screenX, screenY) {
    var v = currentView();
    if (!v) { return; }
    if (screenX == null) { screenX = v.width / 2; }
    if (screenY == null) { screenY = v.height / 2; }
    var z = clamp(nextZoom, 1, 3.4);
    var s = worldScale(v);
    var wx = state.cam.cx + (screenX - v.centerX) / s;
    var wy = state.cam.cy + (screenY - v.centerY) / s;
    state.cam.zoom = z;
    var s2 = worldScale(v);
    state.cam.cx = wx - (screenX - v.centerX) / s2;
    state.cam.cy = wy - (screenY - v.centerY) / s2;
    clampCamera();
    drawMap();
  }

  function setMapFilter(filter) {
    state.mapFilter = filter;
    document.querySelectorAll("#map-filter button").forEach(function (item) {
      item.classList.toggle("active", item.dataset.filter === filter);
    });
  }

  function resetMapView() {
    state.cam.zoom = 1;
    state.cam.cx = 50;
    state.cam.cy = WORLD_H / 2;
    setMapFilter("route");
    closeSheet();
    clampCamera();
  }

  function centerOnPoi(poi, zoomTo) {
    if (!poi) { return; }
    var pos = poiWorld(poi);
    state.cam.cx = pos[0];
    state.cam.cy = pos[1];
    if (zoomTo && state.cam.zoom < zoomTo) { state.cam.zoom = zoomTo; }
    clampCamera();
  }

  // ---- 指针交互：拖动平移、双指/滚轮缩放、点击图钉 ----

  var activePointers = {};
  var gesture = null;

  function pointerList() {
    return Object.keys(activePointers).map(function (id) { return activePointers[id]; });
  }

  function pointerDistance(a, b) {
    var dx = a.x - b.x;
    var dy = a.y - b.y;
    return Math.sqrt(dx * dx + dy * dy);
  }

  function onPointerDown(event) {
    if (event.pointerType === "mouse" && event.button !== 0) { return; }
    var canvas = event.currentTarget;
    try { canvas.setPointerCapture(event.pointerId); } catch (error) {}
    activePointers[event.pointerId] = { id: event.pointerId, x: event.clientX, y: event.clientY };
    var list = pointerList();
    if (list.length === 1) {
      gesture = {
        mode: "pan",
        pointerId: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        lastX: event.clientX,
        lastY: event.clientY,
        moved: false
      };
    } else if (list.length === 2) {
      gesture = {
        mode: "pinch",
        startDist: pointerDistance(list[0], list[1]) || 1,
        startZoom: state.cam.zoom
      };
    }
  }

  function onPointerMove(event) {
    var canvas = event.currentTarget;
    if (activePointers[event.pointerId]) {
      activePointers[event.pointerId].x = event.clientX;
      activePointers[event.pointerId].y = event.clientY;
    }
    if (gesture && gesture.mode === "pan" && gesture.pointerId === event.pointerId) {
      var dx = event.clientX - gesture.lastX;
      var dy = event.clientY - gesture.lastY;
      gesture.lastX = event.clientX;
      gesture.lastY = event.clientY;
      if (!gesture.moved && Math.abs(event.clientX - gesture.startX) + Math.abs(event.clientY - gesture.startY) > 5) {
        gesture.moved = true;
        canvas.classList.add("dragging");
      }
      if (gesture.moved) {
        var v = state.mapView || currentView();
        if (!v) { return; }
        var s = worldScale(v);
        state.cam.cx -= dx / s;
        state.cam.cy -= dy / s;
        clampCamera();
        drawMap();
      }
      return;
    }
    if (gesture && gesture.mode === "pinch") {
      var list = pointerList();
      if (list.length >= 2) {
        var dist = pointerDistance(list[0], list[1]) || 1;
        var rect = canvas.getBoundingClientRect();
        var midX = (list[0].x + list[1].x) / 2 - rect.left;
        var midY = (list[0].y + list[1].y) / 2 - rect.top;
        setZoom(gesture.startZoom * dist / gesture.startDist, midX, midY);
      }
      return;
    }
    if (!gesture) {
      canvas.style.cursor = markerAtClient(event.clientX, event.clientY) ? "pointer" : "grab";
    }
  }

  function onPointerUp(event) {
    var canvas = event.currentTarget;
    var wasTap = gesture && gesture.mode === "pan" && !gesture.moved && gesture.pointerId === event.pointerId;
    delete activePointers[event.pointerId];
    try { canvas.releasePointerCapture(event.pointerId); } catch (error) {}
    var remaining = pointerList();
    if (remaining.length === 0) {
      gesture = null;
      canvas.classList.remove("dragging");
      canvas.style.cursor = "grab";
      if (wasTap) { handleMapTap(event.clientX, event.clientY); }
    } else if (remaining.length === 1) {
      gesture = {
        mode: "pan",
        pointerId: remaining[0].id,
        startX: remaining[0].x,
        startY: remaining[0].y,
        lastX: remaining[0].x,
        lastY: remaining[0].y,
        moved: true
      };
    }
  }

  function onPointerCancel(event) {
    delete activePointers[event.pointerId];
    var canvas = event.currentTarget;
    var remaining = pointerList();
    if (remaining.length === 0) {
      gesture = null;
      canvas.classList.remove("dragging");
      canvas.style.cursor = "grab";
    }
  }

  function onMapWheel(event) {
    event.preventDefault();
    var canvas = event.currentTarget;
    var rect = canvas.getBoundingClientRect();
    var factor = Math.exp(-event.deltaY * 0.0014);
    setZoom(state.cam.zoom * factor, event.clientX - rect.left, event.clientY - rect.top);
  }

  function onMapDoubleClick(event) {
    var canvas = event.currentTarget;
    var rect = canvas.getBoundingClientRect();
    setZoom(state.cam.zoom * 1.4, event.clientX - rect.left, event.clientY - rect.top);
  }

  function markerAtClient(clientX, clientY) {
    var canvas = $("map");
    if (!canvas) { return null; }
    var rect = canvas.getBoundingClientRect();
    var x = clientX - rect.left;
    var y = clientY - rect.top;
    for (var i = state.mapMarkers.length - 1; i >= 0; i--) {
      var marker = state.mapMarkers[i];
      var cx = marker.x;
      var cy = marker.y - marker.r * 1.35 - 2;
      var dx1 = x - cx, dy1 = y - cy;
      var dx2 = x - marker.x, dy2 = y - marker.y;
      if (dx1 * dx1 + dy1 * dy1 <= (marker.r + 7) * (marker.r + 7) || dx2 * dx2 + dy2 * dy2 <= 100) {
        return marker;
      }
    }
    return null;
  }

  function handleMapTap(clientX, clientY) {
    var found = markerAtClient(clientX, clientY);
    if (found) {
      state.selectedPoi = found.poi.id;
      drawMap();
      openStopSheet(found.poi, found.stop || null);
      return;
    }
    closeSheet();
    if (state.selectedPoi) {
      state.selectedPoi = null;
      drawMap();
    }
  }

  // ---- 底部滑出卡片 ----

  var sheetTimer = null;

  function findStopForPoi(poiId) {
    if (!state.itinerary) { return null; }
    var found = null;
    state.itinerary.stops.forEach(function (stop, index) {
      if (stop.poi_id === poiId) { found = { stop: stop, index: index }; }
    });
    return found;
  }

  function openStopSheet(poi, stop) {
    if (!poi) { return; }
    var sheet = $("map-sheet");
    var body = $("sheet-body");
    if (!sheet || !body) { return; }
    var match = findStopForPoi(poi.id);
    if (!stop && match) { stop = match.stop; }
    var index = match ? match.index : -1;
    var meta = CATEGORY_META[categoryGroup(poi.category)];
    var tags = (poi.tags || []).map(function (tag) {
      return "<span>" + escapeHtml(tag) + "</span>";
    }).join("");
    var metaParts = [poi.district, poi.open_time ? "开放 " + poi.open_time : "", poi.visit_minutes ? "建议停留 " + poi.visit_minutes + " 分钟" : ""];
    var timeText = "";
    if (stop) {
      timeText = stop.arrive + " — " + stop.end;
      if (index > 0 && stop.travel_minutes_from_prev) {
        timeText += " · 步行 " + Math.round(stop.travel_minutes_from_prev) + " 分钟";
      }
    }
    var explanation = (stop && stop.explanation) ? stop.explanation : (poi.description || "");
    body.innerHTML = '<div class="sheet-head">' +
        '<span class="sheet-cat" style="background:' + meta.soft + ";color:" + meta.dark + '"><i style="background:' + meta.color + '"></i>' + escapeHtml(poi.category) + "</span>" +
        (index >= 0 ? '<span class="sheet-stop">第 ' + (index + 1) + " 站" + (index === 0 ? " · 起点" : "") + "</span>" : "") +
      "</div>" +
      "<h4>" + escapeHtml(poi.name) + "</h4>" +
      '<p class="sheet-meta">' + escapeHtml(metaParts.filter(Boolean).join(" · ")) + "</p>" +
      (timeText ? '<p class="sheet-time">' + escapeHtml(timeText) + "</p>" : "") +
      '<p class="sheet-desc">' + escapeHtml(explanation) + "</p>" +
      (stop && stop.research_task ? '<div class="tl-tip">研学任务：' + escapeHtml(stop.research_task) + "</div>" : "") +
      (stop && stop.safety_tip ? '<div class="tl-tip">安全提示：' + escapeHtml(stop.safety_tip) + "</div>" : "") +
      (tags ? '<div class="sheet-tags">' + tags + "</div>" : "") +
      '<div class="sheet-actions">' +
        '<button class="ghost" type="button" data-sheet-action="speak">▶ 朗读讲解</button>' +
        '<button class="ghost" type="button" data-sheet-action="current">设为问路起点</button>' +
        '<button class="ghost" type="button" data-sheet-action="locate">⌖ 居中查看</button>' +
      "</div>";
    body.dataset.poi = poi.id;
    body.dataset.explanation = explanation;
    sheet.classList.remove("hidden");
    clearTimeout(sheetTimer);
    window.requestAnimationFrame(function () { sheet.classList.add("open"); });
  }

  function closeSheet() {
    var sheet = $("map-sheet");
    if (!sheet || sheet.classList.contains("hidden")) { return; }
    sheet.classList.remove("open");
    clearTimeout(sheetTimer);
    sheetTimer = setTimeout(function () { sheet.classList.add("hidden"); }, 300);
  }

  function onSheetClick(event) {
    var action = event.target.closest("[data-sheet-action]");
    if (!action) { return; }
    var body = $("sheet-body");
    var poi = state.poiMap[body.dataset.poi];
    if (!poi) { return; }
    var name = action.dataset.sheetAction;
    if (name === "speak") {
      speak(body.dataset.explanation || poi.description || "");
    } else if (name === "current") {
      state.currentPoi = poi.id;
      state.selectedPoi = poi.id;
      state.originSource = "manual";
      state.geoInfo = null;
      state.geoError = "";
      updateAskOrigin();
      toast("已把 " + poi.name + " 设为问路起点");
      closeSheet();
      drawMap();
    } else if (name === "locate") {
      centerOnPoi(poi, 1.6);
      drawMap();
    }
  }

  // ---- 路线流动动画循环 ----

  var mapLoopStarted = false;
  var mapLastFrame = 0;

  function startMapLoop() {
    if (mapLoopStarted) { return; }
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) { return; }
    mapLoopStarted = true;
    function frame(ts) {
      window.requestAnimationFrame(frame);
      if (document.hidden) { return; }
      if (!state.itinerary || !state.itinerary.stops.length) { return; }
      if (ts - mapLastFrame < 33) { return; }
      mapLastFrame = ts;
      drawMap(ts);
    }
    window.requestAnimationFrame(frame);
  }

  function drawMap(ts) {
    ts = ts == null ? ((window.performance && performance.now) ? performance.now() : Date.now()) : ts;
    var canvas = $("map");
    if (!canvas) { return; }
    var rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) { return; }
    var dpr = window.devicePixelRatio || 1;
    var pixelW = Math.round(rect.width * dpr);
    var pixelH = Math.round(rect.height * dpr);
    if (canvas.width !== pixelW || canvas.height !== pixelH) {
      canvas.width = pixelW;
      canvas.height = pixelH;
    }
    var ctx = canvas.getContext("2d");
    var v = computeView(rect);
    state.mapView = v;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, v.width, v.height);
    drawPaperBackground(ctx, v.width, v.height);

    var s = worldScale(v);
    ctx.setTransform(dpr * s, 0, 0, dpr * s, dpr * (v.centerX - state.cam.cx * s), dpr * (v.centerY - state.cam.cy * s));
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    drawMapImage(ctx);
    drawRouteLayer(ctx, ts);

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    drawPins(ctx, v, ts);

    var itinerary = state.itinerary;
    if ((!itinerary || !itinerary.stops.length) && state.mapFilter === "route" &&
        !state.askRoute && !(state.askRoutes && state.askRoutes.length)) {
      drawMapHint(ctx, v);
    }

    var tip = $("map-tip");
    if (tip) {
      if (state.selectedPoi && state.poiMap[state.selectedPoi]) {
        tip.textContent = "已选：" + state.poiMap[state.selectedPoi].name;
      } else if (state.status && state.status.amap && state.status.amap.enabled) {
        tip.textContent = "步行优先使用高德，未匹配点位按示意图估算";
      } else {
        tip.textContent = "步行时间按示意图距离估算";
      }
    }
  }

  function drawMapImage(ctx) {
    if (mapImageReady) {
      ctx.imageSmoothingEnabled = true;
      if ("imageSmoothingQuality" in ctx) { ctx.imageSmoothingQuality = "high"; }
      ctx.drawImage(mapImage, 0, 0, WORLD_W, WORLD_H);
    } else {
      ctx.fillStyle = "#e9f4d6";
      ctx.fillRect(0, 0, WORLD_W, WORLD_H);
    }
  }

  function drawPaperBackground(ctx, width, height) {
    var bg = ctx.createLinearGradient(0, 0, width, height);
    bg.addColorStop(0, "#fbf6e6");
    bg.addColorStop(1, "#f4eedb");
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, width, height);
    ctx.save();
    ctx.globalAlpha = 0.05;
    ctx.fillStyle = "#7a6a4a";
    for (var i = 0; i < 70; i++) {
      var x = (i * 97.3) % width;
      var y = (i * 57.1 + (i % 5) * 13) % height;
      ctx.fillRect(x, y, 1.2, 1.2);
    }
    ctx.restore();
  }

  function drawCartoonBase(ctx) {
    // 校园地面：按实图轮廓绘制
    tracePolyline(ctx, CAMPUS_SMOOTH);
    ctx.closePath();
    ctx.fillStyle = "#d9edb9";
    ctx.fill();
    ctx.strokeStyle = "#7fa167";
    ctx.lineWidth = 0.38;
    ctx.stroke();
    ctx.save();
    ctx.strokeStyle = "rgba(127, 161, 103, .4)";
    ctx.lineWidth = 0.12;
    ctx.setLineDash([0.9, 0.7]);
    ctx.stroke();
    ctx.restore();

    // 草坪色块
    var lawns = [
      [18, 20, 11, 10.5, 11, "rgba(166, 214, 116, .55)"],
      [42, 17, 10, 7.5, 23, "rgba(174, 219, 124, .5)"],
      [72, 17, 15, 6.5, 31, "rgba(166, 214, 116, .55)"],
      [22, 50, 10, 7, 47, "rgba(170, 217, 120, .5)"],
      [34, 64, 10, 6, 53, "rgba(166, 214, 116, .52)"],
      [50, 52, 5, 6, 61, "rgba(170, 217, 120, .45)"],
      [72, 70, 10, 3.5, 67, "rgba(166, 214, 116, .55)"],
      [55, 33, 6, 4.5, 71, "rgba(178, 222, 130, .4)"]
    ];
    lawns.forEach(function (item) {
      var blob = wobbleBlob(item[0], item[1], item[2], item[3], item[4], 14, 0.18);
      tracePolyline(ctx, blob);
      ctx.closePath();
      ctx.fillStyle = item[5];
      ctx.fill();
    });

    // 天颐广场（参考图为橙色边框方形广场 + 红星集合点）
    ctx.save();
    roundRectPath(ctx, 35.2, 14.1, 7.6, 5.2, 0.5);
    ctx.fillStyle = "#fbe8c2";
    ctx.fill();
    ctx.strokeStyle = "#e39a3a";
    ctx.lineWidth = 0.42;
    ctx.stroke();
    ctx.setLineDash([0.5, 0.35]);
    roundRectPath(ctx, 35.9, 14.8, 6.2, 3.8, 0.35);
    ctx.lineWidth = 0.16;
    ctx.stroke();
    ctx.setLineDash([]);
    drawStar(ctx, 39.0, 16.7, 0.62, 0.27, "#d9534f");
    ctx.restore();

    // 明心湖（参考图中位于天颐广场下方，纵向水面）
    var sand = wobbleBlob(43.4, 21.4, 2.85, 3.7, 88, 12, 0.06);
    tracePolyline(ctx, sand);
    ctx.closePath();
    ctx.fillStyle = "#f1e5c4";
    ctx.fill();
    var water = wobbleBlob(43.4, 21.4, 2.35, 3.2, 89, 12, 0.08);
    var lakeGrad = ctx.createLinearGradient(41, 18, 46, 25);
    lakeGrad.addColorStop(0, "#c9eef9");
    lakeGrad.addColorStop(1, "#8fd3ec");
    tracePolyline(ctx, water);
    ctx.closePath();
    ctx.fillStyle = lakeGrad;
    ctx.fill();
    ctx.strokeStyle = "#5fb0d4";
    ctx.lineWidth = 0.18;
    ctx.stroke();
    ctx.save();
    ctx.strokeStyle = "rgba(255, 255, 255, .85)";
    ctx.lineWidth = 0.15;
    ctx.lineCap = "round";
    var waves = [[42.4, 20.2, 0.85], [44.2, 21.6, 0.85], [42.7, 23.1, 0.75]];
    waves.forEach(function (w) {
      ctx.beginPath();
      ctx.moveTo(w[0] - w[2], w[1]);
      ctx.quadraticCurveTo(w[0] - w[2] / 2, w[1] - 0.35, w[0], w[1]);
      ctx.quadraticCurveTo(w[0] + w[2] / 2, w[1] + 0.35, w[0] + w[2], w[1]);
      ctx.stroke();
    });
    ctx.restore();

    // 林荫小路（虚线）
    ctx.save();
    ctx.strokeStyle = "rgba(206, 192, 158, .9)";
    ctx.lineWidth = 0.2;
    ctx.setLineDash([0.32, 0.34]);
    PATHS.forEach(function (path) {
      tracePolyline(ctx, catmullRom(path, false, 6));
      ctx.stroke();
    });
    ctx.restore();

    // 白色道路网
    ctx.save();
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ROADS.forEach(function (path) {
      var curve = catmullRom(path, false, 6);
      tracePolyline(ctx, curve);
      ctx.strokeStyle = "#c8b998";
      ctx.lineWidth = 1.55;
      ctx.stroke();
      ctx.strokeStyle = "#fffdf5";
      ctx.lineWidth = 1.1;
      ctx.stroke();
    });
    ctx.restore();

    // 树木
    TREES.forEach(function (tree) {
      var r = tree.size;
      ctx.beginPath();
      ctx.ellipse(tree.x + 0.25, tree.y + 0.4, r * 0.85, r * 0.45, 0, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(70, 110, 60, .16)";
      ctx.fill();
      ctx.fillStyle = "#a87c55";
      ctx.fillRect(tree.x - 0.16, tree.y + 0.05, 0.32, 0.55);
      var crown = [[0, -0.15, 0.7], [-0.48, 0.05, 0.48], [0.48, 0.05, 0.48]];
      crown.forEach(function (part, index) {
        ctx.beginPath();
        ctx.arc(tree.x + part[0] * r, tree.y + part[1] * r, part[2] * r, 0, Math.PI * 2);
        ctx.fillStyle = index === 0 ? "#84c468" : "#6fb258";
        ctx.fill();
        ctx.strokeStyle = "rgba(62, 112, 56, .55)";
        ctx.lineWidth = 0.1;
        ctx.stroke();
      });
    });

    // 建筑
    BUILDINGS.forEach(function (building) { drawBuilding(ctx, building); });

    // 校门
    drawGate(ctx, 36.8, 8.1, 3.6, 1.5);
    drawGate(ctx, 5.6, 42.7, 2.0, 1.1);
  }

  function drawStar(ctx, cx, cy, outer, inner, color) {
    ctx.beginPath();
    for (var i = 0; i < 10; i++) {
      var r = i % 2 === 0 ? outer : inner;
      var angle = -Math.PI / 2 + i * Math.PI / 5;
      var x = cx + Math.cos(angle) * r;
      var y = cy + Math.sin(angle) * r;
      if (i === 0) { ctx.moveTo(x, y); } else { ctx.lineTo(x, y); }
    }
    ctx.closePath();
    ctx.fillStyle = color;
    ctx.fill();
  }

  function drawGate(ctx, x, y, w, h) {
    ctx.save();
    ctx.translate(x, y);
    ctx.beginPath();
    ctx.ellipse(0.2, h / 2, w / 2, 0.35, 0, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(90, 120, 70, .14)";
    ctx.fill();
    ctx.strokeStyle = "#7a6a52";
    ctx.lineWidth = 0.18;
    ctx.fillStyle = "#f4e7cf";
    roundRectPath(ctx, -w / 2, -h / 2, w * 0.22, h, 0.22);
    ctx.fill();
    ctx.stroke();
    roundRectPath(ctx, w / 2 - w * 0.22, -h / 2, w * 0.22, h, 0.22);
    ctx.fill();
    ctx.stroke();
    roundRectPath(ctx, -w / 2 - 0.25, -h / 2 - 0.35, w + 0.5, h * 0.34, 0.25);
    ctx.fillStyle = "#e39a3a";
    ctx.fill();
    ctx.stroke();
    ctx.restore();
  }

  function drawBuilding(ctx, b) {
    ctx.save();
    ctx.translate(b.x, b.y);
    if (b.rot) { ctx.rotate(b.rot); }
    var w = b.w;
    var h = b.h;
    var outline = "#7a6a52";

    if (b.type === "track") {
      ctx.beginPath();
      ctx.ellipse(0.28, 0.36, w / 2, h / 2, 0, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(70, 110, 60, .14)";
      ctx.fill();
      ctx.beginPath();
      ctx.ellipse(0, 0, w / 2, h / 2, 0, 0, Math.PI * 2);
      ctx.fillStyle = "#aad98c";
      ctx.fill();
      ctx.strokeStyle = outline;
      ctx.lineWidth = 0.24;
      ctx.stroke();
      ctx.beginPath();
      ctx.ellipse(0, 0, w / 2 - 0.42, h / 2 - 0.42, 0, 0, Math.PI * 2);
      ctx.fillStyle = "#7fc46b";
      ctx.fill();
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 0.12;
      ctx.setLineDash([0.35, 0.3]);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.beginPath();
      ctx.moveTo(0, -h / 2 + 0.5);
      ctx.lineTo(0, h / 2 - 0.5);
      ctx.strokeStyle = "rgba(255, 255, 255, .8)";
      ctx.lineWidth = 0.12;
      ctx.stroke();
      ctx.restore();
      return;
    }

    if (b.type === "dome") {
      ctx.beginPath();
      ctx.ellipse(0.3, 0.45, w / 2, h / 2.4, 0, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(70, 110, 60, .14)";
      ctx.fill();
      roundRectPath(ctx, -w / 2, -h / 2 + 0.55, w, h - 0.55, 0.6);
      ctx.fillStyle = "#fde2a0";
      ctx.fill();
      ctx.strokeStyle = outline;
      ctx.lineWidth = 0.2;
      ctx.stroke();
      ctx.beginPath();
      ctx.ellipse(0, -h / 2 + 0.8, w / 2 - 0.2, 1.1, 0, Math.PI, 0);
      ctx.fillStyle = "#f2b344";
      ctx.fill();
      ctx.strokeStyle = outline;
      ctx.lineWidth = 0.2;
      ctx.stroke();
      ctx.beginPath();
      ctx.ellipse(0, -h / 2 + 0.8, w / 2 - 1.1, 0.6, 0, Math.PI * 1.1, Math.PI * 1.9);
      ctx.strokeStyle = "rgba(255, 255, 255, .7)";
      ctx.lineWidth = 0.14;
      ctx.stroke();
      ctx.restore();
      return;
    }

    var palette = {
      teach: ["#d6ecfb", "#8ec5ea"],
      library: ["#fde3a8", "#e9a63a"],
      culture: ["#e9f5cf", "#a6d36e"],
      dining: ["#fde2a0", "#f0ad38"],
      dorm: ["#fbe0e4", "#eaa0aa"],
      hospital: ["#fffdf7", "#e28b82"],
      stadium: ["#eef4c9", "#b9d97c"]
    }[b.type] || ["#d6ecfb", "#8ec5ea"];

    ctx.beginPath();
    ctx.ellipse(0.32, h / 2 + 0.28, w / 2, 0.42, 0, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(90, 120, 70, .15)";
    ctx.fill();

    var radius = Math.min(0.55, h * 0.3);
    roundRectPath(ctx, -w / 2, -h / 2, w, h, radius);
    ctx.fillStyle = palette[0];
    ctx.fill();
    ctx.strokeStyle = outline;
    ctx.lineWidth = 0.2;
    ctx.stroke();

    ctx.save();
    roundRectPath(ctx, -w / 2, -h / 2, w, h, radius);
    ctx.clip();
    ctx.fillStyle = palette[1];
    ctx.fillRect(-w / 2, -h / 2, w, h * 0.42);
    ctx.fillStyle = "rgba(255, 255, 255, .35)";
    ctx.fillRect(-w / 2, -h / 2 + h * 0.34, w, 0.16);
    var cols = Math.max(2, Math.round(w / 1.1));
    var winW = w / (cols * 2 + 0.6);
    ctx.fillStyle = "rgba(255, 255, 255, .78)";
    for (var c = 0; c < cols; c++) {
      var wx = -w / 2 + (c + 0.65) * (w / cols);
      ctx.fillRect(wx, -h / 2 + h * 0.55, winW, h * 0.24);
    }
    ctx.restore();

    roundRectPath(ctx, -w / 2, -h / 2, w, h, radius);
    ctx.strokeStyle = outline;
    ctx.lineWidth = 0.2;
    ctx.stroke();

    if (b.type === "library") {
      ctx.fillStyle = "#fffaf0";
      ctx.fillRect(-w / 2 + 0.5, 0.05, w - 1.0, h * 0.34);
      ctx.strokeStyle = outline;
      ctx.lineWidth = 0.12;
      ctx.strokeRect(-w / 2 + 0.5, 0.05, w - 1.0, h * 0.34);
      for (var i = 0; i < 5; i++) {
        var px = -w / 2 + 0.95 + i * ((w - 1.9) / 4);
        ctx.beginPath();
        ctx.moveTo(px, 0.1);
        ctx.lineTo(px, h * 0.34);
        ctx.stroke();
      }
      ctx.fillStyle = "#e8dcc2";
      ctx.fillRect(-w / 2 - 0.3, h / 2 - 0.28, w + 0.6, 0.3);
    }

    if (b.type === "hospital") {
      ctx.fillStyle = "#d9534f";
      ctx.fillRect(-0.55, -h / 2 + 0.25, 1.1, 0.34);
      ctx.fillRect(-0.17, -h / 2 - 0.16, 0.34, 1.16);
    }
    ctx.restore();
  }

  function drawZoneLabels(ctx, v) {
    ctx.save();
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.font = '600 11px "PingFang SC", "Microsoft YaHei", sans-serif';
    EXTERNAL_LABELS.forEach(function (item) {
      var sp = toScreen(v, item[1], item[2]);
      ctx.fillStyle = "rgba(150, 138, 110, .62)";
      ctx.fillText(item[0], sp[0], sp[1]);
    });
    ROAD_LABELS.forEach(function (item) {
      var sp = toScreen(v, item[1], item[2]);
      ctx.save();
      ctx.translate(sp[0], sp[1]);
      if (item[3]) { ctx.rotate(item[3] * Math.PI / 180); }
      ctx.font = '600 10px "PingFang SC", "Microsoft YaHei", sans-serif';
      ctx.fillStyle = "rgba(122, 104, 74, .66)";
      ctx.fillText(item[0], 0, 0);
      ctx.restore();
    });
    ctx.font = 'italic 700 12.5px "KaiTi", "STKaiti", "Microsoft YaHei", serif';
    ZONE_LABELS.forEach(function (item) {
      var sp = toScreen(v, item[1], item[2]);
      ctx.fillStyle = item[0] === "明心湖" ? "rgba(72, 140, 170, .66)" : "rgba(80, 116, 68, .55)";
      ctx.fillText(item[0], sp[0], sp[1]);
    });
    ctx.restore();
  }

  function pctPathToWorld(list) {
    return list.map(function (item) { return pctToWorld(item[0], item[1]); });
  }

  function drawRouteLayer(ctx, ts) {
    if (state.askRoutes && state.askRoutes.length) {
      var orderedRoutes = state.askRoutes.map(function (item, idx) {
        return { item: item, idx: idx };
      }).sort(function (a, b) {
        return (a.idx === state.askSelected ? 1 : 0) - (b.idx === state.askSelected ? 1 : 0);
      });
      orderedRoutes.forEach(function (entry) {
        var item = entry.item;
        var idx = entry.idx;
        if (!item.route || item.route.length < 2) { return; }
        var pts = pctPathToWorld(item.route);
        var active = idx === state.askSelected;
        ctx.save();
        ctx.strokeStyle = "rgba(255, 255, 255, .94)";
        ctx.lineWidth = active ? 1.25 : 0.95;
        ctx.lineJoin = "round";
        ctx.lineCap = "round";
        tracePolyline(ctx, pts);
        ctx.stroke();
        ctx.restore();
        ctx.save();
        ctx.setLineDash(active ? [0.95, 0.45] : [0.55, 0.5]);
        ctx.strokeStyle = item.color;
        ctx.globalAlpha = active ? 1 : 0.92;
        ctx.lineWidth = active ? 0.7 : 0.48;
        ctx.lineJoin = "round";
        ctx.lineCap = "round";
        tracePolyline(ctx, pts);
        ctx.stroke();
        ctx.restore();
        var mark = pointAlongPolyline(pts, 0.55);
        if (mark) {
          ctx.save();
          ctx.globalAlpha = active ? 1 : 0.88;
          drawArrowHead(ctx, mark[0], mark[1], mark[2], active ? 1.1 : 0.85, item.color);
          ctx.restore();
        }
      });
    } else if (state.askRoute && state.askRoute.length > 1) {
      var askPts = pctPathToWorld(state.askRoute);
      ctx.save();
      ctx.setLineDash([0.7, 0.55]);
      ctx.strokeStyle = "#2f8ab5";
      ctx.lineWidth = 0.42;
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      tracePolyline(ctx, askPts);
      ctx.stroke();
      ctx.restore();
      var mark = pointAlongPolyline(askPts, 0.55);
      if (mark) {
        drawArrowHead(ctx, mark[0], mark[1], mark[2], 0.9, "#2f8ab5");
      }
    }

    var itinerary = state.itinerary;
    if (!itinerary || !itinerary.stops.length) { return; }
    var pts = itinerary.stops.map(function (stop) {
      var poi = state.poiMap[stop.poi_id];
      return poi ? poiWorld(poi) : pctToWorld(stop.x, stop.y);
    });

    if (pts.length > 1) {
      var curve;
      if (itinerary.route_path && itinerary.route_path.length >= 2) {
        curve = pctPathToWorld(itinerary.route_path);
      } else {
        curve = catmullRom(pts, false, 14);
      }
      if (itinerary.return_minutes > 0) {
        var back;
        if (itinerary.return_path && itinerary.return_path.length >= 2) {
          back = pctPathToWorld(itinerary.return_path);
        } else {
          back = catmullRom([pts[pts.length - 1], pts[0]], false, 14);
        }
        ctx.save();
        ctx.setLineDash([0.8, 0.75]);
        ctx.strokeStyle = "rgba(84, 140, 105, .8)";
        ctx.lineWidth = 0.34;
        tracePolyline(ctx, back);
        ctx.stroke();
        ctx.restore();
      }
      tracePolyline(ctx, curve);
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      ctx.strokeStyle = "rgba(30, 60, 35, .22)";
      ctx.lineWidth = 2.05;
      ctx.stroke();
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 1.6;
      ctx.stroke();
      ctx.strokeStyle = "#237a48";
      ctx.lineWidth = 1.05;
      ctx.stroke();

      ctx.save();
      ctx.setLineDash([1.1, 1.9]);
      ctx.lineDashOffset = -((ts || 0) / 1000) * 2.6;
      ctx.strokeStyle = "rgba(224, 248, 208, .95)";
      ctx.lineWidth = 0.34;
      ctx.lineCap = "round";
      tracePolyline(ctx, curve);
      ctx.stroke();
      ctx.restore();

      drawRouteArrows(ctx, curve);
    }
  }

  function pointAlongPolyline(points, ratio) {
    if (!points || points.length < 2) { return null; }
    var total = 0;
    var segs = [];
    for (var i = 1; i < points.length; i++) {
      var d = Math.sqrt(Math.pow(points[i][0] - points[i - 1][0], 2) + Math.pow(points[i][1] - points[i - 1][1], 2));
      segs.push(d);
      total += d;
    }
    var target = total * ratio;
    var acc = 0;
    for (var j = 1; j < points.length; j++) {
      var len = segs[j - 1];
      if (acc + len >= target && len > 0) {
        var t = (target - acc) / len;
        return [
          points[j - 1][0] + (points[j][0] - points[j - 1][0]) * t,
          points[j - 1][1] + (points[j][1] - points[j - 1][1]) * t,
          Math.atan2(points[j][1] - points[j - 1][1], points[j][0] - points[j - 1][0])
        ];
      }
      acc += len;
    }
    return null;
  }

  function drawArrowHead(ctx, x, y, angle, size, color) {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(angle);
    ctx.beginPath();
    ctx.moveTo(size, 0);
    ctx.lineTo(-size * 0.75, size * 0.68);
    ctx.lineTo(-size * 0.35, 0);
    ctx.lineTo(-size * 0.75, -size * 0.68);
    ctx.closePath();
    ctx.fillStyle = color;
    ctx.fill();
    ctx.restore();
  }

  function drawRouteArrows(ctx, curve) {
    var total = 0;
    var segLen = [];
    for (var i = 1; i < curve.length; i++) {
      var dx = curve[i][0] - curve[i - 1][0];
      var dy = curve[i][1] - curve[i - 1][1];
      var d = Math.sqrt(dx * dx + dy * dy);
      segLen.push(d);
      total += d;
    }
    if (total < 8 || curve.length < 2) { return; }
    var step = 11;
    var target = step * 0.75;
    var acc = 0;
    for (var j = 1; j < curve.length; j++) {
      var len = segLen[j - 1];
      if (len <= 0) { continue; }
      while (target <= acc + len && target < total - 3) {
        var t = (target - acc) / len;
        var x = curve[j - 1][0] + (curve[j][0] - curve[j - 1][0]) * t;
        var y = curve[j - 1][1] + (curve[j][1] - curve[j - 1][1]) * t;
        var angle = Math.atan2(curve[j][1] - curve[j - 1][1], curve[j][0] - curve[j - 1][0]);
        drawArrowHead(ctx, x, y, angle, 0.82, "#ffffff");
        target += step;
      }
      acc += len;
    }
  }

  function visiblePoiList() {
    var filter = state.mapFilter;
    if (filter === "route") { return []; }
    var list = [];
    state.pois.forEach(function (poi) {
      if (filter === "all" || categoryGroup(poi.category) === filter) { list.push(poi); }
    });
    return list;
  }

  function pinGeometry(x, y, r) {
    return { cx: x, cy: y - r * 1.35 - 2 };
  }

  function drawPulse(ctx, x, y, r, ts, color) {
    var phase = (((ts || 0) / 1000) % 1.4) / 1.4;
    ctx.save();
    ctx.beginPath();
    ctx.arc(x, y, r + 4 + phase * 10, 0, Math.PI * 2);
    ctx.strokeStyle = color;
    ctx.globalAlpha = (1 - phase) * 0.55;
    ctx.lineWidth = 2.2;
    ctx.stroke();
    ctx.restore();
  }

  function drawPinIcon(ctx, x, y, icon, r) {
    ctx.save();
    ctx.translate(x, y);
    ctx.fillStyle = "#ffffff";
    ctx.strokeStyle = "#ffffff";
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    if (icon === "parking") {
      ctx.font = "800 " + Math.round(r * 1.05) + "px 'Segoe UI', 'Microsoft YaHei', sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText("P", 0, 0.5);
      ctx.restore();
      return;
    }
    var k = r * 0.62;
    ctx.scale(k, k);
    if (icon === "teach") {
      ctx.beginPath();
      ctx.moveTo(-0.95, -0.1);
      ctx.lineTo(0, -0.62);
      ctx.lineTo(0.95, -0.1);
      ctx.lineTo(0, 0.42);
      ctx.closePath();
      ctx.fill();
      ctx.lineWidth = 0.2;
      ctx.beginPath();
      ctx.moveTo(-0.52, 0.22);
      ctx.lineTo(-0.52, 0.6);
      ctx.quadraticCurveTo(0, 0.92, 0.52, 0.6);
      ctx.lineTo(0.52, 0.22);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(0.9, -0.08);
      ctx.lineTo(0.9, 0.42);
      ctx.stroke();
    } else if (icon === "book") {
      ctx.lineWidth = 0.2;
      ctx.beginPath();
      ctx.moveTo(0, -0.5);
      ctx.quadraticCurveTo(-0.45, -0.78, -0.92, -0.5);
      ctx.lineTo(-0.92, 0.55);
      ctx.quadraticCurveTo(-0.45, 0.3, 0, 0.58);
      ctx.quadraticCurveTo(0.45, 0.3, 0.92, 0.55);
      ctx.lineTo(0.92, -0.5);
      ctx.quadraticCurveTo(0.45, -0.78, 0, -0.5);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(0, -0.5);
      ctx.lineTo(0, 0.58);
      ctx.stroke();
    } else if (icon === "tree") {
      ctx.beginPath();
      ctx.arc(0, -0.2, 0.62, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillRect(-0.16, 0.28, 0.32, 0.56);
    } else if (icon === "ball") {
      ctx.lineWidth = 0.2;
      ctx.beginPath();
      ctx.arc(0, 0, 0.72, 0, Math.PI * 2);
      ctx.stroke();
      ctx.beginPath();
      for (var i = 0; i < 5; i++) {
        var angle = -Math.PI / 2 + i * Math.PI * 2 / 5;
        var px = Math.cos(angle) * 0.34;
        var py = Math.sin(angle) * 0.34;
        if (i === 0) { ctx.moveTo(px, py); } else { ctx.lineTo(px, py); }
      }
      ctx.closePath();
      ctx.fill();
    } else if (icon === "food") {
      ctx.beginPath();
      ctx.moveTo(-0.85, 0.02);
      ctx.lineTo(0.85, 0.02);
      ctx.arc(0, 0.02, 0.85, 0, Math.PI);
      ctx.closePath();
      ctx.fill();
      ctx.lineWidth = 0.18;
      [-0.42, 0, 0.42].forEach(function (offset) {
        ctx.beginPath();
        ctx.moveTo(offset, -0.22);
        ctx.quadraticCurveTo(offset + 0.16, -0.46, offset, -0.72);
        ctx.stroke();
      });
    } else if (icon === "house") {
      ctx.lineWidth = 0.22;
      ctx.beginPath();
      ctx.moveTo(-0.85, -0.05);
      ctx.lineTo(0, -0.82);
      ctx.lineTo(0.85, -0.05);
      ctx.lineTo(0.62, -0.05);
      ctx.lineTo(0.62, 0.72);
      ctx.lineTo(-0.62, 0.72);
      ctx.lineTo(-0.62, -0.05);
      ctx.closePath();
      ctx.stroke();
      ctx.fillRect(-0.18, 0.22, 0.36, 0.5);
    } else if (icon === "gate") {
      ctx.lineWidth = 0.22;
      ctx.beginPath();
      ctx.moveTo(-0.72, 0.78);
      ctx.lineTo(-0.72, -0.1);
      ctx.quadraticCurveTo(-0.72, -0.78, 0, -0.78);
      ctx.quadraticCurveTo(0.72, -0.78, 0.72, -0.1);
      ctx.lineTo(0.72, 0.78);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(-0.42, 0.78);
      ctx.lineTo(-0.42, 0.1);
      ctx.quadraticCurveTo(0, -0.32, 0.42, 0.1);
      ctx.lineTo(0.42, 0.78);
      ctx.stroke();
    } else if (icon === "hospital") {
      ctx.fillRect(-0.22, -0.78, 0.44, 1.56);
      ctx.fillRect(-0.78, -0.22, 1.56, 0.44);
    } else if (icon === "track") {
      ctx.lineWidth = 0.2;
      ctx.beginPath();
      ctx.ellipse(0, 0, 0.82, 0.52, 0, 0, Math.PI * 2);
      ctx.stroke();
      ctx.beginPath();
      ctx.ellipse(0, 0, 0.46, 0.24, 0, 0, Math.PI * 2);
      ctx.stroke();
    } else if (icon === "lake") {
      ctx.lineWidth = 0.2;
      [-0.32, 0.06, 0.44].forEach(function (wy) {
        ctx.beginPath();
        ctx.moveTo(-0.78, wy);
        ctx.quadraticCurveTo(-0.42, wy - 0.3, 0, wy);
        ctx.quadraticCurveTo(0.42, wy + 0.3, 0.78, wy);
        ctx.stroke();
      });
    } else {
      ctx.beginPath();
      ctx.arc(0, 0, 0.42, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  }

  function drawDropPin(ctx, x, y, r, color, dark, icon, selected, ts) {
    var geo = pinGeometry(x, y, r);
    var cx = geo.cx;
    var cy = geo.cy;
    ctx.beginPath();
    ctx.ellipse(x, y + 1.5, r * 0.62, r * 0.24, 0, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(60, 50, 30, .2)";
    ctx.fill();
    if (selected) { drawPulse(ctx, x, cy, r, ts, color); }
    ctx.beginPath();
    ctx.moveTo(cx - r * 0.5, cy + r * 0.7);
    ctx.lineTo(x, y);
    ctx.lineTo(cx + r * 0.5, cy + r * 0.7);
    ctx.closePath();
    ctx.fillStyle = color;
    ctx.fill();
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 2.4;
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(cx - r * 0.3, cy - r * 0.34, r * 0.28, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(255, 255, 255, .26)";
    ctx.fill();
    drawPinIcon(ctx, cx, cy + 0.5, icon, r);
  }

  function drawStopPin(ctx, x, y, r, index, selected, ts) {
    var geo = pinGeometry(x, y, r);
    var cx = geo.cx;
    var cy = geo.cy;
    var main = index === 0 ? "#1f5d3c" : "#2f7d4f";
    ctx.beginPath();
    ctx.ellipse(x, y + 1.5, r * 0.66, r * 0.26, 0, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(60, 50, 30, .24)";
    ctx.fill();
    if (selected) { drawPulse(ctx, x, cy, r, ts, "#f2a53a"); }
    ctx.beginPath();
    ctx.moveTo(cx - r * 0.5, cy + r * 0.7);
    ctx.lineTo(x, y);
    ctx.lineTo(cx + r * 0.5, cy + r * 0.7);
    ctx.closePath();
    ctx.fillStyle = main;
    ctx.fill();
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 2.4;
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.fillStyle = main;
    ctx.fill();
    ctx.strokeStyle = selected ? "#f2a53a" : "#ffffff";
    ctx.lineWidth = selected ? 3.2 : 2.6;
    ctx.stroke();
    ctx.fillStyle = "#ffffff";
    ctx.font = "800 " + Math.round(r * 0.95) + "px 'Segoe UI', 'Microsoft YaHei', sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(String(index + 1), cx, cy + 0.5);
  }

  function drawPinLabels(ctx, v, labels) {
    labels.forEach(function (item) {
      ctx.font = (item.strong ? "700 11.5px" : "600 10.5px") + " 'PingFang SC', 'Microsoft YaHei', sans-serif";
      var textW = ctx.measureText(item.text).width;
      var padX = 7;
      var h = 20;
      var w = textW + padX * 2;
      var cx = item.x + item.r + 8;
      var cy = item.y - item.r * 1.35 - 2;
      if (cx + w > v.width - 6) { cx = item.x - item.r - 8 - w; }
      if (cx < 6) { cx = 6; }
      var top = cy - h / 2;
      if (top < v.topSafe) { top = v.topSafe; }
      if (top + h > v.height - 6) { top = v.height - 6 - h; }
      ctx.save();
      ctx.shadowColor = "rgba(50, 40, 20, .18)";
      ctx.shadowBlur = 6;
      ctx.shadowOffsetY = 2;
      roundRectPath(ctx, cx, top, w, h, 9);
      ctx.fillStyle = item.strong ? "rgba(255, 253, 247, .98)" : "rgba(255, 253, 247, .92)";
      ctx.fill();
      ctx.restore();
      roundRectPath(ctx, cx, top, w, h, 9);
      ctx.strokeStyle = item.strong ? item.color : "rgba(120, 105, 80, .22)";
      ctx.lineWidth = item.strong ? 1.4 : 1;
      ctx.stroke();
      ctx.fillStyle = item.strong ? "#263a2c" : "#4d4638";
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillText(item.text, cx + padX, top + h / 2 + 0.5);
    });
  }

  function drawPins(ctx, v, ts) {
    var itinerary = state.itinerary;
    var stops = (itinerary && itinerary.stops) || [];
    var stopByPoi = {};
    stops.forEach(function (stop) { stopByPoi[stop.poi_id] = true; });
    var selected = state.selectedPoi;
    var zoom = state.cam.zoom;
    state.mapMarkers = [];
    var labels = [];

    // 1) 分类图钉（选中项最后画，保证在最上层）
    var pois = visiblePoiList();
    pois.sort(function (a, b) {
      return (a.id === selected ? 1 : 0) - (b.id === selected ? 1 : 0);
    });
    pois.forEach(function (poi) {
      if (stopByPoi[poi.id]) { return; }
      var pos = poiWorld(poi);
      var sp = toScreen(v, pos[0], pos[1]);
      if (sp[0] < -30 || sp[0] > v.width + 30 || sp[1] < -30 || sp[1] > v.height + 30) { return; }
      var meta = CATEGORY_META[categoryGroup(poi.category)];
      var isSelected = selected === poi.id;
      var r = isSelected ? 14 : 11.5;
      drawDropPin(ctx, sp[0], sp[1], r, meta.color, meta.dark, poiIcon(poi), isSelected, ts);
      state.mapMarkers.push({ x: sp[0], y: sp[1], r: r, poi: poi, stop: null });
      if (isSelected || zoom >= 1.45 || (state.mapFilter !== "all" && state.mapFilter !== "route")) {
        labels.push({ x: sp[0], y: sp[1], r: r, text: poi.name, color: meta.color, strong: isSelected });
      }
    });

    // 2) 路线站点
    stops.forEach(function (stop, index) {
      var poi = state.poiMap[stop.poi_id] || stop;
      var pos = state.poiMap[stop.poi_id] ? poiWorld(poi) : pctToWorld(stop.x, stop.y);
      var sp = toScreen(v, pos[0], pos[1]);
      var isSelected = selected === stop.poi_id;
      var r = isSelected ? 18 : 16;
      drawStopPin(ctx, sp[0], sp[1], r, index, isSelected, ts);
      state.mapMarkers.push({ x: sp[0], y: sp[1], r: r, poi: poi, stop: stop });
      labels.push({ x: sp[0], y: sp[1], r: r, text: stop.name, color: "#2f7d4f", strong: true });
    });

    labels.sort(function (a, b) { return (a.strong ? 1 : 0) - (b.strong ? 1 : 0); });

    // 3) 问路多选项的目的地图钉
    if (state.askRoutes) {
      state.askRoutes.forEach(function (item, idx) {
        if (!item.poi) { return; }
        var poi = state.poiMap[item.poi.id] || item.poi;
        if (!poi || typeof poi.x !== "number") { return; }
        var pos = poiWorld(poi);
        var sp = toScreen(v, pos[0], pos[1]);
        if (sp[0] < -30 || sp[0] > v.width + 30 || sp[1] < -30 || sp[1] > v.height + 30) { return; }
        var isActive = idx === state.askSelected;
        var r = isActive ? 15 : 12.5;
        drawDropPin(ctx, sp[0], sp[1], r, item.color, item.color, poiIcon(poi), isActive, ts);
        state.mapMarkers.push({ x: sp[0], y: sp[1], r: r, poi: poi, stop: null });
        labels.push({ x: sp[0], y: sp[1], r: r, text: poi.name, color: item.color, strong: isActive });
      });
    }

    labels.sort(function (a, b) { return (a.strong ? 1 : 0) - (b.strong ? 1 : 0); });
    drawPinLabels(ctx, v, labels);
  }

  function drawMapHint(ctx, v) {
    var text = "选择上方分类查看点位，或先生成一条校园路线";
    ctx.font = "600 12px 'PingFang SC', 'Microsoft YaHei', sans-serif";
    var w = ctx.measureText(text).width + 32;
    var x = (v.width - w) / 2;
    var y = v.height - 48;
    roundRectPath(ctx, x, y, w, 30, 15);
    ctx.fillStyle = "rgba(255, 253, 247, .94)";
    ctx.fill();
    ctx.strokeStyle = "rgba(120, 105, 80, .2)";
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.fillStyle = "#4d5a48";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(text, v.width / 2, y + 15.5);
  }

  // ---------------- 弹窗 ----------------

  function openModal(html) {
    $("modal-body").innerHTML = html;
    $("modal").classList.remove("hidden");
    $("modal-close").focus();
  }

  function closeModal() {
    $("modal").classList.add("hidden");
  }
})();

/* 机械臂控制台前端：原生 JS，无依赖。
 * 数据流：4Hz 轮询 /api/state 做"显示真实"，操作时 POST 意图，UI 不自行推算角度。
 * 拖动滑块的整个过程里，该轴不跟随轮询回填，避免"手指在和程序抢滑块"。
 */
(function () {
  "use strict";
  /* index.html 在脚本没跑起来时会再加载一次 app.js；已经启动过就不再重复初始化 */
  if (window.__armBooted) return;

  var state = null;
  var cfg = null;
  var joints = [];
  var dragging = {};
  var holds = {};           // 松手后等真实位置追上的轴 -> 目标值
  var duration = 800;
  var pollTimer = null;
  var offline = false;

  var $ = function (id) { return document.getElementById(id); };

  /* ---------------- HTTP ---------------- */
  /* 每个请求都必须有超时。板子若收了 TCP 却不回包（socket 池耗尽、协程卡住），
     fetch 会一直挂着：滑块那一路的 inflight 永远不释放、轮询链也断了不续，
     表现出来就是"操作几次以后整页没反应"，但板子其实还在跑。
     3 秒收不到响应就主动放弃，让轮询自己接上，用户还能看到"设备无响应"。 */
  function api(path, body, method, timeoutMs) {
    var opt = { method: method || (body ? "POST" : "GET") };
    if (body) {
      opt.headers = { "Content-Type": "application/json" };
      opt.body = JSON.stringify(body);
    }
    var timer = null, ctrl = null, done = false;
    if (typeof AbortController !== "undefined") {
      ctrl = new AbortController();
      opt.signal = ctrl.signal;
      timer = setTimeout(function () {
        if (done) return;
        try { ctrl.abort(); } catch (e) {}
      }, timeoutMs || 3000);
    }
    function finish() {
      done = true;
      if (timer) { clearTimeout(timer); timer = null; }
    }
    return fetch(path, opt).then(function (r) {
      return r.text().then(function (txt) {
        var j;
        try { j = JSON.parse(txt); } catch (e) {
          /* 带上状态码，方便区分 404(页面/接口版本不一致)、503(设备忙)、500(异常) */
          j = { ok: false, error: "返回不是 JSON（HTTP " + r.status + "）" };
        }
        if (!j.ok) throw new Error(j.error || ("HTTP " + r.status));
        return j;
      });
    }).then(function (j) {
      finish();
      /* 任何一个请求成功，就说明板子在线 —— 立刻把"离线"摘掉。
         滑块那一路 POST 每几十毫秒就有一次成功，比轮询更能代表真实连通性，
         否则"能控制但一直显示离线"这种自相矛盾的状态会一直挂着。 */
      if (offline) {
        offline = false;
        lastPollErr = "";
        try { if (state) render(state); } catch (e) {}
      }
      return j;
    }, function (e) {
      finish();
      if (e && e.name === "AbortError") throw new Error("设备无响应（超时）");
      throw e;
    });
  }

  var toastTimer = null;
  function toast(msg, isErr) {
    var t = $("toast");
    t.textContent = msg;
    t.className = "toast show" + (isErr ? " err" : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.className = "toast"; }, 1800);
  }

  function guard(promise, okMsg) {
    return promise.then(function (r) { if (okMsg) toast(okMsg); return r; })
      .catch(function (e) { toast(e.message || "操作失败", true); });
  }

  /* ---------------- 初始化 ---------------- */
  function buildJoints() {
    var list = $("jointList");
    list.innerHTML = "";
    var home = (cfg && cfg.arm && cfg.arm.home) || {};
    joints.forEach(function (j) {
      var row = document.createElement("div");
      row.className = "joint";
      /* 起始位置取 HOME（/api/config 里没有 angle 字段，直接写 j.angle 会变成 value="NaN"，
         部分浏览器会因此把滑块画成"没有滑块"），首个 /api/state 回来后会立刻校正。 */
      var init = home[j.id] != null ? home[j.id] : 90;
      row.innerHTML =
        '<div class="jname"><b>' + j.id + "</b>" + j.name + "</div>" +
        '<input type="range" step="1" min="' + Math.ceil(j.min_angle) + '" max="' + Math.floor(j.max_angle) +
        '" value="' + Math.round(init) + '" data-id="' + j.id + '">' +
        '<div class="jval"><span id="v-' + j.id + '">--</span><small>°</small></div>';
      list.appendChild(row);
      bindSlider(row.querySelector("input"), j);
    });
  }

  /* 拖动一个轴：单飞（同一时刻只有一个请求在途）+ 最新值合并。
   * 以前是每次 input 都发一个新请求、互相不等，板子上就会排队执行一串"过时指令"，
   * 每一条都会重起一次轨迹，表现出来就是走走停停。 */
  function bindSlider(el, j) {
    var inflight = false;
    var want = null;          // 最新一次用户想要的值
    var sent = null;          // 最近一次真正发出去的值
    var timer = null;

    function send(val) {
      inflight = true;
      sent = val;
      api("/api/joints", { angles: makeAngles(j.id, val), stream: true })
        .catch(function (e) { toast(e.message, true); })
        .then(function () {
          inflight = false;
          if (want !== null && want !== sent) schedule(0);
        });
    }

    function schedule(delay) {
      if (timer) return;
      timer = setTimeout(function () {
        timer = null;
        if (inflight) return;       // 上一单还没回来，等它回来自己续发
        if (want === null || want === sent) return;
        send(want);
      }, delay);
    }

    function release() {
      if (!dragging[j.id] && holds[j.id] == null) return;
      dragging[j.id] = false;
      holds[j.id] = parseFloat(el.value);   // 松手值：等真实位置追上再交还轮询
      want = holds[j.id];
      if (timer) { clearTimeout(timer); timer = null; }
      schedule(0);
    }

    el.addEventListener("pointerdown", function () {
      dragging[j.id] = true;
      delete holds[j.id];
    });

    el.addEventListener("input", function () {
      var v = parseFloat(el.value);
      want = v;
      $("v-" + j.id).textContent = v.toFixed(1);
      /* 先本地跟手显示，请求按 60ms 合并一次 */
      if (!timer && !inflight) schedule(60);
    });

    el.addEventListener("change", release);
    el.addEventListener("pointerup", release);
    el.addEventListener("pointercancel", release);
    el.addEventListener("lostpointercapture", release);
  }

  function makeAngles(id, val) {
    var o = {};
    o[id] = val;
    return o;
  }

  /* ---------------- 轮询与渲染 ---------------- */
  function anyDrag() {
    for (var k in dragging) { if (dragging[k]) return true; }
    return false;
  }

  var lastPollErr = "";
  var lastPollAt = 0;
  var pollFail = 0;          /* 连续失败次数：单次超时不立刻判离线 */
  var lastClientLog = 0;
  var pollInflight = false; /* 上一次轮询还没返回时不叠加新的，避免慢响应时请求越积越多 */
  function poll() {
    if (pollInflight) return;
    pollInflight = true;
    lastPollAt = Date.now();
    var finished = false;
    // 下一拍一定要排上：哪怕 render / renderOffline 抛异常，
    // 也不能让 setTimeout 链断掉（断了就是"页面永久离线且再也刷不回来"）
    function next() {
      if (finished) return;
      finished = true;
      pollInflight = false;
      pollTimer = setTimeout(poll, offline ? 900 : (anyDrag() ? 600 : 300));
    }
    try {
      /* 用 POST 取状态：实测这台手机上"周期性 GET /api/state"的请求发不出去
         （板子侧 get 计数定格，但同一时刻的 POST 一切正常），
         而滑块 POST 一直好使。状态查询没有副作用，用 POST 完全等价。
         超时放宽到 6 秒：STA 模式下板子的 WiFi 省电会让单次请求偶尔卡 1~3 秒，
         3 秒超时会把正常的慢响应当成"离线"，页面频繁闪断。 */
      api("/api/state?lite=1", {}, "POST", 6000).then(function (r) {
        var s = fromLite(r);
        state = s;
        offline = false;
        pollFail = 0;
        lastPollErr = "";
        try { render(s); } catch (e) { lastPollErr = "渲染 " + (e && e.message ? e.message : ""); }
        next();
      }, function (e) {
        pollFail++;
        lastPollErr = (e && e.message) ? String(e.message) : "未知错误";
        /* 连续两次失败才判离线：一次慢响应不改变界面状态 */
        if (pollFail >= 2) {
          offline = true;
          try { renderOffline(); } catch (x) {}
        }
        /* 把原因回传串口，方便在板子日志里直接看到前端到底报了什么；最多 5 秒一条，别给板子添堵 */
        var now = Date.now();
        if (now - lastClientLog > 5000) {
          lastClientLog = now;
          api("/api/_clientlog", { msg: "poll: " + lastPollErr }).catch(function () {});
        }
        next();
      });
    } catch (e) {
      offline = true;
      lastPollErr = (e && e.message) ? String(e.message) : "未知错误";
      next();
    }
  }

  function renderOffline() {
    $("linkDot").className = "dot err";
    var tag = $("modeTag");
    tag.className = "tag stop";
    // 把失败原因直接标在右上角：唯一能区分"超时/连接被重置/503/解析失败"的地方
    var why = lastPollErr.length > 14 ? lastPollErr.slice(0, 14) + "…" : lastPollErr;
    tag.textContent = why ? ("离线 " + why) : "离线";
  }

  function render(s) {
    var sys = s.system || {};
    $("linkDot").className = "dot on";
    $("ipText").textContent = sys.ip || (cfg && cfg.wifi && cfg.wifi.ip) || "--";
    var tag = $("modeTag");
    if (s.estop) {
      tag.className = "tag stop"; tag.textContent = "急停";
    } else if (s.busy) {
      tag.className = "tag run"; tag.textContent = "运动中";
    } else {
      tag.className = "tag"; tag.textContent = "就绪";
    }

    // /api/config 失败时的兜底：/api/state 完整格式里已带齐建滑块所需的字段
    var first = (s.joints || [])[0];
    if (!joints.length && first && first.min_angle != null) {
      joints = s.joints.slice();
      buildJoints();
      buildCalib();
    }

    // 关节
    (s.joints || []).forEach(function (j) {
      var el = document.querySelector('input[data-id="' + j.id + '"]');
      if (!el) return;
      var vEl = $("v-" + j.id);

      // 拖动中：只保留手指位置，服务端回报一律不回填（否则就是"手和程序抢滑块"）
      if (dragging[j.id]) return;

      var hv = holds[j.id];
      if (hv != null) {
        // 松手后，等到目标与真实角都追上再交还给轮询；
        // 否则滑块会先被拽回滞后位置，看起来像"数值往回跳"。
        if (Math.abs(j.target - hv) > 1.5 || Math.abs(j.angle - hv) > 2.5) {
          el.value = Math.round(hv);
          vEl.textContent = j.angle.toFixed(1);
          return;
        }
        delete holds[j.id];
      }

      el.value = Math.round(j.angle);
      var dev = Math.abs(j.target - j.angle);
      var txt = j.angle.toFixed(1);
      if (dev > 1.5) txt += "→" + j.target.toFixed(0);
      vEl.textContent = txt;
    });

    // 夹爪
    if (dragging.G) {
      /* 拖动中不回填，保留手指位置 */
    } else if (holds.G != null) {
      if (Math.abs(s.gripper - holds.G) > 2) {
        $("gripRange").value = holds.G;
      } else {
        delete holds.G;
      }
    } else {
      $("gripRange").value = Math.round(s.gripper);
      $("gripVal").textContent = s.gripper.toFixed(0) + "%";
    }

    // 系统
    var sysObj = s.system || {};
    var kv = [
      ["固件", s.version || "-"],
      ["IP", sysObj.ip || "-"],
      ["已连接客户端", (sysObj.clients == null ? "-" : sysObj.clients)],
      ["运行时长", fmtUptime(s.uptime_s)],
      ["空闲内存", s.mem_free == null ? "-" : Math.round(s.mem_free / 1024) + " KB"],
      ["运动队列", (s.motion && s.motion.queue) + " 段"],
    ];
    $("sysList").innerHTML = kv.map(function (p) {
      return "<dt>" + p[0] + "</dt><dd>" + p[1] + "</dd>";
    }).join("");

    if (s.cart) {
      $("cartText").textContent = "X " + s.cart.x.toFixed(0) + "  Y " +
        s.cart.y.toFixed(0) + "  Z " + s.cart.z.toFixed(0) + "  (mm)";
      drawArm(s.cart);
    }
    // 姿态列表可能被别处改动（精简格式只带数量 poseCount）
    var poseN = s.poseCount != null ? s.poseCount : ((s.poses || []).length);
    if (poseN !== (cfg._poseCount || 0)) {
      cfg._poseCount = poseN;
      loadPoses();
    }
  }

  /* 精简状态 -> 页面内部使用的完整结构。
     板子每次只回每轴的 [编号, 当前角, 目标角]（约 350 字节，完整格式是 1.5KB）：
     轮询数据越小，板子越不容易因为内存回收而打断 50Hz 控制循环，动作才不会一顿一顿。 */
  function fromLite(s) {
    if (!s || !s.j) return s;            // 旧固件返回的是完整格式
    var joints = [];
    for (var i = 0; i < s.j.length; i++) {
      joints.push({ id: s.j[i][0], angle: s.j[i][1], target: s.j[i][2] });
    }
    return {
      joints: joints, cart: s.cart, busy: s.busy, estop: s.estop,
      gripper: s.g, motion: { queue: s.q }, poseCount: s.poses,
      uptime_s: s.up, mem_free: s.mem
    };
  }

  function fmtUptime(s) {
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
    return (h < 10 ? "0" : "") + h + ":" + (m < 10 ? "0" : "") + m + ":" + (x < 10 ? "0" : "") + x;
  }

  /* ---------------- 侧视图 ---------------- */
  function drawArm(cart) {
    var cv = $("armCanvas");
    var c = cv.getContext("2d");
    var W = cv.width, H = cv.height;
    c.clearRect(0, 0, W, H);

    var scale = Math.min((W - 90) / 330.0, (H - 70) / 400.0);
    var ox = 60, oy = H - 42;

    c.strokeStyle = "#22303a";
    c.lineWidth = 1;
    c.beginPath(); c.moveTo(0, oy + 12); c.lineTo(W, oy + 12); c.stroke();

    c.fillStyle = "#1c272d";
    c.fillRect(ox - 22, oy + 4, 44, 8);

    var pts = cart.points || [];
    if (!pts.length) return;

    function XZ(p) { return [ox + p[0] * scale, oy - p[1] * scale]; }

    // 连杆
    c.strokeStyle = "#2fb8a6";
    c.lineWidth = 7;
    c.lineCap = "round";
    c.beginPath();
    for (var i = 0; i < pts.length; i++) {
      var p = XZ(pts[i]);
      if (i === 0) c.moveTo(p[0], p[1]); else c.lineTo(p[0], p[1]);
    }
    c.stroke();

    // 关节点
    for (var k = 0; k < pts.length; k++) {
      var q = XZ(pts[k]);
      c.fillStyle = k === pts.length - 1 ? "#e8a33d" : "#dff6f1";
      c.beginPath(); c.arc(q[0], q[1], k === 0 ? 5 : 6, 0, Math.PI * 2); c.fill();
    }

    // 标注
    c.fillStyle = "#8fa3ad";
    c.font = "13px sans-serif";
    c.fillText("r " + cart.r.toFixed(0) + "mm", 12, 20);
    c.fillText("z " + cart.z.toFixed(0) + "mm", 12, 38);
    c.fillText("yaw " + cart.yaw.toFixed(0) + "°", 12, 56);

    // 比例尺
    c.fillStyle = "#3a4c56";
    c.fillRect(ox, oy + 24, 100 * scale, 3);
    c.fillStyle = "#8fa3ad";
    c.font = "11px sans-serif";
    c.fillText("100mm", ox, oy + 44);
  }

  /* ---------------- 姿态 ---------------- */
  function loadPoses() {
    api("/api/poses").then(function (res) {
      var list = $("poseList");
      list.innerHTML = "";
      $("poseCount").textContent = res.poses.length;
      if (!res.poses.length) {
        list.innerHTML = '<p class="hint" style="margin:0">还没有保存的姿态。</p>';
        return;
      }
      res.poses.forEach(function (p) {
        var row = document.createElement("div");
        row.className = "pose-item";
        var angles = ["A", "B", "C", "W", "G"].map(function (k) {
          return k + (p[k] == null ? "-" : Math.round(p[k]));
        }).join(" ");
        row.innerHTML = '<div><div class="pn">' + p.name + '</div>' +
          '<div class="hint" style="margin:2px 0 0">' + angles + "</div></div>" +
          '<div class="pa"><button data-a="apply" data-n="' + p.name + '">应用</button>' +
          '<button data-a="delete" data-n="' + p.name + '">删除</button></div>';
        list.appendChild(row);
      });
      list.querySelectorAll("button").forEach(function (b) {
        b.addEventListener("click", function () {
          var n = b.getAttribute("data-n");
          var a = b.getAttribute("data-a");
          if (a === "delete") {
            if (!confirm("删除姿态 " + n + " ?")) return;
            guard(api("/api/poses", { action: "delete", name: n }).then(loadPoses), "已删除");
          } else {
            guard(api("/api/poses", { action: "apply", name: n, duration_ms: duration }), "正在执行 " + n);
          }
        });
      });
    }).catch(function () {});
  }

  /* ---------------- 校准 ---------------- */
  function buildCalib() {
    var list = $("calibList");
    list.innerHTML = "";
    joints.forEach(function (j) {
      var row = document.createElement("div");
      row.className = "calib-row";
      row.innerHTML =
        '<div class="calib-top"><b>' + j.id + " · " + j.name + "</b>" +
        '<span class="off" id="off-' + j.id + '">' + j.offset.toFixed(1) + "°</span></div>" +
        '<div class="calib-ctrl">' +
        '<button class="btn small" data-c="off" data-d="-1" data-j="' + j.id + '">-1</button>' +
        '<button class="btn small" data-c="off" data-d="-0.2" data-j="' + j.id + '">-.2</button>' +
        '<span>偏移</span>' +
        '<button class="btn small" data-c="off" data-d="0.2" data-j="' + j.id + '">+.2</button>' +
        '<button class="btn small" data-c="off" data-d="1" data-j="' + j.id + '">+1</button>' +
        '</div>' +
        '<div class="calib-ctrl" style="margin-top:8px">' +
        '<span>限位</span>' +
        '<input type="number" step="1" value="' + j.min_angle + '" data-c="min" data-j="' + j.id + '">' +
        '<span>~</span>' +
        '<input type="number" step="1" value="' + j.max_angle + '" data-c="max" data-j="' + j.id + '">' +
        "</div>";
      list.appendChild(row);
    });

    list.querySelectorAll("button").forEach(function (b) {
      b.addEventListener("click", function () {
        var id = b.getAttribute("data-j");
        var d = parseFloat(b.getAttribute("data-d"));
        guard(api("/api/calib", { joint: id, delta: d }).then(function (res) {
          var j = joints.find(function (x) { return x.id === id; });
          j.offset = res.offset;
          $("off-" + id).textContent = res.offset.toFixed(1) + "°";
        }), null);
      });
    });

    list.querySelectorAll("input").forEach(function (inp) {
      inp.addEventListener("change", function () {
        var id = inp.getAttribute("data-j");
        var kind = inp.getAttribute("data-c");
        var patch = {};
        patch[kind === "min" ? "min_angle" : "max_angle"] = parseFloat(inp.value);
        guard(api("/api/config", { joint: id, patch: patch }), "限位已更新");
      });
    });
  }

  /* ---------------- 绑定 ---------------- */
  function bindGlobal() {
    document.querySelectorAll(".tab").forEach(function (btn) {
      btn.addEventListener("click", function () {
        document.querySelectorAll(".tab").forEach(function (b) { b.classList.remove("active"); });
        document.querySelectorAll(".panel").forEach(function (p) { p.classList.remove("active"); });
        btn.classList.add("active");
        $("tab-" + btn.getAttribute("data-tab")).classList.add("active");
        if (btn.getAttribute("data-tab") === "pose") loadPoses();
      });
    });

    $("speedSeg").querySelectorAll("button").forEach(function (b) {
      b.addEventListener("click", function () {
        $("speedSeg").querySelectorAll("button").forEach(function (x) { x.classList.remove("on"); });
        b.classList.add("on");
        duration = parseInt(b.getAttribute("data-speed"), 10);
      });
    });

    // 急停
    $("btnEstop").addEventListener("click", function () {
      if (!confirm("确认急停？全部舵机将立即卸力。")) return;
      guard(api("/api/estop", {}), "已急停");
    });
    $("btnResume").addEventListener("click", function () {
      guard(api("/api/resume", {}), "已恢复输出");
    });
    $("btnHome").addEventListener("click", function () {
      guard(api("/api/home", { duration_ms: 1500 }), "回中");
    });

    // 夹爪
    var gt = null;
    var gripIn = false;
    var gripWant = null;

    function gripSend(v) {
      gripIn = true;
      api("/api/gripper", { value: v, stream: true })
        .catch(function (e) { toast(e.message, true); })
        .then(function () {
          gripIn = false;
          if (gripWant !== null && gripWant !== v && !gt) {
            gt = setTimeout(function () { gt = null; gripSend(gripWant); }, 0);
          }
        });
    }

    function gripRelease(e) {
      if (!dragging.G && holds.G == null) return;
      dragging.G = false;
      holds.G = parseInt(e.target.value, 10);
      gripWant = holds.G;
      if (gt) { clearTimeout(gt); gt = null; }
      if (!gripIn) gripSend(gripWant);
    }

    $("gripRange").addEventListener("pointerdown", function () {
      dragging.G = true;
      delete holds.G;
    });
    $("gripRange").addEventListener("input", function (e) {
      var v = parseInt(e.target.value, 10);
      gripWant = v;
      $("gripVal").textContent = v + "%";
      if (gt || gripIn) return;      // 合并成 80ms 一次，且不并发
      gt = setTimeout(function () { gt = null; gripSend(gripWant); }, 80);
    });
    $("gripRange").addEventListener("change", gripRelease);
    $("gripRange").addEventListener("pointerup", gripRelease);
    $("gripRange").addEventListener("pointercancel", gripRelease);
    $("gripOpen").addEventListener("click", function () {
      dragging.G = false; delete holds.G;
      guard(api("/api/gripper", { value: 100, duration_ms: 500 }), "夹爪张开");
    });
    $("gripClose").addEventListener("click", function () {
      dragging.G = false; delete holds.G;
      guard(api("/api/gripper", { value: 0, duration_ms: 500 }), "夹爪闭合");
    });

    // 保存姿态
    $("btnSavePose").addEventListener("click", function () {
      var name = $("poseName").value.trim().toUpperCase();
      if (!name) { toast("请填写姿态名", true); return; }
      guard(api("/api/poses", { action: "save", name: name }).then(loadPoses), "已保存 " + name);
    });

    // 配置落盘
    $("btnSaveCfg").addEventListener("click", function () {
      guard(api("/api/config/save", {}), "配置已写入 flash");
    });
  }

  /* ---------------- 启动 ---------------- */
  function boot() {
    window.__armBooted = true;      // 供 index.html 的自检脚本判断脚本是否真的执行了
    api("/api/config").then(function (res) {
      cfg = res;
      joints = res.servos.slice();
      if (!joints.length) throw new Error("配置里没有舵机表（SERVOS 为空）");
      buildJoints();
      buildCalib();
      $("ipText").textContent = res.wifi.ip;
      poll();
    }).catch(function (e) {
      toast("无法连接机械臂: " + e.message, true);
      var box = $("jointList");
      if (box && !box.children.length) {
        box.innerHTML = '<p class="hint" style="margin:0" id="bootErr">读取 /api/config 失败：' +
          e.message + '</p>';
      }
      poll();                       // 仍然轮询：接口恢复后能自动回到正常界面
    });
    bindGlobal();

    /* 看门狗：手机浏览器在后台/锁屏时会冻结 setTimeout，回到前台后那条链
       可能就不再续了（表现：页面永远停在"离线"，但拖动还能动）。
       每 1.5 秒看一眼"最近轮询过没有"，没有就补一拍。 */
    if (!window.__armWatchdog) {
      window.__armWatchdog = setInterval(function () {
        if (document.hidden) return;
        if (Date.now() - lastPollAt > 1500) poll();
      }, 1500);
    }
    /* 手指一碰页面就顺手补一次状态，别让用户等下一拍 */
    document.addEventListener("pointerdown", function () {
      if (Date.now() - lastPollAt > 1200) poll();
    }, true);
  }

  document.addEventListener("visibilitychange", function () {
    if (document.hidden) {
      clearTimeout(pollTimer);
    } else {
      clearTimeout(pollTimer);
      poll();
    }
  });

  boot();
})();

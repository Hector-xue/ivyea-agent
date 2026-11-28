/* ==========================================================================
   Ivyea Kit · 公共脚本（2026-11-28）
   - 顶栏：滚动后加底、下滚收起上滚放出、窄屏菜单
   - 进场动效：[data-r] 进视口加 .in（1.2s 兜底，避免整页停在透明）
   - 卡片光斑、复制按钮、中英切换（data-en，中文即原文）
   - 首屏「常春藤等高线」WebGL 背景：<canvas class="ik-field" data-i="0.6" data-fx="0.72" data-fy="0.5">
     不支持 WebGL / 减少动效时退回静态渐变，不影响内容。
   源文件只在 /root/ivyea-portal/kit/，各站是副本。
   ========================================================================== */
(function () {
  "use strict";
  var d = document, root = d.documentElement;
  var $ = function (s, r) { return (r || d).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || d).querySelectorAll(s)); };
  var reduce = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  var coarse = window.matchMedia && matchMedia("(pointer: coarse)").matches;
  var IK = window.IvyeaKit = { reduce: reduce, coarse: coarse };

  /* ---------- 顶栏 ---------- */
  var top = $(".ik-top");
  if (top) {
    var lastY = window.scrollY, ticking = false;
    var onScroll = function () {
      var y = window.scrollY;
      top.classList.toggle("scrolled", y > 10);
      if (!top.classList.contains("open")) top.classList.toggle("hide", y > 480 && y > lastY + 2);
      if (y < lastY - 2 || y < 480) top.classList.remove("hide");
      lastY = y; ticking = false;
    };
    window.addEventListener("scroll", function () { if (!ticking) { ticking = true; requestAnimationFrame(onScroll); } }, { passive: true });
    onScroll();
    var menu = $(".ik-menu", top);
    if (menu) {
      var setOpen = function (open) {
        top.classList.toggle("open", open);
        menu.setAttribute("aria-expanded", open ? "true" : "false");
        d.body.style.overflow = open ? "hidden" : "";
      };
      menu.addEventListener("click", function () { setOpen(!top.classList.contains("open")); });
      $$(".ik-nav a", top).forEach(function (a) { a.addEventListener("click", function () { setOpen(false); }); });
      d.addEventListener("keydown", function (e) { if (e.key === "Escape") setOpen(false); });
      window.addEventListener("resize", function () { if (innerWidth > 900 && top.classList.contains("open")) setOpen(false); });
    }
  }

  /* ---------- 进场 ---------- */
  IK.reveal = function (scope) {
    var els = $$("[data-r]:not(.in)", scope);
    if (reduce || !("IntersectionObserver" in window)) { els.forEach(function (el) { el.classList.add("in"); }); return; }
    var io = new IntersectionObserver(function (es) {
      es.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } });
    }, { rootMargin: "0px 0px -7% 0px", threshold: 0.04 });
    els.forEach(function (el) { io.observe(el); });
    setTimeout(function () {
      els.forEach(function (el) { if (el.getBoundingClientRect().top < innerHeight) el.classList.add("in"); });
    }, 1200);
  };
  if (!root.hasAttribute("data-ik-manual-reveal")) IK.reveal();

  /* ---------- 卡片光斑 ---------- */
  if (!coarse) $$(".ik-card").forEach(function (c) {
    c.addEventListener("pointermove", function (e) {
      var r = c.getBoundingClientRect();
      c.style.setProperty("--mx", (e.clientX - r.left) + "px");
      c.style.setProperty("--my", (e.clientY - r.top) + "px");
    });
  });

  /* ---------- 复制 ---------- */
  IK.copy = function (t) {
    function legacy() {
      var ta = d.createElement("textarea");
      ta.value = t; ta.setAttribute("readonly", ""); ta.style.cssText = "position:fixed;top:0;left:0;opacity:0";
      d.body.appendChild(ta); ta.select(); ta.setSelectionRange(0, t.length);
      var ok = false; try { ok = d.execCommand("copy"); } catch (e) {}
      d.body.removeChild(ta);
      return ok ? Promise.resolve() : Promise.reject(new Error("copy failed"));
    }
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(t).catch(legacy);
    return legacy();
  };
  $$("[data-copy],[data-copy-from]").forEach(function (b) {
    var timer, label = b.textContent;
    b.addEventListener("click", function () {
      var src = b.getAttribute("data-copy-from");
      var text = src ? (($(src) || {}).innerText || "").replace(/^\s*[$>]\s?/gm, "").trim() : b.getAttribute("data-copy");
      var en = root.lang === "en";
      IK.copy(text).then(function () {
        b.classList.add("ok"); if (!b.hasAttribute("data-copy-silent")) b.textContent = en ? "Copied" : "已复制";
      }, function () {
        if (!b.hasAttribute("data-copy-silent")) b.textContent = en ? "Select to copy" : "请手动选中复制";
      });
      clearTimeout(timer);
      timer = setTimeout(function () { b.classList.remove("ok"); if (!b.hasAttribute("data-copy-silent")) b.textContent = label; }, 2400);
      var ev = b.getAttribute("data-ia");
      try { if (ev && typeof window.ia === "function") window.ia(ev); } catch (e) {}
    });
  });

  /* ---------- 中英切换（页面有 .ik-lang 按钮才启用） ---------- */
  // 页面自己有语言切换脚本时给按钮加 data-ik-own，Kit 就不接管
  var langBtn = $(".ik-lang:not([data-ik-own])");
  if (langBtn) {
    var zh = new Map();
    $$("[data-en]").forEach(function (el) { zh.set(el, el.innerHTML); });
    var titleZh = d.title, metaEn = $('meta[name="ik-title-en"]');
    var store = function (k, v) { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; } };
    IK.setLang = function (lang) {
      var en = lang === "en";
      zh.forEach(function (html, el) { el.innerHTML = en ? el.getAttribute("data-en") : html; });
      $$("[data-en-label]").forEach(function (el) {
        if (!el.hasAttribute("data-zh-label")) el.setAttribute("data-zh-label", el.getAttribute("aria-label") || "");
        el.setAttribute("aria-label", en ? el.getAttribute("data-en-label") : el.getAttribute("data-zh-label"));
      });
      $$("[data-en-href]").forEach(function (a) {
        if (!a.hasAttribute("data-zh-href")) a.setAttribute("data-zh-href", a.getAttribute("href"));
        a.setAttribute("href", en ? a.getAttribute("data-en-href") : a.getAttribute("data-zh-href"));
      });
      root.lang = en ? "en" : "zh-CN";
      if (metaEn) d.title = en ? metaEn.content : titleZh;
      langBtn.textContent = en ? "中" : "EN";
      store("ivyea-lang", lang);
      try { d.dispatchEvent(new CustomEvent("ik:lang", { detail: lang })); } catch (e) {}
    };
    var qp = null; try { qp = new URLSearchParams(location.search).get("lang"); } catch (e) {}
    var saved = (qp === "en" || qp === "zh") ? qp : store("ivyea-lang");
    var initial = saved || ((navigator.language || "zh").toLowerCase().indexOf("zh") === 0 ? "zh" : "en");
    if (initial === "en") IK.setLang("en");
    langBtn.addEventListener("click", function () { IK.setLang(root.lang === "en" ? "zh" : "en"); });
  }

  /* ---------- 环境类名：微信 / 手机（二维码提示用） ---------- */
  (function () {
    var ua = navigator.userAgent || "";
    var mob = /Android|iPhone|iPad|iPod|Mobile|HarmonyOS/i.test(ua) || (navigator.maxTouchPoints > 1 && /Macintosh/.test(ua));
    if (mob) root.classList.add(/MicroMessenger/i.test(ua) ? "env-wechat" : "env-mobile");
  })();

  /* ---------- 常春藤等高线 ---------- */
  IK.FIELD_FRAG = [
    "precision highp float;",
    "uniform vec2 uR;uniform float uT;uniform vec2 uM;uniform float uMI;uniform float uI;uniform vec2 uF;uniform float uFade;",
    "float h(vec2 p){return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453);}",
    "float n(vec2 p){vec2 i=floor(p),f=fract(p);vec2 u=f*f*(3.-2.*f);",
    " return mix(mix(h(i),h(i+vec2(1.,0.)),u.x),mix(h(i+vec2(0.,1.)),h(i+vec2(1.,1.)),u.x),u.y);}",
    "float fbm(vec2 p){float v=0.,a=.5;mat2 m=mat2(1.6,1.2,-1.2,1.6);for(int i=0;i<4;i++){v+=a*n(p);p=m*p;a*=.5;}return v;}",
    "void main(){",
    " vec2 uv=gl_FragCoord.xy/uR;float asp=uR.x/uR.y;",
    " vec2 p=vec2(uv.x*asp,uv.y);vec2 m=vec2(uM.x*asp,uM.y);",
    " vec2 dm=p-m;float md=exp(-dot(dm,dm)*7.)*uMI;",
    " float ang=md*2.2;mat2 rot=mat2(cos(ang),-sin(ang),sin(ang),cos(ang));",
    " vec2 pp=(m+rot*dm)*.85;float t=uT*.028;",
    " vec2 q=vec2(fbm(pp+vec2(0.,t)),fbm(pp+vec2(5.2,1.3)-t));",
    " vec2 r=vec2(fbm(pp+2.4*q+vec2(1.7,9.2)+t*1.3),fbm(pp+2.4*q+vec2(8.3,2.8)-t));",
    " float f=fbm(pp+2.4*r);",
    " vec2 fd=(uv-uF)*vec2(asp,1.);float fm=exp(-dot(fd,fd)*1.4);",
    " float k=clamp((f-.42)*2.6,0.,1.)*uI*(.2+.8*fm)+md*.16;",
    " vec3 c=vec3(.969,.973,.953);",
    " c=mix(c,vec3(.902,.925,.855),smoothstep(.02,.3,k));",
    " c=mix(c,vec3(.78,.84,.68),smoothstep(.3,.7,k)*.8);",
    " c=mix(c,vec3(.6,.69,.52),smoothstep(.7,1.,k)*.6);",
    // 等高线：7 层，越靠近焦点和光标越清楚
    " float lv=f*7.;float b=abs(fract(lv)-.5)*2.;",
    " float lw=.045+.03*fm;float line=smoothstep(1.-lw,1.,b);",
    " c=mix(c,vec3(.24,.353,.165),line*(.05+.22*fm+.4*md)*uI);",
    " c+= (h(gl_FragCoord.xy+fract(uT*.7)*91.)-.5)*.016;",
    " c=mix(vec3(.969,.973,.953),c,uFade);",
    " gl_FragColor=vec4(c,1.);}"
  ].join("\n");

  IK.makeGL = function (canvas) {
    var gl = null;
    try { gl = canvas.getContext("webgl", { antialias: false, alpha: false, premultipliedAlpha: false, powerPreference: "low-power" }); } catch (e) {}
    return gl;
  };
  IK.program = function (gl, vs, fs) {
    function sh(type, src) {
      var s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s) || "shader");
      return s;
    }
    var p = gl.createProgram();
    gl.attachShader(p, sh(gl.VERTEX_SHADER, vs)); gl.attachShader(p, sh(gl.FRAGMENT_SHADER, fs)); gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p) || "link");
    return p;
  };

  IK.field = function (canvas, opts) {
    opts = opts || {};
    var gl = IK.makeGL(canvas);
    if (!gl) { canvas.classList.add("ik-field-fallback"); return null; }
    var prog;
    try { prog = IK.program(gl, "attribute vec2 a;void main(){gl_Position=vec4(a,0.,1.);}", IK.FIELD_FRAG); }
    catch (e) { canvas.classList.add("ik-field-fallback"); if (window.console) console.warn("[ivyea-kit] field shader:", e.message); return null; }
    gl.useProgram(prog);
    var buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    var loc = gl.getAttribLocation(prog, "a"); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    var U = {}; ["uR", "uT", "uM", "uMI", "uI", "uF", "uFade"].forEach(function (k) { U[k] = gl.getUniformLocation(prog, k); });
    var I = parseFloat(canvas.getAttribute("data-i") || "0.7");
    var F = [parseFloat(canvas.getAttribute("data-fx") || "0.7"), parseFloat(canvas.getAttribute("data-fy") || "0.55")];
    var scale = 0.7, mouse = [F[0], F[1]], target = [F[0], F[1]], mi = 0, miT = 0, visible = true, t0 = performance.now(), slow = 0, raf = 0, fade = 0;
    function size() {
      var r = canvas.getBoundingClientRect();
      var w = Math.max(2, Math.round(r.width * scale)), h = Math.max(2, Math.round(r.height * scale));
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; gl.viewport(0, 0, w, h); }
    }
    var host = opts.host || canvas.parentElement;
    host.addEventListener("pointermove", function (e) {
      var r = canvas.getBoundingClientRect();
      target[0] = (e.clientX - r.left) / r.width; target[1] = 1 - (e.clientY - r.top) / r.height; miT = 1;
    }, { passive: true });
    host.addEventListener("pointerleave", function () { miT = 0; });
    var last = performance.now();
    function frame(now) {
      raf = 0;
      var dt = now - last; last = now;
      if (dt > 40 && dt < 200) slow++; else if (slow > 0) slow -= .25;
      if (slow > 40 && scale > .45) { scale = .45; slow = 0; }
      size();
      mouse[0] += (target[0] - mouse[0]) * .06; mouse[1] += (target[1] - mouse[1]) * .06;
      mi += (miT - mi) * .04; miT *= .985;
      fade = Math.min(1, fade + dt / 900);
      gl.uniform2f(U.uR, canvas.width, canvas.height);
      gl.uniform1f(U.uT, reduce ? 12 : (now - t0) / 1000);
      gl.uniform2f(U.uM, mouse[0], mouse[1]); gl.uniform1f(U.uMI, mi);
      gl.uniform1f(U.uI, I); gl.uniform2f(U.uF, F[0], F[1]); gl.uniform1f(U.uFade, reduce ? 1 : fade);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      if (!reduce && visible && !d.hidden) raf = requestAnimationFrame(frame);
    }
    function kick() { if (!raf) { last = performance.now(); raf = requestAnimationFrame(frame); } }
    if ("IntersectionObserver" in window) {
      new IntersectionObserver(function (es) { visible = es[0].isIntersecting; if (visible) kick(); }, { threshold: 0 }).observe(canvas);
    }
    d.addEventListener("visibilitychange", function () { if (!d.hidden) kick(); });
    window.addEventListener("resize", kick);
    kick();
    return {
      kick: kick,
      set: function (i, fx, fy) { I = i; if (fx != null) { F[0] = fx; F[1] = fy; } if (reduce) kick(); }
    };
  };
  $$("canvas.ik-field").forEach(function (c) { IK.field(c, { host: c.getAttribute("data-host") === "window" ? window : null }); });
})();

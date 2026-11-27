/* Tiny canvas chart: scatter + line, crosshair tooltip, theme-aware. No dependencies. */
(function () {
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

  function niceTicks(min, max, count) {
    if (!isFinite(min) || !isFinite(max)) return [0, 1];
    if (min === max) { max = min + 1; min = min - (min === 0 ? 0 : 1); }
    const span = max - min, raw = span / Math.max(1, count);
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => span / s <= count) || 10 * mag;
    const out = [], lo = Math.floor(min / step) * step, hi = Math.ceil(max / step - 1e-9) * step;
    for (let v = lo; v <= hi + step * 1e-9; v += step) out.push(+v.toFixed(10));
    return out;
  }

  function fmtNum(v) {
    const a = Math.abs(v);
    if (a >= 1e9) return (v / 1e9).toFixed(1).replace(/\.0$/, '') + 'B';
    if (a >= 1e6) return (+(v / 1e6).toFixed(2)) + 'M';
    if (a >= 1e4) return (v / 1e3).toFixed(0) + 'K';
    if (a >= 1e3) return (v / 1e3).toFixed(1).replace(/\.0$/, '') + 'K';
    if (a === 0) return '0';
    if (a < 0.01) return v.toExponential(1);
    if (a < 10) return (+v.toFixed(2)).toString();
    return Math.round(v).toLocaleString();
  }

  function rolling(y, n) {
    const out = new Array(y.length);
    let sum = 0;
    for (let i = 0; i < y.length; i++) {
      sum += y[i];
      if (i >= n) sum -= y[i - n];
      out[i] = sum / Math.min(i + 1, n);
    }
    return out;
  }

  class Chart {
    constructor(canvas, opts = {}) {
      this.c = canvas; this.ctx = canvas.getContext('2d');
      this.opts = Object.assign({ xFmt: fmtNum, yFmt: fmtNum, xLabel: 'training steps', tipTitle: 'Step' }, opts);
      this.series = []; this.hover = null;
      this.tip = document.getElementById('tip');
      this.ro = new ResizeObserver(() => this.draw()); this.ro.observe(canvas);
      canvas.addEventListener('mousemove', (e) => this.onMove(e));
      canvas.addEventListener('mouseleave', () => { this.hover = null; this.tip.classList.add('hidden'); this.draw(); });
    }
    destroy() { this.ro.disconnect(); this.tip.classList.add('hidden'); }
    set(series) { this.series = series; this.draw(); }

    layout() {
      const dpr = window.devicePixelRatio || 1, w = this.c.clientWidth, h = this.c.clientHeight;
      if (this.c.width !== Math.round(w * dpr) || this.c.height !== Math.round(h * dpr)) {
        this.c.width = Math.round(w * dpr); this.c.height = Math.round(h * dpr);
      }
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      return { w, h, l: 52, r: 12, t: 10, b: 30 };
    }

    bounds() {
      let xmin = Infinity, xmax = -Infinity, ymin = Infinity, ymax = -Infinity;
      for (const s of this.series) for (let i = 0; i < s.x.length; i++) {
        const x = s.x[i], y = s.y[i];
        if (y == null || !isFinite(y)) continue;
        if (x < xmin) xmin = x; if (x > xmax) xmax = x; if (y < ymin) ymin = y; if (y > ymax) ymax = y;
      }
      if (this.opts.zero !== false && ymin > 0) ymin = 0;
      return { xmin, xmax, ymin, ymax };
    }

    draw() {
      const ctx = this.ctx, L = this.layout(), { w, h } = L;
      ctx.clearRect(0, 0, w, h);
      const hasData = this.series.some(s => s.x.length > 1);
      if (!hasData) {
        ctx.fillStyle = css('--ink-3'); ctx.font = '13px system-ui'; ctx.textAlign = 'center';
        ctx.fillText(this.opts.empty || 'Waiting for the first attempts…', w / 2, h / 2); return;
      }
      const B = this.bounds();
      const yt = niceTicks(B.ymin, B.ymax, h > 200 ? 5 : 3);
      const xt = niceTicks(B.xmin, B.xmax, Math.max(2, Math.floor((w - 80) / 110)));
      const y0 = yt[0], y1 = yt[yt.length - 1];
      const x0 = B.xmin, x1 = B.xmax === B.xmin ? B.xmin + 1 : B.xmax;
      const px = (x) => L.l + (x - x0) / (x1 - x0) * (w - L.l - L.r);
      const py = (y) => L.t + (1 - (y - y0) / ((y1 - y0) || 1)) * (h - L.t - L.b);
      this.px = px; this.py = py; this.L = L;
      // grid + y labels
      ctx.font = '11px system-ui'; ctx.textBaseline = 'middle'; ctx.textAlign = 'right';
      for (const v of yt) {
        ctx.strokeStyle = css('--line'); ctx.lineWidth = 1; ctx.beginPath();
        ctx.moveTo(L.l, Math.round(py(v)) + .5); ctx.lineTo(w - L.r, Math.round(py(v)) + .5); ctx.stroke();
        ctx.fillStyle = css('--ink-3'); ctx.fillText(this.opts.yFmt(v), L.l - 8, py(v));
      }
      ctx.textAlign = 'center'; ctx.textBaseline = 'top';
      for (const v of xt) { if (v < x0 || v > x1) continue; ctx.fillText(this.opts.xFmt(v), px(v), h - L.b + 8); }
      // marks
      for (const s of this.series) {
        const color = s.color ? css(s.color) || s.color : css('--accent');
        if (s.type === 'scatter') {
          ctx.fillStyle = color; ctx.globalAlpha = s.alpha ?? .55;
          const r = s.x.length > 1500 ? 1.6 : 2.4;
          for (let i = 0; i < s.x.length; i++) {
            if (s.y[i] == null) continue;
            ctx.beginPath(); ctx.arc(px(s.x[i]), py(s.y[i]), r, 0, 7); ctx.fill();
          }
          ctx.globalAlpha = 1;
        } else {
          ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.lineJoin = 'round'; ctx.beginPath();
          let started = false;
          for (let i = 0; i < s.x.length; i++) {
            if (s.y[i] == null || !isFinite(s.y[i])) continue;
            if (!started) { ctx.moveTo(px(s.x[i]), py(s.y[i])); started = true; } else ctx.lineTo(px(s.x[i]), py(s.y[i]));
          }
          ctx.stroke();
        }
      }
      // hover crosshair
      if (this.hover != null) {
        const main = this.series.find(s => s.type !== 'scatter') || this.series[0];
        const i = this.hover, x = px(main.x[i]);
        ctx.strokeStyle = css('--ink-3'); ctx.lineWidth = 1; ctx.setLineDash([3, 3]);
        ctx.beginPath(); ctx.moveTo(x, L.t); ctx.lineTo(x, h - L.b); ctx.stroke(); ctx.setLineDash([]);
        for (const s of this.series) {
          const v = s.y[i]; if (v == null || !isFinite(v)) continue;
          ctx.fillStyle = css('--panel'); ctx.beginPath(); ctx.arc(x, py(v), 5.5, 0, 7); ctx.fill();
          ctx.fillStyle = s.color ? css(s.color) || s.color : css('--accent');
          ctx.beginPath(); ctx.arc(x, py(v), 4, 0, 7); ctx.fill();
        }
      }
    }

    onMove(e) {
      if (!this.px || !this.series.length) return;
      const main = this.series.find(s => s.type !== 'scatter') || this.series[0];
      if (!main || main.x.length < 2) return;
      const rect = this.c.getBoundingClientRect(), mx = e.clientX - rect.left;
      let lo = 0, hi = main.x.length - 1;
      while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (this.px(main.x[mid]) < mx) lo = mid; else hi = mid; }
      const i = Math.abs(this.px(main.x[lo]) - mx) < Math.abs(this.px(main.x[hi]) - mx) ? lo : hi;
      this.hover = i; this.draw();
      const rows = this.series.map(s => s.y[i] == null ? '' :
        `<div class="r"><span>${s.name}</span><b>${this.opts.yFmt(s.y[i])}</b></div>`).join('');
      this.tip.innerHTML = `<div class="t">${this.opts.tipTitle} ${this.opts.xFmt(main.x[i])}</div>${rows}`;
      this.tip.classList.remove('hidden');
      const tw = this.tip.offsetWidth;
      this.tip.style.left = (e.clientX + 16 + tw > innerWidth ? e.clientX - tw - 16 : e.clientX + 16) + 'px';
      this.tip.style.top = (e.clientY - 20) + 'px';
    }
  }

  window.GLChart = { Chart, rolling, fmtNum };
})();

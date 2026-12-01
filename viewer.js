/*
 viewer.js - a zoomable, pannable image viewer on a <canvas>.

 Coordinates: the viewer works in "world" pixels (for the review editor these
 are full-resolution image pixels). The base image may be smaller than the
 world (a preview): baseScale = base pixels per world pixel. When zoomed in
 beyond the base image's detail, an optional tileProvider(x0, y0, w, h, ow,
 oh) is asked (debounced) for a sharper image of the visible region.

 Mouse: wheel = zoom about the cursor; drag = pan; a click without dragging
 is passed to onClick(worldX, worldY). overlay(ctx, toScreen, viewer) draws
 on top (outlines, markers).
*/
class Viewer {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.base = null; this.worldW = 1; this.worldH = 1; this.baseScale = 1;
    this.zoom = 1; this.panX = 0; this.panY = 0;      // screen = world * zoom + pan
    this.overlay = null; this.onClick = null; this.tileProvider = null;
    // Draggable handles (Individual Edit): onPress(wx, wy) returns a handle or
    // null; while dragging a handle, onHandleMove(handle, wx, wy); then onHandleUp(handle).
    this.onPress = null; this.onHandleMove = null; this.onHandleUp = null;
    this.tile = null; this._tileTimer = null; this._tileSeq = 0;
    this._drag = null;
    const ro = new ResizeObserver(() => this.resize());
    ro.observe(canvas.parentElement);
    canvas.addEventListener("wheel", (e) => this._wheel(e), { passive: false });
    canvas.addEventListener("mousedown", (e) => this._down(e));
    window.addEventListener("mousemove", (e) => this._move(e));
    window.addEventListener("mouseup", (e) => this._up(e));
    canvas.addEventListener("contextmenu", (e) => e.preventDefault());
    this.resize();
  }

  resize() {
    const box = this.canvas.parentElement.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const w = Math.max(50, Math.floor(box.width)), h = Math.max(50, Math.floor(box.height));
    if (this._w === w && this._h === h) return;
    const first = !this._w;
    this._w = w; this._h = h;
    this.canvas.width = w * dpr; this.canvas.height = h * dpr;
    this.canvas.style.width = w + "px"; this.canvas.style.height = h + "px";
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    if (first || this._fitted) this.fit(); else this.draw();
  }

  /** Show an image. worldW/worldH: world size; baseScale: image px per world px. */
  setImage(img, worldW, worldH, baseScale = 1, keepView = false) {
    const same = keepView && this.base && this.worldW === (worldW || img.width) && this.worldH === (worldH || img.height);
    this.base = img; this.worldW = worldW || img.width; this.worldH = worldH || img.height;
    this.baseScale = baseScale; this.tile = null; this._tileSeq++;
    if (same) this.draw(); else this.fit();
  }

  clear() { this.base = null; this.overlay = null; this.onClick = null; this.tileProvider = null;
            this.onPress = this.onHandleMove = this.onHandleUp = null;
            this.tile = null; this.draw(); }

  fit() {
    const pad = 12;
    this.zoom = Math.min((this._w - 2 * pad) / this.worldW, (this._h - 2 * pad) / this.worldH);
    this.panX = (this._w - this.worldW * this.zoom) / 2;
    this.panY = (this._h - this.worldH * this.zoom) / 2;
    this._fitted = true;
    this.draw(); this._requestTile();
  }

  zoomBy(f, sx = this._w / 2, sy = this._h / 2) {
    const minZ = 0.5 * Math.min(this._w / this.worldW, this._h / this.worldH);
    const nz = Math.min(Math.max(this.zoom * f, minZ), 8);
    const wx = (sx - this.panX) / this.zoom, wy = (sy - this.panY) / this.zoom;
    this.zoom = nz; this.panX = sx - wx * nz; this.panY = sy - wy * nz;
    this._fitted = false;
    this.draw(); this._requestTile();
  }

  toScreen(x, y) { return [x * this.zoom + this.panX, y * this.zoom + this.panY]; }
  toWorld(sx, sy) { return [(sx - this.panX) / this.zoom, (sy - this.panY) / this.zoom]; }

  draw() {
    const c = this.ctx;
    c.clearRect(0, 0, this._w, this._h);
    if (!this.base) return;
    c.imageSmoothingEnabled = true; c.imageSmoothingQuality = "high";
    c.drawImage(this.base, this.panX, this.panY, this.worldW * this.zoom, this.worldH * this.zoom);
    const t = this.tile;
    if (t && t.img) {
      const [x, y] = this.toScreen(t.x0, t.y0);
      c.drawImage(t.img, x, y, t.w * this.zoom, t.h * this.zoom);
    }
    if (this.overlay) this.overlay(c, (x, y) => this.toScreen(x, y), this);
  }

  // Ask for a sharper image when zoomed in past the base image's detail.
  _requestTile() {
    clearTimeout(this._tileTimer);
    if (!this.tileProvider || !this.base) return;
    if (this.zoom <= this.baseScale * 1.3) { if (this.tile) { this.tile = null; this.draw(); } return; }
    const seq = ++this._tileSeq;
    this._tileTimer = setTimeout(async () => {
      const [x0, y0] = this.toWorld(0, 0), [x1, y1] = this.toWorld(this._w, this._h);
      const X0 = Math.max(0, Math.floor(x0)), Y0 = Math.max(0, Math.floor(y0));
      const X1 = Math.min(this.worldW, Math.ceil(x1)), Y1 = Math.min(this.worldH, Math.ceil(y1));
      if (X1 <= X0 || Y1 <= Y0) return;
      const ow = Math.min(2400, Math.round((X1 - X0) * this.zoom)), oh = Math.min(2400, Math.round((Y1 - Y0) * this.zoom));
      try {
        const r = await this.tileProvider(X0, Y0, X1 - X0, Y1 - Y0, ow, oh);
        if (!r || seq !== this._tileSeq) return;
        const img = await createImageBitmap(new Blob([r.jpg], { type: "image/jpeg" }));
        if (seq !== this._tileSeq) return;
        this.tile = { x0: r.x0, y0: r.y0, w: r.w, h: r.h, img };
        this.draw();
      } catch (e) { /* a missing tile only means less detail */ }
    }, 220);
  }

  _wheel(e) {
    if (!this.base) return;
    e.preventDefault();
    const r = this.canvas.getBoundingClientRect();
    this.zoomBy(e.deltaY < 0 ? 1.25 : 1 / 1.25, e.clientX - r.left, e.clientY - r.top);
  }
  _world(e) { const r = this.canvas.getBoundingClientRect(); return this.toWorld(e.clientX - r.left, e.clientY - r.top); }
  _down(e) {
    if (!this.base) return;
    let handle = null;
    if (e.button === 0 && this.onPress) handle = this.onPress(...this._world(e));
    this._drag = { x: e.clientX, y: e.clientY, px: this.panX, py: this.panY, moved: false, button: e.button, handle };
  }
  _move(e) {
    const d = this._drag;
    if (!d) return;
    if (d.handle) {
      d.moved = true;
      if (this.onHandleMove) this.onHandleMove(d.handle, ...this._world(e));
      this.draw();
      return;
    }
    if (Math.abs(e.clientX - d.x) + Math.abs(e.clientY - d.y) > 4) d.moved = true;
    if (d.moved) {
      this.panX = d.px + e.clientX - d.x; this.panY = d.py + e.clientY - d.y;
      this._fitted = false; this.canvas.style.cursor = "grabbing";
      this.draw();
    }
  }
  _up(e) {
    const d = this._drag;
    this._drag = null;
    this.canvas.style.cursor = "";
    if (!d) return;
    if (d.handle) { if (this.onHandleUp) this.onHandleUp(d.handle); this.draw(); return; }
    if (d.moved) { this._requestTile(); return; }
    if (d.button === 0 && this.onClick) {
      const r = this.canvas.getBoundingClientRect();
      const [wx, wy] = this.toWorld(e.clientX - r.left, e.clientY - r.top);
      this.onClick(wx, wy);
    }
  }
}
if (typeof module !== "undefined") module.exports = { Viewer };

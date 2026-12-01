/*
 store.js - the Corner Assistant's data in the browser (IndexedDB).
 It stays on this computer, in this browser, between visits. Use Export
 bundle for backups and to move it to another computer or to the desktop.
   labels: one record per reviewed indent, key "<image_id>/<indent>":
           { key, image_id, folder, json (label object), patch, norm (PNG bytes) }
   kv:     "model" (JSON text of the trained model), "enabled" (true/false)
*/
const HVStore = (() => {
  let dbp = null;
  function db() {
    if (!dbp) dbp = new Promise((resolve, reject) => {
      const r = indexedDB.open("hv-mapping-tool", 1);
      r.onupgradeneeded = () => {
        r.result.createObjectStore("labels", { keyPath: "key" });
        r.result.createObjectStore("kv");
      };
      r.onsuccess = () => resolve(r.result);
      r.onerror = () => reject(r.error);
    });
    return dbp;
  }
  async function tx(store, mode, fn) {
    const d = await db();
    return new Promise((resolve, reject) => {
      const t = d.transaction(store, mode), s = t.objectStore(store);
      let out;
      Promise.resolve(fn(s)).then((v) => { out = v; });
      t.oncomplete = () => resolve(out);
      t.onerror = () => reject(t.error);
      t.onabort = () => reject(t.error || new Error("Storage write was aborted (browser storage full?)"));
    });
  }
  const req = (r) => new Promise((res, rej) => { r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });
  return {
    async getKV(k) { return tx("kv", "readonly", (s) => req(s.get(k))); },
    async setKV(k, v) { return tx("kv", "readwrite", (s) => { s.put(v, k); }); },
    async allLabels() { return tx("labels", "readonly", (s) => req(s.getAll())); },
    async countLabels() { return tx("labels", "readonly", (s) => req(s.count())); },
    /** Replace all labels of one image (re-saving an image replaces its labels). */
    async putImageLabels(imageId, records) {
      // All inside one request callback, so the transaction never closes half-way.
      return tx("labels", "readwrite", (s) => {
        const r = s.getAllKeys();
        r.onsuccess = () => {
          for (const k of r.result) if (String(k).startsWith(imageId + "/")) s.delete(k);
          for (const x of records) s.put(x);
        };
      });
    },
    async putLabels(records) { return tx("labels", "readwrite", (s) => { for (const r of records) s.put(r); }); },
    async clearLabels() { return tx("labels", "readwrite", (s) => { s.clear(); }); },
  };
})();
if (typeof module !== "undefined") module.exports = { HVStore };

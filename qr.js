// Čtečka QR v prohlížeči (zxing-wasm, sestavení jen pro čtení), náhrada zxing-cpp z Windows.
// Soubor .wasm nese stránka sama (vendor/zxing/), knihovna ho z CDN nestahuje.
//
// Python v prohlížeči nemůže na asynchronní čtečku čekat, proto stránka přečte všechny
// obrázky dávky předem (predctiQr) a Pythonu předá {sha256 PNG: [texty]}. Obrázek, který
// se přečíst nepodařilo, ve slovníku není a kontrola dávky ho bere jako nečitelný.

let modul = null;

/** Připraví čtečku. `wasm` = Uint8Array se zxing_reader.wasm, nebo URL, odkud ho vzít. */
export async function pripravCtecku(wasm) {
  if (modul) return modul;
  modul = await import(new URL("./vendor/zxing/reader/index.js", import.meta.url).href);
  const overrides = wasm instanceof Uint8Array
    ? { wasmBinary: wasm.buffer.slice(wasm.byteOffset, wasm.byteOffset + wasm.byteLength) }
    : { locateFile: () => String(wasm || new URL("./vendor/zxing/zxing_reader.wasm", import.meta.url)) };
  modul.prepareZXingModule({ overrides, fireImmediately: true });
  return modul;
}

/** Texty všech QR kódů v obrázku PNG (Uint8Array). */
export async function prectiQr(png) {
  if (!modul) throw new Error("čtečka QR není připravená");
  const vysledky = await modul.readBarcodes(png, { formats: ["QRCode"], tryHarder: true, maxNumberOfSymbols: 8 });
  return vysledky.filter(v => v.isValid).map(v => v.text);
}

async function sha256(data) {
  const h = await crypto.subtle.digest("SHA-256", data);
  return [...new Uint8Array(h)].map(b => b.toString(16).padStart(2, "0")).join("");
}

/** Přečte obrázky předem: {sha256: [texty]}. Nečitelné vynechá (kontrola je pak nepustí). */
export async function predctiQr(obrazky) {
  const vysl = {};
  for (const png of obrazky) {
    try { vysl[await sha256(png)] = await prectiQr(png); }
    catch (e) { /* nečitelný obrázek do slovníku nepatří */ }
  }
  return vysl;
}

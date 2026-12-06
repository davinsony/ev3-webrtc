// Genera vectores de cifrado con el mismo código que src/remoto/senalizacion.ts de ev3-web (WebCrypto).
// Uso: node protocolo/generar_vectores.mjs > protocolo/vectores.json
import { webcrypto as c } from "node:crypto";
const enc = new TextEncoder();
const hex = (b) => Buffer.from(b).toString("hex");
const casos = [];
for (const [codigo, sobre, ivHex] of [
  ["ABC234", { de: "AAAA", msg: { tipo: "hola", rol: "piloto" } }, "000102030405060708090a0b"],
  ["Z9X7KM", { de: "BBBB", para: "AAAA", msg: { tipo: "oferta", sdp: "v=0\r\nñ" } }, "ffeeddccbbaa998877665544"],
]) {
  const hash = new Uint8Array(await c.subtle.digest("SHA-256", enc.encode(`ev3-web/sala/${codigo}`)));
  const tema = `ev3web/v1/${hex(hash.subarray(0, 12))}`;
  const base = await c.subtle.importKey("raw", enc.encode(codigo), "PBKDF2", false, ["deriveKey"]);
  const clave = await c.subtle.deriveKey({ name: "PBKDF2", salt: enc.encode("ev3-web/clave/v1"), iterations: 200_000, hash: "SHA-256" },
    base, { name: "AES-GCM", length: 256 }, true, ["encrypt", "decrypt"]);
  const iv = Uint8Array.from(Buffer.from(ivHex, "hex"));
  const cif = new Uint8Array(await c.subtle.encrypt({ name: "AES-GCM", iv }, clave, enc.encode(JSON.stringify(sobre))));
  const todo = new Uint8Array(12 + cif.length); todo.set(iv); todo.set(cif, 12);
  casos.push({ codigo, tema, clave: hex(new Uint8Array(await c.subtle.exportKey("raw", clave))), sobre, mensaje: Buffer.from(todo).toString("base64") });
}
console.log(JSON.stringify(casos, null, 2));

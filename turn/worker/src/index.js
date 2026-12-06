/**
 * Entrega credenciales TURN temporales de Cloudflare Realtime a EV3 Web, a los notebooks (Colab) y a Webots.
 *
 *   GET /credenciales  ->  {"iceServers": [{"urls": [...stun...]}, {"urls": [...turn/turns...], "username", "credential"}], "ttl": s}
 *
 * El secreto de la TURN key vive solo aquí (secretos del Worker), nunca llega a la página ni al notebook.
 * Secretos: TURN_KEY_ID, TURN_KEY_TOKEN.  Variables: ORIGENES_PERMITIDOS (separados por comas; vacío = cualquiera),
 * TTL_S (por defecto 14400, máximo 172800), CLAVE_AULA (opcional: si existe se exige `?clave=...`).
 * Opcional: un binding LIMITE (Rate Limiting de Workers) para frenar abusos por IP.
 */
const API = "https://rtc.live.cloudflare.com/v1/turn/keys";
const TTL_MAX = 172800;

function cabeceras(origen, permitidos) {
  const h = { "Content-Type": "application/json", "Cache-Control": "no-store", "Vary": "Origin" };
  if (!permitidos.length) h["Access-Control-Allow-Origin"] = "*";
  else if (permitidos.includes(origen)) h["Access-Control-Allow-Origin"] = origen;
  return h;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const origen = (request.headers.get("Origin") || "").replace(/\/$/, "");
    const permitidos = (env.ORIGENES_PERMITIDOS || "").split(",").map((s) => s.trim().replace(/\/$/, "")).filter(Boolean);
    const h = cabeceras(origen, permitidos);
    const responder = (cuerpo, estado = 200) => new Response(cuerpo === null ? null : JSON.stringify(cuerpo), { status: estado, headers: h });

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: { ...h, "Access-Control-Allow-Methods": "GET, OPTIONS", "Access-Control-Max-Age": "86400" } });
    }
    if (url.pathname !== "/credenciales") return responder({ error: "No existe." }, 404);
    if (request.method !== "GET") return responder({ error: "Usa GET." }, 405);
    if (origen && permitidos.length && !permitidos.includes(origen)) return responder({ error: "Origen no permitido." }, 403);
    if (env.CLAVE_AULA && url.searchParams.get("clave") !== env.CLAVE_AULA) return responder({ error: "Falta la clave del aula." }, 401);
    if (env.LIMITE) {
      const { success } = await env.LIMITE.limit({ key: request.headers.get("CF-Connecting-IP") || "desconocida" });
      if (!success) return responder({ error: "Demasiadas peticiones; espera un minuto." }, 429);
    }
    if (!env.TURN_KEY_ID || !env.TURN_KEY_TOKEN) return responder({ error: "El Worker no tiene configurada la TURN key." }, 500);

    const ttl = Math.min(Math.max(parseInt(env.TTL_S || "14400", 10) || 14400, 60), TTL_MAX);
    const r = await fetch(`${API}/${env.TURN_KEY_ID}/credentials/generate-ice-servers`, {
      method: "POST",
      headers: { Authorization: `Bearer ${env.TURN_KEY_TOKEN}`, "Content-Type": "application/json" },
      body: JSON.stringify({ ttl }),
    });
    if (!r.ok) return responder({ error: `Cloudflare respondió ${r.status}.` }, 502);
    const datos = await r.json();
    return responder({ iceServers: datos.iceServers, ttl });
  },
};

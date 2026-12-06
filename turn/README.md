# TURN para la red de la universidad (Cloudflare Realtime)

La red de EAFIT aísla los equipos y solo deja salir el 443: WebRTC directo falla («ICE failed»). Un servidor **TURN** retransmite el tráfico
por `turns:…:443` (TCP + TLS). Aquí se usa el TURN administrado de **Cloudflare** (1.000 GB gratis al mes; $0,05/GB después) y un Worker
mínimo que entrega credenciales temporales, para que el secreto de la TURN key nunca llegue a la página, a Colab ni a Webots.

```
página / Colab / Webots ──GET /credenciales──► Worker ──(secreto)──► Cloudflare ──► {"iceServers": [...]}
        └────────────── turns:turn.cloudflare.com:443 ──────────────┘
```

Para un servidor propio hay una alternativa con coturn en Docker: `../ev3-web/turn/`.

## Puesta en marcha (una vez)

1. **Crear la TURN key** (panel de Cloudflare → *Realtime* → *TURN Server* → crear). Se muestra un *Key ID* y un *secreto*; el secreto
   aparece **una sola vez**. Usa una key solo para este proyecto (así se revoca sin tocar nada más).
2. **Desplegar el Worker** (desde `turn/worker/`, con Node instalado):
   ```
   npx wrangler login
   npx wrangler secret put TURN_KEY_ID        # pega el Key ID cuando lo pida
   npx wrangler secret put TURN_KEY_TOKEN     # pega el secreto cuando lo pida
   npx wrangler deploy
   ```
   Edita antes `wrangler.toml`: `ORIGENES_PERMITIDOS` con la dirección de tu página (GitLab Pages). Opcional: `CLAVE_AULA`
   (`npx wrangler secret put CLAVE_AULA`) obliga a usar `?clave=…` en la dirección, y el límite por IP (ver el archivo).
3. **Probar desde la red de la universidad** (es la prueba que importa):
   ```
   python herramientas/probar_turn.py https://ev3-turn.<tu-cuenta>.workers.dev/credenciales
   ```
   Debe decir `OK` para `turns:turn.cloudflare.com:443?transport=tcp`.

## Usarlo

- **Página de EV3 Web**: ajuste «URL de credenciales TURN» (pestaña Remoto → Red y servidores), o el enlace de sala con `&turn=<url codificada>`.
- **Colab / notebook**: `Robot("ABC234", turn="https://…/credenciales")` (o la variable de entorno `EV3_TURN`; también la toma del enlace).
- **Webots**: `turn=https://…/credenciales` en el `customData` del robot (o `EV3_TURN` en el entorno de Webots).

## Costos y seguridad

- El control de un robot gasta del orden de 70–150 MB por hora de sesión (estimado: estado de ~2 KB a 10 Hz en las dos direcciones).
- Un endpoint público entrega credenciales a quien lo llame: limita `ORIGENES_PERMITIDOS`, usa `CLAVE_AULA` en el aula y revisa el
  consumo en el panel de Cloudflare. Para cortar el acceso, borra la TURN key en el panel.
- Las credenciales caducan solas (`TTL_S`, 4 h por defecto; máximo 48 h).

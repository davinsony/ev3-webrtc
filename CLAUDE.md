# CLAUDE.md — ev3-webrtc

Paquete Python con la sala WebRTC del EV3: fuente única para el anfitrión (Webots, Puente), el piloto (MCP, Colab) y TURN.
Proyecto hermano de `../ev3-web` (la página TS define el protocolo) y de `../bricklink-studio-to-webots-proto` (kanban F14 con las tarjetas).

- Compatibilidad byte a byte con `ev3-web/src/remoto/*.ts`: no cambiar tema, derivación de clave ni mensajes sin cambiar también la página.
- El anfitrión no depende del Puente: recibe una `Fuente` mínima.
- Licencia MIT; solo dependencias permisivas. Todo en español.
- Pruebas: `.venv\Scripts\python -m pytest` (broker falso local, sin red).

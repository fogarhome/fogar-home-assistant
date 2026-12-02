# Fogar para Home Assistant

Integración de Home Assistant que une tu casa con un [gateway de Fogar](https://github.com/fogarhome/fogar-gateway), esté el gateway en casa o en un servidor.

> En desarrollo (fase I1): alta, emparejamiento y conexión. Todavía no da control del hogar.
> El puente (`/ws/ha`) solo existe en la rama `feature/home-assistant` de fogar-gateway (I0, I2 e I3 hechas, sin publicar). Contra un gateway publicado (5.1.x), el alta funciona pero el sensor de conexión se queda en «desconectado».

## Cómo funciona

- **La conexión la abre Home Assistant** hacia el gateway. No hace falta abrir puertos en casa ni que el gateway llegue a tu Home Assistant.
- Te emparejas con el mismo código de 6 cifras que el resto de dispositivos de Fogar.
- Funciona con cualquier instalación de Home Assistant (OS o Container).

## Instalación (HACS, repositorio personalizado)

1. HACS → menú → *Repositorios personalizados* → `https://github.com/fogarhome/fogar-home-assistant`, categoría *Integración*.
2. Instala **Fogar** y reinicia Home Assistant.
3. *Ajustes → Dispositivos y servicios → Añadir integración → Fogar*.
4. Escribe la dirección del gateway (`host`, `host:puerto` o `https://…`).
5. En el gateway, abre un código (`fogar-gw pair` o el panel web) y escríbelo.

## Fases

| Fase | Qué | Integración | Gateway |
|---|---|---|---|
| I1 | Alta, emparejamiento, conexión saliente con reconexión, sensor de conexión y diagnósticos | Hecha; PR #1 (token de la 5.x) pendiente de mergear. Scope del puente y 4201 hechos (#2) | I0 hecha |
| I2 | Usuario de sistema "Fogar" y túnel de la API WebSocket de Home Assistant | #3, #4 | Hecha |
| I3 | Control desde el gateway e interruptor para cortar el túnel | #5 | Hecha (catálogo, política y registro viven en el gateway) |
| I4 | Clientes de Fogar como entidades, Assist, `notify` y eventos | #6, #7, #8 | `notify` sin endpoint |
| I5 | Descubrimiento automático (zeroconf) y publicación en HACS | #9 | Falta el anuncio mDNS |

El protocolo está en [`docs/protocolo-puente.md`](docs/protocolo-puente.md).

## Desarrollo

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest
```

## Licencia

MIT

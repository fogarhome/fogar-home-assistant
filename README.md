# Fogar para Home Assistant

Integración de Home Assistant que une tu casa con un [gateway de Fogar](https://github.com/fogarhome/fogar-gateway), esté el gateway en casa o en un servidor.

> En desarrollo (fase I1): alta, emparejamiento y conexión. Todavía no da control del hogar.
> Necesita **fogar-gateway 5.0 o posterior**. El puente (`/ws/ha`) aún no existe en el gateway: hoy el alta funciona, pero el sensor de conexión se queda en «desconectado».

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

| Fase | Qué |
|---|---|
| I1 | Alta, emparejamiento, conexión saliente con reconexión, sensor de conexión y diagnósticos |
| I2 | Usuario de sistema "Fogar" y túnel de la API WebSocket de Home Assistant (lectura) |
| I3 | Control desde el gateway e interruptor para cortar el túnel |
| I4 | Clientes de Fogar como entidades, `notify` y eventos |
| I5 | Descubrimiento automático (zeroconf) y publicación en HACS |

El protocolo está en [`docs/protocolo-puente.md`](docs/protocolo-puente.md).

## Desarrollo

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest
```

## Licencia

MIT

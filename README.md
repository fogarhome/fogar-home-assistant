# Fogar para Home Assistant

Integración de Home Assistant que une tu casa con un [gateway de Fogar](https://github.com/fogarhome/fogar-gateway), esté el gateway en casa o en un servidor.

> En desarrollo (I1 a I4 hechas, I5 a medias): alta (también por descubrimiento), puente, túnel de la API de Home Assistant, interruptor para cortarlo, aparatos de Fogar con su sensor de conexión, eventos, agente de Assist y la acción `fogar.announce`. El control de la casa lo decide el gateway.
> Necesita un gateway 5.2 (rama `feature/home-assistant` de fogar-gateway, sin publicar). Contra un gateway 5.1.x, el alta avisa de que el código no da permiso para el puente.

## Cómo funciona

- **La conexión la abre Home Assistant** hacia el gateway. No hace falta abrir puertos en casa ni que el gateway llegue a tu Home Assistant.
- Te emparejas con el mismo código de 6 cifras que el resto de dispositivos de Fogar.
- Funciona con cualquier instalación de Home Assistant (OS o Container).

## Instalación (HACS, repositorio personalizado)

1. HACS → menú → *Repositorios personalizados* → `https://github.com/fogarhome/fogar-home-assistant`, categoría *Integración*.
2. Instala **Fogar** y reinicia Home Assistant.
3. Si el gateway está en tu red, aparece en *Ajustes → Dispositivos y servicios → Descubiertos*: pulsa *Configurar* y salta al paso 5.
4. Si no, *Añadir integración → Fogar* y escribe la dirección del gateway (`host`, `host:puerto` o `https://…`). Sin esquema prueba primero `https://` y luego `http://`. Si el gateway está en tu tailnet con `fogar-gw access setup`, Home Assistant tiene que estar en la tailnet (complemento de Tailscale en HA OS, o Tailscale en el equipo de HA Container) y la dirección es `<equipo>.<tailnet>.ts.net`; por la tailnet no hay descubrimiento.
5. En el gateway, abre un código (`fogar-gw pair` o el panel web) y escríbelo.

## Fases

| Fase | Qué | Integración | Gateway |
|---|---|---|---|
| I1 | Alta, emparejamiento, conexión saliente con reconexión, sensor de conexión y diagnósticos | Hecha (#2) | I0 hecha |
| I2 | Usuario de sistema "Fogar" y túnel de la API WebSocket de Home Assistant | Hecha (#3, #4) | Hecha |
| I3 | Control desde el gateway e interruptor para cortar el túnel | Hecha (#5): interruptor «Acceso de Fogar a la casa» | Hecha (catálogo, política y registro viven en el gateway) |
| I4 | Aparatos de Fogar como dispositivos (con sensor «Conectado»), eventos `fogar_*`, agente de conversación de Assist y acción `fogar.announce` | Hecha (#6, #7, #8) | Hecha (5.2: `say`, `connected`, `device_*`) |
| I5 | Descubrimiento automático (zeroconf) y publicación en HACS | Zeroconf hecho; falta marca, releases, calidad y documentación (#9) | Hecha (5.2: anuncio mDNS) |

El protocolo está en [`docs/protocolo-puente.md`](docs/protocolo-puente.md).

## Hablar por un aparato

```yaml
action: fogar.announce
data:
  device_id: <aparato de Fogar>
  message: La lavadora ha terminado
```

Necesita el permiso `home:announce` (lo propone `fogar-gw pair --type ha`). El aparato tiene que estar conectado, con audio y con los avisos encendidos.

## Desarrollo

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest
```

## Licencia

MIT

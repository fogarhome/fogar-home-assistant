# Fogar para Home Assistant

Integración de Home Assistant que une tu casa con un [gateway de Fogar](https://github.com/fogarhome/fogar-gateway), esté el gateway en casa o en un servidor.

> En desarrollo (I1 a I4 hechas, I5 a medias): alta (también por descubrimiento), puente, túnel de la API de Home Assistant, interruptor para cortarlo, aparatos de Fogar con su sensor de conexión, eventos, agente de Assist y la acción `fogar.announce`. El control de la casa lo decide el gateway.
> Necesita Home Assistant 2026.11.0 o posterior y fogar-gateway 5.2.0 o posterior. Contra un gateway 5.1.x, el alta avisa de que el código no da permiso para el puente.

## Cómo funciona

- **La conexión la abre Home Assistant** hacia el gateway. No hace falta abrir puertos en casa ni que el gateway llegue a tu Home Assistant.
- Te emparejas con el mismo código de 6 cifras que el resto de dispositivos de Fogar.
- Funciona con cualquier instalación de Home Assistant (OS o Container).

## Instalación (HACS, repositorio personalizado)

1. HACS → menú → *Repositorios personalizados* → `https://github.com/fogarhome/fogar-home-assistant`, categoría *Integración*.
2. Instala **Fogar** y reinicia Home Assistant. HACS instala el `fogar.zip` de la release. Para comprobarlo a mano: `gh release download v<versión> -R fogarhome/fogar-home-assistant`, `sha256sum -c SHA256SUMS` y `gh attestation verify fogar.zip -R fogarhome/fogar-home-assistant --signer-repo fogarhome/.github`.
3. Si el gateway está en tu red, aparece en *Ajustes → Dispositivos y servicios → Descubiertos*: pulsa *Configurar* y salta al paso 5.
4. Si no, *Añadir integración → Fogar* y escribe la dirección del gateway (`host`, `host:puerto` o `https://…`). Sin esquema prueba primero `https://` y luego `http://`.
5. En el gateway, abre un código (`fogar-gw pair` o el panel web) y escríbelo.

## Conectar por Tailscale

Si el gateway no está en la misma red que Home Assistant (en un servidor, o en casa pero solo accesible por la tailnet), conecta por Tailscale:

1. Mete Home Assistant en tu tailnet: en HA OS, con el complemento oficial de Tailscale; en HA Container, con Tailscale instalado en el equipo.
2. En el gateway, activa HTTPS en la tailnet con `fogar-gw access setup`. Con eso, el `http://` de la tailnet deja de responder: hay que entrar por `https://`.
3. En *Añadir integración → Fogar*, escribe `<equipo>.<tailnet>.ts.net` (sin esquema: la integración prueba `https://` primero, en el puerto 8004).

Por la tailnet **no hay descubrimiento automático**: el anuncio del gateway usa multicast (mDNS), y Tailscale no lo lleva. La dirección se escribe a mano una sola vez. La conexión la abre siempre Home Assistant hacia el gateway; el gateway no necesita llegar a tu Home Assistant.

## Varios gateways

Puedes añadir más de un gateway: cada uno es una entrada con sus aparatos, su interruptor y su usuario «Fogar». Un mismo gateway no se añade dos veces: se reconoce por su `gateway_id` (desde la 5.2). Si el gateway cambia de IP, Home Assistant **no** la corrige solo: el anuncio mDNS no está autenticado y, si pudiera cambiar la dirección guardada, cualquiera en tu red podría llevarse la clave de la integración. Para cambiarla, añade la integración otra vez escribiendo la dirección nueva (el gateway se reconoce por su `gateway_id` y se actualiza la dirección de la entrada existente, sin volver a emparejar); con un gateway anterior a la 5.2, borra la entrada y vuelve a añadirla. Mejor aún: reserva una IP fija para el gateway. `fogar.announce` manda cada aparato por el gateway al que pertenece.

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

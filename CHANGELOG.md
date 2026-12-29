# Changelog

## [0.6.0](https://github.com/fogarhome/fogar-home-assistant/compare/v0.5.0...v0.6.0) (2026-12-29)

### Features

* **tunnel:** act only on what is exposed to Assist, and forward states faster ([#40](https://github.com/fogarhome/fogar-home-assistant/issues/40)) ([7bac41c](https://github.com/fogarhome/fogar-home-assistant/commit/7bac41c28f0d4dbade7ed00db09310f8688b7076))
* warn when the gateway is reached without encryption ([cc510ea](https://github.com/fogarhome/fogar-home-assistant/commit/cc510eaedb23d54cd4ae94c37394e7d8ee1662b6))

### Bug Fixes

* **binary_sensor:** cap gateway devices and their texts ([9cbbb54](https://github.com/fogarhome/fogar-home-assistant/commit/9cbbb54b7d562dffec35efd1abd4a629ac207bef))
* bound the size of what the gateway sends ([1fdf721](https://github.com/fogarhome/fogar-home-assistant/commit/1fdf72103288af4f6708f2321b78f1bab32f4e75))
* **bridge:** ignore undecodable frames and always stop cleanly ([a3695e7](https://github.com/fogarhome/fogar-home-assistant/commit/a3695e77d4b18cceb8be698170929a35467fbaf0))
* **config_flow:** changing a gateway's address needs a new code ([f50c7ff](https://github.com/fogarhome/fogar-home-assistant/commit/f50c7ff9c5d18fa4a74c3e9f9869a332124b8ece))
* **config_flow:** stop on an invalid certificate instead of retrying without TLS ([3e9cc94](https://github.com/fogarhome/fogar-home-assistant/commit/3e9cc943dc598b0859b6135c9c63d2dfdd882a44))
* **conversation:** give up connecting to the gateway after 10 s ([646b768](https://github.com/fogarhome/fogar-home-assistant/commit/646b76866b11819f6c7c27c6115ff48c87bfcf4a))
* **conversation:** respect the speaker's Home Assistant permissions ([bc880bb](https://github.com/fogarhome/fogar-home-assistant/commit/bc880bbf405a470b5aea141d896a4dcdb72f1f9c))
* **home:** bound the /events reader ([b9a8d0e](https://github.com/fogarhome/fogar-home-assistant/commit/b9a8d0ef87192364fc6e1bfef595a6eebb1c08cc))
* **services:** announce once per device ([3b01b85](https://github.com/fogarhome/fogar-home-assistant/commit/3b01b8535743893997924562fc474aa091590234))
* **services:** check the caller's permissions in fogar.announce ([771f038](https://github.com/fogarhome/fogar-home-assistant/commit/771f03838e54d7b6990d730bc1335275e8ebdce1))
* **switch:** serialise tunnel cuts ([01386e3](https://github.com/fogarhome/fogar-home-assistant/commit/01386e34ef3aed3df4edb76657090a0f79af060d))
* **switch:** the tunnel switch only answers to people ([80f0a6c](https://github.com/fogarhome/fogar-home-assistant/commit/80f0a6c3a365800daefbd1d4f7aa5e75fe80f71a))
* **tunnel:** answer unavailable when a command cannot reach Home Assistant ([1971df1](https://github.com/fogarhome/fogar-home-assistant/commit/1971df13f4315b8af4513577b3ab54c7d276aeb6))
* **tunnel:** drop access tokens from forwarded states ([8a48ab6](https://github.com/fogarhome/fogar-home-assistant/commit/8a48ab6d4283aef593a29ad87b1feb8a71820ad1))
* **tunnel:** limit service calls to one exposed entity ([b7a7488](https://github.com/fogarhome/fogar-home-assistant/commit/b7a7488cc4244c143ae5a9d3bfc2544e2f8b59b2))

### Performance Improvements

* **tunnel:** read HA's messages once and forward unchanged text as is ([48fa489](https://github.com/fogarhome/fogar-home-assistant/commit/48fa489242099326b7702af69f346335078230fe))

## [0.5.0](https://github.com/fogarhome/fogar-home-assistant/compare/v0.4.2...v0.5.0) (2026-12-08)

### Features

* **tunnel:** allow entity registry get_entries and the vacuum actions ([255122d](https://github.com/fogarhome/fogar-home-assistant/commit/255122dc035c87f73d975fdd94c01b417b2210d4))

## [0.4.2](https://github.com/fogarhome/fogar-home-assistant/compare/v0.4.1...v0.4.2) (2026-12-06)

### Bug Fixes

* **hacs:** install from the release's fogar.zip and require HA 2026.11.0 ([33a8b62](https://github.com/fogarhome/fogar-home-assistant/commit/33a8b62ef2cc32a6354a4e7fd8e8a78792fb9f70))

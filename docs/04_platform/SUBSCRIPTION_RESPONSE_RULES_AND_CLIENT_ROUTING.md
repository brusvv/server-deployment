# Subscription Response Rules и маршрутизация клиентов

## Разделяйте два уровня

**Subscription Response Rules (SRR)** — серверное сопоставление HTTP-запроса подписки по заголовкам (например, `User-Agent`, `x-hwid`, `x-device-os`). Правила проверяются сверху вниз; срабатывает первое совпавшее правило. SRR выбирает формат ответа, Template и дополнительные response headers. Это не механизм импорта произвольных клиентских routing rules.

**Client routing** — правила, по которым сам клиент отправляет конкретные домены/IP в `direct`, `proxy` или `block`. Для этого Xray JSON Template может содержать полный объект `routing`, а некоторые клиенты имеют отдельные средства импорта routing lists.

## Новый пресет Server Deployment

Пресет `strict_v2rayn_base64` доступен в меню **Subscriptions & Response Rules**:

- Happ, INCY и RenoarX с валидным `x-hwid` получают `XRAY_JSON` и используют Xray JSON Template.
- v2rayN (по префиксу `User-Agent: v2rayN/`) получает `XRAY_BASE64` без требования `x-hwid`.
- Для правила v2rayN выставлены `responseModifications.ignoreServeJsonAtBaseSubscription = true` и `responseModifications.disableHwidCheck = true`. Первое принудительно сохраняет Base64, даже если глобально включён **Serve JSON at Base Subscription**; второе исключает v2rayN из HWID-проверки, чтобы он продолжал получать подписку без собственного HWID.
- Остальные известные Clash / Sing-box клиенты продолжают использовать соответствующие форматы и HWID-условия существующего строгого пресета.
- Браузерные запросы получают HTML, неподдерживаемые запросы — 404.

Существующий пресет `strict` не меняется. При использовании нового варианта HWID-проверка остаётся для Happ/INCY/RenoarX и соответствующих поддерживаемых клиентов; v2rayN получает Base64 без привязки устройства. Сам переключатель не включает глобальный лимит устройств: настройка HWID device limit остаётся отдельной.

## Что получает v2rayN

`XRAY_BASE64` — это Base64 от списка share URI (`vless://`, `trojan://`, `ss://`), по одной записи на строку. В нём нет Xray JSON-объекта `routing`; сервер не может вложить туда клиентские правила маршрутизации, сохранив этот формат.

У Remnawave также существует response header `routing`, но он предназначен только для Happ и не является способом передать маршруты в v2rayN. Не следует добавлять произвольный custom header с JSON маршрутов в расчёте на то, что v2rayN автоматически его обработает.

## Как передавать routing в v2rayN

В v2rayN предусмотрен отдельный импорт собственных routing rules по URL. Типовой путь в приложении:

1. **Settings → Routing Setting → Advanced Function → Add**.
2. Указать имя набора правил и URL JSON-файла.
3. Выполнить **Import Rules From Subscription URL**, затем сохранить/подтвердить импорт.
4. Выбрать созданный набор в разделе Routing.

Схема v2rayN — JSON-массив правил, например:

```json
[
  {
    "remarks": "Selected domains via proxy",
    "domain": ["domain:example.com"],
    "outboundTag": "proxy",
    "enabled": true
  },
  {
    "remarks": "Private networks direct",
    "ip": ["geoip:private"],
    "outboundTag": "direct",
    "enabled": true
  }
]
```

Имена outbound-тегов должны соответствовать тегам/режимам, которые поддерживает используемая версия v2rayN и выбранный routing profile. Порядок правил важен; более специфичные исключения размещайте выше широких правил.

Практически применяемая схема для этого проекта:

- Remnawave Response Rules адресует Happ/INCY на Xray JSON Template с серверным routing.
- v2rayN получает Base64-ссылки, чтобы импортировать только узлы.
- Отдельный JSON-файл routing rules публикуется по HTTPS и подключается в v2rayN как URL-источник.

Так можно поддерживать один список доменов/IP в проекте и генерировать из него как Xray routing для JSON Template, так и формат правил v2rayN. Но доставка/обновление этого JSON — отдельный канал; SRR и Base64-подписка сами по себе его не синхронизируют.

## Источники и проверенные ограничения

- Remnawave Response Rules: https://docs.rw/learn-en/routing-rules/
- Remnawave Templates: https://docs.rw/learn-en/templates/
- v2rayN custom routing rule schema: https://github.com/2dust/v2rayN/wiki/Description-of-custom-routing-rules
- Community example of importing a routing list by URL: https://github.com/mer30hamid/v2rayN-Routing-Rules-Generator

Перед включением любого нового response preset проверьте реальные User-Agent заголовки используемых версий приложений и протестируйте обновление подписки каждым клиентом.

# MTProto network model

См. подробную схему и таблицу портов в [основном документе](../../../../docs/mtproto-networking.md).

Основные правила:
- Telegram client подключается к публичному MTProto frontend на B.
- HAProxy направляет MTProto path в Telemt backend по текущей конфигурации.
- Telemt самостоятельно устанавливает outbound соединения к Telegram DC infrastructure.
- API и metrics держать на loopback.
- Не считать исторический backend port действующим без проверки.
- Не смешивать Telemt path с A→B Shadowsocks listener.
- Если используется PROXY protocol, его настройка должна совпадать на HAProxy и Telemt.

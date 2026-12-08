# MTProto / Telemt

- [NETWORK_MODEL.md](NETWORK_MODEL.md) — клиентский ingress, Telemt egress, HAProxy port ownership и security.
- MTProto — отдельный proxy process; не требует пары Xray inbound/outbound и не использует A→B Shadowsocks bridge.
- Значения портов из baseline 2026-11-18 являются историческими; сверяйте active HAProxy и Telemt configs перед изменениями.

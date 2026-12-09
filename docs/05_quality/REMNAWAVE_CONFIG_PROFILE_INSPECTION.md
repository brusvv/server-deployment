# Read-only Remnawave Config Profile inspection

The Network Adapter stage can offer a numbered, read-only inspection when the managed Config Profile API token is already configured. The inspector never sends `PATCH`, `POST` or `DELETE` requests.

## Run manually

```bash
sudo python3 lib/remnawave_api.py inspect-config-profile \
  --state-file /var/lib/server-deployment/remnawave/api.json \
  --loopback-host 127.0.0.1 \
  --loopback-port 1443
```

The command retrieves the Config Profile list, asks for its number, then reads the selected profile through:

`GET /api/config-profiles/{uuid}`

It checks the profile's Xray `config.inbounds` and requires exactly one inbound on the selected loopback port with:

- `listen` equal to the configured loopback host (normally `127.0.0.1`);
- `streamSettings.sockopt.acceptProxyProtocol` explicitly set to boolean `true`.

Missing fields, an unsupported response shape, duplicate inbounds on the target port or a mismatched value produce `NOT_READY`. The output includes the selected profile name/UUID, its assigned Node names/country codes, and the small set of inbound fields needed for diagnosis; it does not dump the full Xray config or credentials.

## What PASS means — and does not mean

A PASS means the selected Config Profile's stored API representation contains the expected loopback inbound settings. It does **not** prove that:

- the Node has pulled/reloaded that profile;
- the Xray process is listening on the expected loopback address and port;
- HAProxy owns public TCP/443 or sends a PROXY header;
- end-to-end client traffic works.

The Network Adapter stage therefore still returns its manual hand-off status after inspection. Redeploy/restart the Node only as part of the planned cutover, then verify the live listener before enabling HAProxy.

This is a single-node adapter check. It does not require `addVirtualHostAsOutbound`; that directive is not a generic prerequisite for a one-node setup without a load balancer/cascade.

The API endpoint and response fields follow the Remnawave Python SDK's Config Profiles controller and DTO contract: `GET /config-profiles/{uuid}` returns a profile with `config` and `inbounds`. See the [controller](https://github.com/remnawave/python-sdk/blob/production/remnawave/controllers/config_profiles.py) and [DTO model](https://github.com/remnawave/python-sdk/blob/production/remnawave/models/config_profiles.py).

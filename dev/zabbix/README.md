# Zabbix test stack

A Zabbix 7.0 LTS server, frontend and database, for testing the unbork
media type (`docs/examples/zabbix/`). For local Docker only.

```bash
docker compose -f dev/zabbix/compose.yaml up -d
```

- Frontend: http://localhost:8090, user `Admin`, password `zabbix` (the
  image's default; this stack is throwaway).
- Server trapper port: 10051.

## Raise a test problem

1. Import the media type and set it up as in
   `docs/examples/zabbix/README.md`, with `unbork_url` pointing at a
   **test** unbork reachable from the container.
2. Create a host whose name matches a host named "test" in unbork, with a
   trapper item (key `test.value`, numeric) and a trigger
   `last(/<host>/test.value)>0`, severity High.
3. Send a value that fires it, then one that clears it:

```bash
docker run --rm --network unbork-zabbix_default zabbix/zabbix-agent:alpine-7.0-latest \
  zabbix_sender -z server -s <host> -k test.value -o 1
# ...and later -o 0
```

The problem appears in unbork under Alerts, and the recovery resolves the
same row.

```bash
docker compose -f dev/zabbix/compose.yaml down -v   # remove it all
```

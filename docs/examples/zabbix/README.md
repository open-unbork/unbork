# Zabbix → unbork

`unbork-media-type.yaml` is a Zabbix webhook media type that sends each
problem, and its recovery, to unbork's alert intake at
`/api/webhooks/alerts/zabbix`. Written for Zabbix 7.0 LTS; it uses only
long-standing macros, so 6.0 LTS is expected to work but is not tested.

## Set it up

1. **Import.** Alerts › Media types › Import, choose
   `unbork-media-type.yaml`.
2. **Fill in the parameters** of the imported "unbork" media type:
   - `unbork_url`: the address of unbork, for example
     `https://unbork.example.com`.
   - `unbork_token`: `[alerts] webhook_token` from `unbork.toml`. It must
     be at least 32 characters before an alert may change a host (an
     action or a full-auto fix); a shorter one still records alerts.
   - `hmac_secret`, `hmac_header`, `hmac_timestamp_header`: only when
     `[alerts] webhook_hmac_secret` is set in `unbork.toml`, which then
     applies to Zabbix as it does to Grafana. Copy the secret and the two
     header names from there (`webhook_hmac_header`,
     `webhook_hmac_timestamp_header`; leave the timestamp header empty when
     unbork's is). Left empty, nothing is signed, and with a secret set
     unbork answers 401 "Invalid or missing signature".
   - `zabbix_url`: set the global macro `{$ZABBIX.URL}` to your Zabbix
     frontend address, or write the address in here. It keeps alerts from
     two Zabbix servers apart.
3. **Enable** the media type.
4. **A user to send as.** Give a user (a dedicated one is clearest) the
   "unbork" media with any send-to value, and read access to the host
   groups whose problems unbork should see.
5. **An action.** Alerts › Actions › Trigger actions: a new action with
   the conditions you want, and in each of **Operations**, **Recovery
   operations** and **Update operations** "Send message" to that user via
   "unbork". The recovery operation resolves the alert in unbork; update
   operations (acknowledgements, comments) are sent but recorded as
   nothing.
6. **Test.** The media type's **Test** button sends a made-up event; fill
   in at least `event_id`, `event_name`, `event_value` = 1 and
   `event_timestamp` (epoch seconds). It appears under Alerts in unbork.

On unbork, turn on `alerts.intake_enabled`. Alerts › Handling lists the
Zabbix path and when its last alert arrived.

## What unbork makes of an event

| Zabbix | unbork |
|---|---|
| Not classified, Information | `info` |
| Warning, Average | `warning` |
| High, Disaster | `critical` |

The Zabbix name is kept in the label `zabbix_severity`. The host is
matched by `{HOST.HOST}` (label `hostname`), then by `{HOST.IP}` (label
`instance`), against unbork's host names and addresses.

**Event tags become labels.** Tag a trigger `unbork_action` = `<action
key>` to run that action (it must be on Alerts › Handling's list), or
`unbork_ai` = `true` to have the assistant investigate, exactly as the
same Grafana labels would. Anyone who can tag a trigger can ask for that,
the same trust as editing a Grafana alert rule; the list of actions alerts
may run still decides. A tag cannot override the alert's name, severity
or host: tags naming a host label (`hostname`, `instance`,
`unbork_hostname` and the like) are dropped, and only `{HOST.HOST}` and
`{HOST.IP}` say which host an event is about.

## Trying it locally

`dev/zabbix/` in the repository starts a throwaway Zabbix 7.0 to test
against.

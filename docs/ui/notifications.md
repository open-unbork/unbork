# Email notifications

**Path:** `/notifications` — Settings · Integrations · **Email**, or
**Email notifications…** in the account menu behind your avatar.

unbork can email you when an alert fires, when the assistant is waiting
for you to approve a change, when that request is about to expire or has
expired, and when a full-auto alert investigation has changed a host. Each
is opt-in, per person.

Without it, an alert at three in the morning or a change parked waiting
for a decision reaches nobody unless they happen to have unbork open — and
an approval request nobody sees simply expires.

The page has four parts: the mail server, unbork's own address, your
subscriptions, and a log of what was sent. A banner at the top says why
nothing is being sent, while anything is missing.

---

## Setting it up

### 1. The mail server

| Field | Notes |
|---|---|
| **send email** | The master switch. While off, nothing is even queued — so turning it on later does not deliver a backlog of alerts that stopped mattering hours ago. Anything still queued when you switch it off is dropped and logged as such. |
| **smtp server**, **port** | Your provider's submission server, or a relay on the LAN. |
| **security** | **STARTTLS** (usually port 587), **TLS from the start** (usually 465), or **None** — for a relay on the same machine or a trusted LAN only. Changing it moves the port to the usual one, unless you typed a port of your own. The server's certificate is verified against the system trust store. |
| **username**, **password** | Blank username for a relay that needs no login. The password is encrypted at rest and never sent back to the browser: the field shows that one is stored, blank keeps it, and **remove the stored password** clears it. |
| **from address** | A plain address such as `unbork@example.com`. Domains like `home.arpa` and `.lan` are fine — whether the server will send as that address is the server's decision, and the test tells you. |

**Send test** sends one email with what is in the form, saved or not, to
the address beside it (yours if blank), and shows the server's own answer
— `535 5.7.8 Username and Password not accepted`, `could not connect:
Connection refused`, a TLS error — rather than "failed". A blank password
uses the stored one, so changing the port of a working setup does not
mean retyping it.

Gmail and Microsoft 365 want an app password rather than your account
password, and STARTTLS on 587.

### 2. unbork's address

`notifications.public_url` — for example `https://unbork.example.com`.
Every notification links back to the page it is about, and **nothing is
sent while this is empty**. unbork does not guess its own address from a
web request's `Host` header: most notifications are not triggered by a
browser at all, and where one is, that header is whatever the client sent
— a link built from it is a phishing link waiting for someone to choose
the host. A message that cannot be sent for this reason is marked failed
in the log with that explanation.

The mail server and this address also serve password resets: the
**Forgot password?** link on the sign-in page mails its link through them,
built from `notifications.public_url`, and sends nothing while either is
missing (see [Admin](admin.md#forgot-password)). Those emails go out
directly and are not in the log below, because the link in them is a live
credential and the log keeps message bodies.

### 3. What you want to hear about

Under **your notifications**, tick what you want, then **Save**. This
only ever changes your own subscriptions, and email goes to the address
you sign in with.

| Event | When it is sent |
|---|---|
| **Alert fired** | A new firing alert is recorded, from the [Grafana webhook or the Alertmanager poll](alerts.md). Repeats of the same firing are not sent again. |
| **Approval requested** | The [assistant](assistant.md#approving-a-change) wants to change a host and has paused for a decision: the host, the exact command, its stated reason, why the classifier calls it a change, and when the request expires. |
| **Approval about to expire** | A request is still undecided `notifications.approval_expiry_warning_hours` (default 2) before it expires. Once per request; `0` turns it off. |
| **Approval expired** | Nobody decided in time; the session continued without the change. |
| **Actions run by alerts** | Once unbork has [judged](alerts.md#afterwards) a run an alert's `unbork_action` label started: whether the action fixed the alert, did not, or failed, and whether the alert was handed to the AI. |
| **Action run failed** | An action run ended `failed` or `partial`, whether a [schedule](scheduled-actions.md), a person or an alert started it. One message per run: the action, the target, how it was started, the run's error, up to ten failed hosts with the reason each failed, and every host whose rollback was kept for someone to confirm (a quiesced one stays closed to users until then). Not sent for a succeeded or cancelled run. A run an alert started can also send **Actions run by alerts**; the two are separate subscriptions. |
| **Sync failed** | A sync to a host finished with one or more modules in error, whatever started it (a person, a schedule, a post-run sync) and including a sync unbork's sweeper ended because its worker died. One message per sync: the host, the job, the modules in error and the error. A sync refused because the host is [protected](hosts.md) sends nothing. |
| **Drift detected** | A periodic [drift check](drift-detection.md) found a module out of sync that was not out of sync before. A host that stays drifted is not mailed again on every sweep, and at most one message is sent per host and module per day even if it flaps. Getting back in sync sends nothing. |
| **Certificate expiry** | A [managed CA certificate](hosts.md) (one assigned to a host or group) expires in 30, 7 or 1 days, or has expired. Checked hourly; one message at each of those four points. Certificates set to *absent* are not checked. |
| **Automatic fixes** | Two messages per fix. First, when a [full-auto alert investigation](alerts.md#full-auto-safeguards) changed its host: each command it ran and whether it succeeded, the snapshot taken before each, and the opening of its report. Sent however the session ended — a session that restarted a service and then hit its time limit still restarted the service — and not sent when it changed nothing. Then, once unbork has [checked the fix](alerts.md#checking-the-fix-and-rolling-back): whether it worked, did not, or made the host worse, and whether the host was rolled back. |

**Nothing in an email can approve anything.** Approving happens in
unbork, signed in. A link that ran a root command would make your inbox a
credential.

---

## How sending works

Notifications are written to an outbox in the same database transaction
as whatever caused them — a rolled-back approval leaves no email about a
request that does not exist — and a background task sends them **once a
minute**.

**Everything due for one person in that minute is one email.** An alert
storm becomes one message a minute listing what fired, not one message
per alert. The first 20 items appear in full; the rest are listed by
subject.

**Failures are retried** after 1, 2, 4, 8 and 16 minutes; after the sixth
attempt the message is given up on. A server that refuses one recipient
does not stop the others.

Delivery is at least once: if unbork is stopped between the server
accepting a message and unbork recording that, the message is sent again
on the next run. A duplicate is the better failure than a lost one.

Text that came from outside unbork — alert labels and annotations,
commands the model proposed, its reasons, report text — passes through
the same credential redaction as the assistant's transcript before it is
put in an email, because an email is stored in places unbork does not
control.

## The log

**recent notifications** lists the last hundred messages: when each was
queued, to whom, its subject, and whether it was sent, is waiting to be
retried (with the server's last answer), or failed for good. This is
where to look when someone did not get an email. Message bodies are not
shown.

Sent and failed records are kept for `logging.run_retention_days`
(default 90), like run history.

---

## Settings

| Setting | Default | Effect |
|---|---|---|
| `notifications.public_url` | empty | unbork's address, for links. Required — see above. |
| `notifications.approval_expiry_warning_hours` | `2` | How long before an approval request expires to warn about it (0 = never). |

Both are edited on this page. The mail server itself is not an
`ai.*`-style setting but its own record, so that its password can be
stored encrypted and never returned by the settings API.

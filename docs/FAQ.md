# Frequently asked questions

**English** · [فارسی](FAQ.fa.md)

**Is FlexVPN a hosted service?**
No. You install it on your own server. Every installation is independent: your bot, owner,
database, cards, provider credentials, domains and backups. Nothing is shared with other operators.

**Is it free and open source?**
No license has been granted yet. The repository is publicly visible, but until the owner
publishes a license all rights are reserved.

**Which servers are supported?**
Ubuntu 22.04 and 24.04 LTS on amd64 were tested. arm64 and other distributions are accepted
with a warning but are untested; on non-Ubuntu systems install Docker yourself first.

**Can I install it on a server that already runs Xray, 3x-ui, PasarGuard, Marzban or a website?**
Yes. The preflight shows exactly what is shared and the installer never stops or reconfigures
other services. If port 443 is taken, FlexVPN can use another HTTPS port such as 8443. See
[Installing on a busy server](installation/README.md#15-installing-on-a-busy-server).

**Does FlexVPN need its own PostgreSQL/Redis on the host?**
No. It runs its own PostgreSQL and Redis containers, reachable only inside its Docker network.
An existing host database is not touched and does not conflict.

**Why must I press START in my bot before installing?**
Telegram bots cannot start a private chat with someone who never started them. Pressing START
lets the bot message you once FlexVPN runs. It does not configure anything by itself.

**Can I use a bot that another program already uses?**
Not at the same time. Telegram delivers updates to one consumer. Stop the other program (and
remove its webhook) or create a new bot. FlexVPN refuses a bot already used by another FlexVPN
instance on the same server.

**Why are the server tools in English while the bot and Admin are Persian?**
By requirement: customers and admins use the Persian Telegram bot and Flex OS; the server
command line is English only. The installation guides exist in both languages.

**Do I need the Android SMS gateway?**
No. Without it every receipt is reviewed manually by an authorized admin. With it, matching
deposits can be confirmed automatically (ambiguous cases still go to review).

**Is PasarGuard required to install?**
No. Provider credentials can be added later, and provider changes stay off until you enable them
after testing a non-production node.

**Can I change the domains or the owner later?**
Not with the current version: the first-install wizard fixes the owner and both origins. A
server migration restore can move an instance with its identity to a new server.

**How do I move to a new server?**
`sudo flexvpn backup create` and `backup export` on the old server; install FlexVPN on the new
one; `backup import` the file and `restore <id> --allow-other-instance` (the id that
`backup import` prints, ending in `-imported`); point DNS to the new server. Reconcile payments
made in between.

**Will an update lose my data?**
An update takes a verified backup first, migrates forward and checks health before reopening
the bot. It never downgrades. A restore is only done when you run it explicitly.

**What does uninstall remove?**
By default only the application (containers, images, its proxy file); data stays and `repair`
brings it back. A purge (typed confirmation) deletes this instance's data; shared software such
as Docker or Caddy is never removed.

**How much memory and disk does it use?**
Measured idle: about 1.0–1.1 GiB RAM for one instance (without the bot running). The
installation used about 3.6 GB of disk for images and build cache. Database growth depends on
your usage; keep backups off the server.

**Can I run two independent shops on one server?**
Yes: install twice with different instance names, bots, domains and ports.

**Where do I report a security problem?**
Privately, as described in [SECURITY.md](../SECURITY.md). Not in a public issue.

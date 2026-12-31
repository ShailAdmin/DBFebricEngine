"""Linux servers. Vulnerabilities come from the distribution's own list of security updates, so a fix that was
carried back into an older version number is not reported by mistake."""

from __future__ import annotations

import datetime as dt
import re

from . import Row, bad, good
from . import check as _check

UP, IN, NET, SYS = "Updates and vulnerabilities", "Sign-in and accounts", "Network", "System"
RISKY = {21: "FTP", 23: "Telnet", 111: "RPC", 445: "file sharing", 512: "rexec", 513: "rlogin", 514: "rsh", 873: "rsync", 1433: "SQL Server", 1521: "Oracle", 2049: "NFS", 2375: "Docker without a password", 3306: "MySQL",
         5432: "PostgreSQL", 5601: "Kibana", 5900: "VNC", 6379: "Redis", 9200: "Elasticsearch", 11211: "Memcached", 27017: "MongoDB"}
# End of free security updates, from the distributions' own calendars.
ENDS = {("ubuntu", "14.04"): "2019-04-30", ("ubuntu", "16.04"): "2021-04-30", ("ubuntu", "18.04"): "2023-05-31", ("ubuntu", "20.04"): "2025-05-31", ("ubuntu", "22.04"): "2027-04-30", ("ubuntu", "24.04"): "2029-04-30",
        ("debian", "9"): "2022-06-30", ("debian", "10"): "2024-06-30", ("debian", "11"): "2026-08-31", ("debian", "12"): "2028-06-30", ("centos", "6"): "2020-11-30", ("centos", "7"): "2024-06-30", ("centos", "8"): "2021-12-31",
        ("rhel", "7"): "2024-06-30", ("rhel", "8"): "2029-05-31", ("rhel", "9"): "2032-05-31", ("almalinux", "8"): "2029-03-01", ("almalinux", "9"): "2032-05-31", ("rocky", "8"): "2029-05-31", ("rocky", "9"): "2032-05-31",
        ("amzn", "1"): "2023-12-31", ("amzn", "2"): "2026-06-30", ("amzn", "2023"): "2029-06-30"}


def check(id, title, severity, area, **kw):
    return _check("srv-" + id, title, severity, area, provider="server", scope="account", **kw)


def missing(p, part: str):
    raise p.Failed("NotReported", "The server could not report this.")


@check("updates", "All security updates are installed", "high", UP, why="These holes are public. Attackers scan the internet for servers that have not closed them yet.",
       fix=["Try the updates on a test server if you have one.", "Install them, and restart the server when the kernel or a basic library was updated.", "Turn on automatic security updates, so that this stays done."],
       cli="sudo apt-get update && sudo apt-get upgrade     # Debian, Ubuntu\nsudo dnf upgrade --security                     # Red Hat, Amazon Linux, Rocky, AlmaLinux\nsudo zypper patch --category security           # SUSE")
def updates(p):
    if (apt := p.lines("apt")) is not None:
        if not apt or apt[0] != "fresh":
            raise p.Failed("Stale", "The server could not refresh its package list, so it does not know its updates.")
        for line in apt[1:]:
            m = re.match(r"Inst (\S+) (?:\[([^\]]+)\] )?\((\S+) ([^)]*)\)", line)
            if m and "security" in m[4].lower():
                yield Row(False, m[1], m[1], f"Installed: {m[2] or 'unknown'}. Fixed in: {m[3]}.", title=f"{m[1]} has a security update", fix=f"sudo apt-get install --only-upgrade {m[1]}" if re.fullmatch(r"[\w.+:-]+", m[1]) else "")
    elif (rpm := p.lines("rpm")) is not None:
        if not rpm or rpm[0] != "fresh":
            raise p.Failed("Stale", "The server could not refresh its package list, so it does not know its updates.")
        found: dict[str, dict] = {}
        for line in rpm[1:]:
            words = line.split()
            if len(words) < 3 or not re.match(r"^[A-Z][\w:.-]*\d", words[0]):
                continue
            package = next((w for w in words[1:] if re.search(r"-\d.*\.(x86_64|aarch64|noarch|i686|ppc64le|s390x)$", w)), "")
            m = re.match(r"(.+?)-(\d.*)\.\w+$", package)
            if m:
                level = next((s for s, w in (("critical", "critical"), ("high", "important"), ("medium", "moderate"), ("medium", "medium"), ("low", "low")) if w in line.lower()), "high")
                f = found.setdefault(m[1], {"level": level, "version": m[2], "ids": []})
                f["ids"].append(words[0])
                f["version"] = m[2]
                if ("critical", "high", "medium", "low").index(level) < ("critical", "high", "medium", "low").index(f["level"]):
                    f["level"] = level
        for name, f in found.items():
            yield Row(False, name, name, f"Fixed in: {f['version']}. Notices: {', '.join(dict.fromkeys(f['ids'][:6]))}.", title=f"{name} has a security update", severity=f["level"], fix=f"sudo dnf upgrade {name}" if re.fullmatch(r"[\w.+-]+", name) else "")
    elif (zyp := p.lines("zypper")) is not None:
        if not zyp or zyp[0] != "fresh":
            raise p.Failed("Stale", "The server could not refresh its package list, so it does not know its updates.")
        for line in zyp[1:]:
            c = [x.strip() for x in line.split("|")]
            if len(c) >= 5 and "security" in c and "needed" in c:
                level = next((s for s, w in (("critical", "critical"), ("high", "important"), ("medium", "moderate"), ("low", "low")) if w in c), "high")
                yield Row(False, c[1], c[1], f"{c[-1]}", title=f"{c[1]} is missing", severity=level)
    else:
        raise p.Failed("NoManager", "No package manager that this service knows was found.")
    yield good("packages")


@check("end-of-life", "The operating system still gets security updates", "critical", UP, why="After that date nobody closes new holes any more, and the check for updates finds nothing because there are none.",
       fix=["Plan a move to a current version. A new server beside the old one is safer than an upgrade in place.", "Until then, take the server off the internet, or buy the distribution's extended support and accept this finding."])
def end_of_life(p):
    os = p.pairs("os", "=")
    name, version = os.get("id", ""), os.get("version_id", "")
    ends = ENDS.get((name, version)) or ENDS.get((name, version.split(".")[0]))
    if not ends:
        raise p.Failed("Unknown", f"This service does not know until when {os.get('pretty_name') or 'this system'} gets updates.")
    day = dt.date.fromisoformat(ends)
    yield bad("system", f"{os.get('pretty_name')} got its last free security updates on {day.day} {day:%B %Y}.", p.account_name) if day < dt.date.today() else good("system")


@check("auto-updates", "Security updates are installed automatically", "medium", UP, why="Attacks often start within days of a fix. Nobody updates by hand that fast, every time.",
       fix=["Debian and Ubuntu: install unattended-upgrades and turn it on.", "Red Hat, Amazon Linux and others: install dnf-automatic, set apply_updates = yes, and start its timer."],
       cli="sudo apt-get install unattended-upgrades && sudo dpkg-reconfigure -plow unattended-upgrades\nsudo dnf install dnf-automatic && sudo systemctl enable --now dnf-automatic-install.timer")
def auto(p):
    apt, rpm = p.lines("apt-auto"), p.lines("rpm-auto")
    if apt is None and rpm is None:
        missing(p, "auto")
    yield good("updates") if any('"1"' in x for x in apt or []) or "enabled" in (rpm or []) else bad("updates", "Automatic security updates are off.", p.account_name)


@check("restart", "The server runs with its newest updates", "medium", UP, why="An updated kernel or library only protects after a restart.", fix=["Restart the server in a quiet hour."], cli="sudo reboot")
def restart(p):
    yield bad("restart", "A restart is waiting.", p.account_name) if "yes" in (p.lines("reboot") or []) else good("restart")


# ---- signing in -------------------------------------------------------------------------
def ssh(p) -> dict[str, str]:
    return p.pairs("sshd", " ")


@check("ssh-root", "Nobody signs in over SSH as root with a password", "high", IN, why="Every attacker knows the name root, so only the password is left to guess. It also hides who did what.",
       fix=["Make sure you have another account with sudo, and test it in a second window.", "Set PermitRootLogin no in a file in /etc/ssh/sshd_config.d, then reload SSH."], cli="echo 'PermitRootLogin no' | sudo tee /etc/ssh/sshd_config.d/10-root.conf && sudo sshd -t && sudo systemctl reload ssh || sudo systemctl reload sshd")
def ssh_root(p):
    if c := ssh(p):
        yield bad("sshd", "PermitRootLogin is yes.", p.account_name) if c.get("permitrootlogin") == "yes" else good("sshd")


@check("ssh-passwords", "SSH only accepts keys", "medium", IN, why="Passwords can be guessed from anywhere the port is open. Keys cannot.",
       fix=["Copy your public key to the server and test it in a second window.", "Set PasswordAuthentication no and KbdInteractiveAuthentication no, then reload SSH."], cli="ssh-copy-id USER@{name}")
def ssh_passwords(p):
    if c := ssh(p):
        yield bad("sshd", "Passwords are accepted.", p.account_name) if "yes" in (c.get("passwordauthentication"), c.get("permitemptypasswords")) else good("sshd")


@check("ssh-ciphers", "SSH does not offer weak encryption", "low", IN, why="Old ciphers and checksums can be attacked by somebody who records the connection.",
       fix=["Remove Ciphers and MACs lines from the SSH settings, so that the safe defaults apply.", "Check that old programs can still connect, then reload SSH."])
def ssh_ciphers(p):
    if c := ssh(p):
        weak = [x for x in (c.get("ciphers", "") + "," + c.get("macs", "")).split(",") if re.search(r"3des|arcfour|blowfish|cast128|-cbc|hmac-md5|hmac-sha1(-|$)|umac-64", x) and not x.startswith("umac-64") and x not in ("hmac-sha1-etm@openssh.com", "hmac-sha1")]
        yield bad("sshd", f"Offers {', '.join(weak[:5])}.", p.account_name) if weak else good("sshd")


@check("empty-passwords", "Every account needs a password", "critical", IN, why="Anybody who reaches a sign-in prompt gets in with only the name.", fix=["Lock the account if nobody uses it.", "Otherwise set a password."], cli="sudo passwd -l {name}")
def empty(p):
    names = p.lines("empty")
    for n in names or []:
        yield bad(n, "The account has an empty password.")
    if not names:
        yield good("accounts")


@check("second-root", "Only root has root's number", "high", IN, why="A second account with user ID 0 is root under another name. It is a common way for an intruder to stay.",
       fix=["Find out who made the account and what for.", "Give the person a normal account with sudo, and delete this one."])
def second_root(p):
    extra = [n for n in p.lines("uid0") or missing(p, "uid0") if n != "root"]
    for n in extra:
        yield bad(n, "The account has user ID 0.")
    if not extra:
        yield good("accounts")


@check("old-hashes", "Passwords are stored with a modern method", "medium", IN, why="Old MD5 and DES hashes can be turned back into the password in minutes.", fix=["Ask the person to set the password again. The system then stores it the modern way."], cli="sudo passwd --expire {name}")
def hashes(p):
    names = p.lines("weakhash")
    for n in names or []:
        yield bad(n, "The password is stored with MD5 or DES.")
    if not names:
        yield good("accounts")


@check("sudo", "Administrators type their password for sudo", "low", IN, why="Without it, a program that runs as this person can become root unnoticed. Cloud images set this for their first account, because it has no password. Accept the finding there.",
       fix=["Give the account a password.", "Edit the line with visudo and take out NOPASSWD, or allow only the exact commands that need it."])
def sudo(p):
    rows = [x for x in p.lines("sudo") or [] if re.search(r"NOPASSWD:\s*ALL", x)]
    for x in rows:
        yield bad(x[:200], x[:200], x.split()[0])
    if not rows:
        yield good("sudo")


# ---- network ------------------------------------------------------------------------------
@check("open-ports", "Databases and old services only listen inside", "high", NET, why="These services are not built for strangers. If the firewall in front fails, they are open. The report cannot see firewalls outside the server.",
       fix=["If only this server uses the service, set it to listen on 127.0.0.1.", "Otherwise allow only the servers that need it in the firewall, and accept the finding.", "Remove services nobody uses."], cli="sudo ss -ltnp")
def ports(p):
    rows = p.lines("listen")
    if rows is None:
        missing(p, "listen")
    seen = {}
    for x in rows:
        w = x.split()
        if len(w) >= 4:
            address, _, port = w[3].rpartition(":")
            local = address.strip("[]").split("%")[0]
            if port.isdigit() and int(port) in RISKY and not local.startswith("127.") and local not in ("::1", "::ffff:127.0.0.1"):
                seen[int(port)] = (local, "".join(re.findall(r'\(\("([^"]+)"', x)[:1]))
    for port, (at, program) in sorted(seen.items()):
        yield bad(str(port), f"{RISKY[port]} listens on {'all addresses' if at in ('0.0.0.0', '*', '::') else at}{f', program {program}' if program else ''}.", f"Port {port}")
    if not seen:
        yield good("ports")


@check("firewall", "A firewall runs on the server", "medium", NET, why="It limits the damage when the network's firewall has a wrong rule, or when another server in the same network is taken over.",
       fix=["Allow SSH first, so that you do not lock yourself out.", "Allow the ports your visitors need, then turn the firewall on.", "If a cloud security group does this job, accept the finding."], cli="sudo ufw allow OpenSSH && sudo ufw enable\nsudo systemctl enable --now firewalld")
def firewall(p):
    rows = p.lines("firewall") or []
    on = any(r == "Status: active" or r == "running" or re.fullmatch(r"(nft-rules|iptables-input) [1-9]\d*", r) for r in rows)
    yield good("firewall") if on else bad("firewall", "No rule keeps anything out.", p.account_name)


@check("kernel-network", "Network settings of the kernel are safe", "low", NET, why="These old network features let others on the network redirect or fake traffic.",
       fix=["Write the settings into a file in /etc/sysctl.d and load them."], cli="printf 'net.ipv4.conf.all.accept_redirects=0\\nnet.ipv4.conf.all.accept_source_route=0\\nnet.ipv4.tcp_syncookies=1\\n' | sudo tee /etc/sysctl.d/60-network.conf && sudo sysctl --system")
def sysctl_net(p):
    c = p.pairs("sysctl", "=")
    wrong = [k for k, v in (("net.ipv4.conf.all.accept_redirects", "0"), ("net.ipv4.conf.all.accept_source_route", "0"), ("net.ipv4.tcp_syncookies", "1")) if c.get(k, v) not in (v, "")]
    yield bad("sysctl", f"Not safe: {', '.join(f'{k}={c[k]}' for k in wrong)}.", p.account_name) if wrong else good("sysctl")


# ---- system ---------------------------------------------------------------------------------
@check("kernel", "Protections of the kernel are on", "medium", SYS, why="These settings make it much harder to turn a small flaw into full control.", fix=["Write the settings into a file in /etc/sysctl.d and load them."],
       cli="printf 'kernel.randomize_va_space=2\\nfs.protected_symlinks=1\\nfs.protected_hardlinks=1\\n' | sudo tee /etc/sysctl.d/60-kernel.conf && sudo sysctl --system")
def kernel(p):
    c = p.pairs("sysctl", "=")
    wrong = [k for k, v in (("kernel.randomize_va_space", "2"), ("fs.protected_symlinks", "1"), ("fs.protected_hardlinks", "1")) if c.get(k, v) not in (v, "")]
    yield bad("sysctl", f"Not safe: {', '.join(f'{k}={c[k]}' for k in wrong)}.", p.account_name) if wrong else good("sysctl")


SAFE = {"/etc/passwd": 0o644, "/etc/group": 0o644, "/etc/shadow": 0o640, "/etc/gshadow": 0o640, "/etc/ssh/sshd_config": 0o644, "/etc/crontab": 0o644}


@check("file-rights", "Only root can change important files", "high", SYS, why="Whoever can write to these files can give themselves root.", fix=["Set the owner to root and the rights as shown below.", "Find out what changed them. Often it is an installer that used chmod 777."],
       cli="sudo chown root {name}\nsudo chmod o-w,g-w {name}")
def files(p):
    for x in p.lines("modes") or missing(p, "modes"):
        mode, owner, name = x.split(" ", 2)
        loose = int(mode, 8) & ~SAFE.get(name, 0o644) & 0o777
        yield bad(name, f"Rights are {mode}, owner is {owner}.") if loose or owner != "root" else good(name)
    for name in p.lines("worldwrite") or []:
        yield bad(name, "Everybody on the server can change this file.")


@check("mandatory-access", "SELinux or AppArmor is on", "medium", SYS, why="They keep a program that was taken over inside its own files.", fix=["Turn it on in permissive or complain mode first, and look at the log for a week.", "Then switch to enforcing."], cli="sudo setenforce 1     # SELinux, until the next restart. For good: SELINUX=enforcing in /etc/selinux/config\nsudo aa-enforce /etc/apparmor.d/*     # AppArmor")
def mac(p):
    rows = p.lines("mac") or []
    yield good("mac") if "selinux Enforcing" in rows or any(re.fullmatch(r"apparmor [1-9]\d*", r) for r in rows) else bad("mac", "Neither of them protects this server.", p.account_name)


@check("time", "The clock is kept right", "low", SYS, why="With a wrong clock, logs cannot be compared and certificates fail.", fix=["Install and start chrony."], cli="sudo systemctl enable --now chronyd || sudo systemctl enable --now systemd-timesyncd")
def clock(p):
    yield good("time") if "active" in (p.lines("time") or []) else bad("time", "No time service runs.", p.account_name)


@check("audit", "An audit log is kept", "low", SYS, why="auditd records sign-ins, changes of rights and use of sudo in a way that programs cannot fake.", fix=["Install auditd and start it.", "Send its log to another server."], cli="sudo apt-get install auditd || sudo dnf install audit\nsudo systemctl enable --now auditd")
def audit(p):
    yield good("audit") if "active" in (p.lines("audit") or []) else bad("audit", "auditd does not run.", p.account_name)


@check("docker", "Nobody becomes root through Docker", "medium", SYS, why="Whoever may use the Docker socket can start a container that owns the whole server.", fix=["Take people out of the docker group, and let them use sudo or rootless Docker.", "Never share the socket with a container."], cli="sudo gpasswd -d USER docker")
def docker(p):
    rows = p.lines("docker") or []
    if rows and rows[0].isdigit():
        members = [n for r in rows[1:] for n in r.split(",") if n]
        open_ = int(rows[0], 8) & 0o002
        yield bad("docker", "Everybody can use the Docker socket." if open_ else f"In the docker group: {', '.join(members[:6])}.", p.account_name) if open_ or members else good("docker")

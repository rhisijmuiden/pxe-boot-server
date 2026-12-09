"""Run the app in dev mode with demo data for the documentation screenshots (tools/docs-screenshots/README.md)."""
import os, sys, time, random, shutil
from pathlib import Path
root = Path(os.environ.get("DEMO_DIR", "/tmp/pxedemo")); shutil.rmtree(root, ignore_errors=True)
os.environ.update({"PXE_DEV": "1", "PXE_DATA_DIR": str(root/"data"), "PXE_SRV_DIR": str(root/"srv"),
    "PXE_LOG_DIR": str(root/"log"), "PXE_NGINX_LOG": str(root/"log/access.log"), "PXE_ETC_DIR": str(root/"etc")})
(root/"log").mkdir(parents=True); (root/"log/access.log").write_text("")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app import config, db, isos, auth, answers, live
db.migrate()

def tree(iso_id, files):
    for rel, size in files.items():
        p = config.MNT_DIR/str(iso_id)/rel; p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "wb") as f: f.truncate(size)

def add(rel, size_gb, files):
    p = config.ISO_DIR/rel; p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "wb") as f: f.truncate(int(size_gb*1024**3))
    i = isos.add_file(rel); tree(i, files); isos.process(i); return i

M = 1024**2
win = {"sources/boot.wim": 600*M, "boot/bcd": 32*1024, "boot/boot.sdi": 3*M, "bootmgr": 400*1024,
       "setup.exe": 100*1024, "sources/install.wim": 5000*M}
w11 = add("Windows/Win11_24H2_English_x64.iso", 5.8, win)
w25 = add("Windows/Windows_Server_2025_x64.iso", 5.1, win)
ub = add("Linux/ubuntu-24.04.3-live-server-amd64.iso", 3.1, {"casper/vmlinuz": 15*M, "casper/initrd": 70*M})
deb = add("Linux/debian-13.2.0-amd64-netinst.iso", 0.75, {"install.amd/vmlinuz": 9*M, "install.amd/initrd.gz": 40*M, "dists/trixie/Release": 1000})
rocky = add("Linux/Rocky-10.1-x86_64-dvd1.iso", 9.8, {"images/pxeboot/vmlinuz": 14*M, "images/pxeboot/initrd.img": 120*M, ".treeinfo": 100, "images/install.img": 900*M})
pve = add("Proxmox/proxmox-ve_9.1-1.iso", 1.6, {"proxmox/x": 1, "boot/linux26": 14*M, "boot/initrd.img": 60*M, ".cd-info": 0})
(config.MNT_DIR/str(pve)/".cd-info").write_text("PRODUCT='pve'\n")
isos.process(pve)
pbs = add("Proxmox/proxmox-backup-server_4.1-1.iso", 1.3, {"proxmox/x": 1, "boot/linux26": 14*M, "boot/initrd.img": 55*M})
cz = add("Tools/clonezilla-live-3.3.0-33-amd64.iso", 0.5, {"live/vmlinuz": 8*M, "live/initrd.img": 50*M, "live/filesystem.squashfs": 400*M})
mt = add("Tools/mt86plus_7.20_64.iso", 0.02, {})
gp = add("Tools/gparted-live-1.7.0-8-amd64.iso", 0.6, {"live/vmlinuz": 8*M, "live/initrd.img": 40*M, "live/filesystem.squashfs": 450*M})

uid = auth.create_user("reinder", "demo-demo-123", name="Reinder", email="admin@example.com", role="admin", lang="en")
auth.create_user("helpdesk", "demo-demo-123", name="Helpdesk", email="helpdesk@example.com", role=auth.ROLES[-1], lang="nl")
db.set_setting("server_name", "pxe-rhis-01")
db.set_setting("server_ip", "192.168.10.20")
db.set_setting("menu_title", "RHIS Network Boot")
db.set_setting("menu_default", "local")
db.set_setting("smtp", {"host": "smtp.example.com", "port": 587, "security": "starttls", "verify": True,
    "username": "pxe@example.com", "password": "x", "from_addr": "pxe@example.com", "from_name": "PXE Boot Server",
    "reply_to": "", "notify_to": "it@example.com", "notify_upload": True, "notify_install": True})
db.set_setting("proxmox", {"host": "https://pve3.example.lan:8006", "token_id": "root@pam!pxe", "secret": "x",
    "verify": False, "node": "pve3", "storage": "local-lvm", "bridge": "vmbr0"})

a1 = answers.save(None, "Windows 11 Pro – kantoor", w11, {"hostname": "WS-OFFICE", "win_user": "Admin", "win_disk": "wipe"})
a2 = answers.save(None, "Ubuntu server – standaard", ub, {"hostname": "ubuntu-srv", "username": "beheer"})
a3 = answers.save(None, "Debian 13 – webserver", deb, {"hostname": "web01", "software": "server"})
now = time.time()
g1 = db.run("INSERT INTO machine_groups(name,prefixes,iso_id,answer_id,mode,created) VALUES(?,?,?,?,?,?)",
            "Proxmox VMs", "52:54:00", ub, a2, "default", now)
g2 = db.run("INSERT INTO machine_groups(name,prefixes,iso_id,answer_id,mode,created) VALUES(?,?,?,?,?,?)",
            "Werkplekken kantoor", "", w11, a1, "once", now)
for mac, name, iso, ans, mode, gid in [("a8:5e:45:12:9c:01", "WS-OFFICE-01", None, None, "once", g2),
        ("a8:5e:45:12:9c:02", "WS-OFFICE-02", None, None, "once", g2),
        ("bc:24:11:7a:00:13", "web01", deb, a3, "always", None),
        ("00:1e:67:aa:41:90", "NAS-recovery", cz, None, "default", None)]:
    db.run("INSERT INTO machines(mac,name,iso_id,answer_id,mode,created,group_id,last_seen) VALUES(?,?,?,?,?,?,?,?)",
           mac, name, iso, ans, mode, now, gid, now - random.randint(100, 90000))

rows = {r["id"]: r for r in isos.list_isos()}
hosts = [("a8:5e:45:12:9c:01", "192.168.10.51", "efi", "WS-OFFICE-01", w11),
         ("bc:24:11:7a:00:13", "192.168.10.60", "efi", "web01", deb),
         ("52:54:00:3b:11:aa", "192.168.10.71", "pcbios", "ubuntu-srv", ub),
         ("00:1e:67:aa:41:90", "192.168.10.80", "efi", "nas", cz),
         ("a8:5e:45:12:9c:02", "192.168.10.52", "efi", "WS-OFFICE-02", w11)]
for d in range(14):
    for _ in range(random.randint(3, 12)):
        mac, ip, plat, hn, iso = random.choice(hosts)
        ts = now - d*86400 - random.randint(0, 80000)
        for ev in ("boot", "menu", "iso"):
            db.run("INSERT INTO boot_events(ts,mac,ip,platform,hostname,iso_id,iso_name,answer_id,event) VALUES(?,?,?,?,?,?,?,?,?)",
                   ts, mac, ip, plat, hn, iso, rows[iso]["name"], None, ev)
daily = {time.strftime("%Y-%m-%d", time.localtime(now - d*86400)): random.randint(8, 60)*1024**3 for d in range(14)}
db.set_setting("traffic_daily", daily)

# downloads list
db.run("INSERT INTO downloads(catalog_id,name,url,filename,folder,size,received,status,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)",
       "truenas", "TrueNAS SCALE 25.10", "https://download.truenas.com/x.iso", "TrueNAS-SCALE-25.10.iso", "Tools",
       1900*M, 1210*M, "downloading", now, now)

db.set_setting("onboarding", False); db.set_setting("interfaces", ["eth0"])
print("seeded", flush=True)

from app import main
import uvicorn

def fake_live():
    time.sleep(2)
    cl = [("192.168.10.51", "a8:5e:45:12:9c:01", "efi", "WS-OFFICE-01", w11, "Windows 11 Pro – kantoor", "installer", 0.82),
          ("192.168.10.71", "52:54:00:3b:11:aa", "pcbios", "ubuntu-srv", ub, "Ubuntu server – standaard", "loading", 0.47),
          ("192.168.10.80", "00:1e:67:aa:41:90", "efi", "", None, "", "menu", 0),
          ("192.168.10.60", "bc:24:11:7a:00:13", "efi", "web01", deb, "Debian 13 – webserver", "done", 1.0)]
    while True:
        for ip, mac, plat, hn, iso, an, ph, frac in cl:
            r = rows.get(iso) if iso else None
            c = live.touch(ip, ph, mac=mac, platform=plat, arch="x86_64", hostname=hn, manufacturer="ASUSTeK",
                           product="PRIME B760M", iso_id=iso, iso_name=r["name"] if r else "", answer_name=an)
            c["expected"] = 700*M if r else 0; c["sent"] = int(c["expected"]*frac) ; c["speed"] = random.uniform(60, 110)*M if ph in ("loading","installer") else 0
        live.BANDWIDTH.append((time.time(), random.uniform(1, 4)*M, random.uniform(70, 115)*M))
        time.sleep(1)

import threading
for k in range(120):
    live.BANDWIDTH.append((time.time()-120+k, random.uniform(1, 4)*M, abs(random.gauss(80, 25))*M))
threading.Thread(target=fake_live, daemon=True).start()
uvicorn.run(main.app, host="127.0.0.1", port=8099, log_level="warning")

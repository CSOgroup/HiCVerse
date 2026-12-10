# VM: HiGlass data from S3

The VM reads everything from the HiCVerse S3 bucket with the **read-only** key (`hicverse-r`);
nothing on the VM mounts neutrino or the NAS for these files.

| files | how the VM gets them |
|---|---|
| `.mcool` maps (1.4 TB) | streamed by hgapi from `samples/maps/mcool/` (`tilesets/s3_cooler.py`, `HG_MCOOL_FROM_S3=yes`) |
| beddb tracks (2.2 GB, SQLite) | copied to local disk by `hg_tracks_sync.sh` (nightly timer) |
| HiGlass registry (`db.sqlite3`) | local (`HG_STATE_DIR`), unchanged |
| release-1 `uploads/` tilesets | still from `HG_DATA_DIR` (NAS) until decided |

Prerequisite: the data disk mounted at `/srv/hvdata` (see `data/notes/vm_tmp_instructions.org`).

## 1. Read-only key, once

```bash
sudo mkdir -p /etc/hicverse
sudo install -m 600 -o "$USER" /dev/null /etc/hicverse/s3-ro.env
cat > /etc/hicverse/s3-ro.env <<'EOF'
AWS_ACCESS_KEY_ID=<hicverse-r access key>
AWS_SECRET_ACCESS_KEY=<hicverse-r secret key>
S3_ENDPOINT=<S3 endpoint URL>
S3_BUCKET=<HiCVerse bucket name>
EOF
```

## 2. rclone + the sync script

```bash
sudo dnf install -y epel-release && sudo dnf install -y rclone     # or the static binary from rclone.org
sudo install -D -m 755 scripts/vm/hg_tracks_sync.sh /opt/hicverse/hg_tracks_sync.sh
mkdir -p /srv/hvdata/hg_media /srv/hvdata/hg_s3_cache
/opt/hicverse/hg_tracks_sync.sh --dry-run      # lists what it would copy, writes nothing
/opt/hicverse/hg_tracks_sync.sh                # ~10 s: 1,040 beddb -> /srv/hvdata/hg_media/beddb
```

Tested on neutrino (2026-12-02): 1,040 files in 7 s, a second run copies nothing, files
identical to the NAS copies served today, and the read-only key cannot write (403).

## 3. Nightly timer

```bash
sed "s/REPLACE_WITH_DEPLOY_USER/$USER/" scripts/vm/hicverse-hg-tracks-sync.service \
  | sudo tee /etc/systemd/system/hicverse-hg-tracks-sync.service >/dev/null
sudo cp scripts/vm/hicverse-hg-tracks-sync.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now hicverse-hg-tracks-sync.timer
systemctl list-timers hicverse-hg-tracks-sync.timer
journalctl -u hicverse-hg-tracks-sync.service     # output of the runs
```

Run it on demand after a release: `sudo systemctl start hicverse-hg-tracks-sync.service`.

## 4. Point hgapi at it (`.env.prod`), then restart only HiGlass

```bash
# already there for chromAPI (reused by HiGlass):
#   S3HV_BUCKET, S3HV_ENDPOINT, AWS_HV_PROFILE_R=hicverse-r, AWS_PROFILE_DIR (read-only profile)
MCOOL_PREFIX=samples/maps/mcool/        # downloads AND HiGlass; only after the copy email
HG_MCOOL_FROM_S3=yes                    # HiGlass's own switch; only after the copy email
HG_BEDDB_HOST_DIR=/srv/hvdata/hg_media/beddb   # only after hg_tracks_sync.sh has run once
HG_S3_CACHE_HOST_DIR=/srv/hvdata/hg_s3_cache
HG_S3_CACHE_MAX_GB=20                   # per worker; total cache <= WORKERS x 20 GB (default 4 x 20)

# production uses BOTH compose files: the prod file holds the HTTPS routes, TLS and middlewares.
# Without it the recreated container loses its public route (and /api, /hg answer with the page HTML).
sudo docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file .env.prod up -d --build higlass-api
```

SELinux (Rocky): if hgapi gets "permission denied" on these folders, label them once:
`sudo chcon -Rt container_file_t /srv/hvdata` (new files inherit the label).

## Cache size

The S3 block cache cannot grow without bound: each worker checks its folder at most once a
minute and, above `HG_S3_CACHE_MAX_GB` (real disk use), closes its S3 maps and empties it; the
next view of a sample reopens from S3 (~1 s, once). At container start leftover folders are
wiped, and a worker's folder is removed when it exits. Flushes are logged to
`$HG_STATE_DIR/log/hgs.log` (`grep "cap, flushing"`). Check the disk with
`du -sh /srv/hvdata/hg_s3_cache`.

## Safety in the script

- refuses to sync from an empty S3 prefix; deletes at most 50 local files per run (`MAX_DELETE`)
- lock file: two runs never overlap
- files are written under a temp name and renamed, so open beddb handles are not disturbed
- exit status is rclone's, so a failed sync shows as failed in `systemctl status`

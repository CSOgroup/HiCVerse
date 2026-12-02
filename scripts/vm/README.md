# VM: HiGlass data from S3

The VM reads everything from the HiCVerse S3 bucket with the **read-only** key (`hicverse-r`);
nothing on the VM mounts neutrino or the NAS for these files.

| files | how the VM gets them |
|---|---|
| `.mcool` maps (1.4 TB) | streamed by hgapi from `samples/maps/mcool/` (`tilesets/s3_cooler.py`, `HG_MCOOL_S3_URL`) |
| beddb tracks (2.2 GB, SQLite) | copied to local disk by `hg_tracks_sync.sh` (nightly timer) |
| HiGlass registry (`db.sqlite3`) | local (`HG_STATE_DIR`), unchanged |
| release-1 `uploads/` tilesets | still from `HG_DATA_DIR` (NAS) until decided |

Prerequisite: the data disk mounted at `/srv/hv_data` (see `data/notes/vm_tmp_instructions.org`).

## 1. Read-only key, once

```bash
sudo mkdir -p /etc/hicverse
sudo install -m 600 -o "$USER" /dev/null /etc/hicverse/s3-ro.env
cat > /etc/hicverse/s3-ro.env <<'EOF'
AWS_ACCESS_KEY_ID=<hicverse-r access key>
AWS_SECRET_ACCESS_KEY=<hicverse-r secret key>
EOF
```

## 2. rclone + the sync script

```bash
sudo dnf install -y epel-release && sudo dnf install -y rclone     # or the static binary from rclone.org
sudo install -D -m 755 scripts/vm/hg_tracks_sync.sh /opt/hicverse/hg_tracks_sync.sh
mkdir -p /srv/hv_data/hg_media /srv/hv_data/hg_s3_cache
/opt/hicverse/hg_tracks_sync.sh --dry-run      # lists what it would copy, writes nothing
/opt/hicverse/hg_tracks_sync.sh                # ~10 s: 1,040 beddb -> /srv/hv_data/hg_media/beddb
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
HG_BEDDB_HOST_DIR=/srv/hv_data/hg_media/beddb
HG_MCOOL_S3_URL=s3://recn-fac-fbm-dbc-gciriell-hicverse/samples/maps/mcool   # after the move from cold/maps_mcool
HG_S3_ENDPOINT=http://scl-s3.unil.ch
HG_S3_ACCESS_KEY=<hicverse-r access key>
HG_S3_SECRET_KEY=<hicverse-r secret key>
HG_S3_CACHE_HOST_DIR=/srv/hv_data/hg_s3_cache

docker compose --env-file .env.prod up -d --build higlass-api
```

SELinux (Rocky): if hgapi gets "permission denied" on these folders, label them once:
`sudo chcon -Rt container_file_t /srv/hv_data` (new files inherit the label).

## Safety in the script

- refuses to sync from an empty S3 prefix; deletes at most 50 local files per run (`MAX_DELETE`)
- lock file: two runs never overlap
- files are written under a temp name and renamed, so open beddb handles are not disturbed
- exit status is rclone's, so a failed sync shows as failed in `systemctl status`

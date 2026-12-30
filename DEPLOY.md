# Bulutta 7/24 çalıştırma

İki yol var. **A (GitHub Actions)** ücretsizdir ve sunucu gerektirmez. **B (VPS/Docker)**
daha sık çekim (ör. her 5 dk) ve Türkiye IP'si gerekiyorsa kullanılır.

---

## A) GitHub Actions (önerilen, ücretsiz)

1. github.com'da yeni bir repo açın (**Private** önerilir).
2. Bu klasörü repoya gönderin:
   ```powershell
   git init
   git add .
   git commit -m "iddaa arşiv"
   git branch -M main
   git remote add origin https://github.com/<kullanici>/<repo>.git
   git push -u origin main
   ```
3. Repo → **Settings → Actions → General → Workflow permissions** → **Read and write permissions** → Save.
4. Repo → **Actions** sekmesi → `iddaa-arsiv` → **Run workflow** ile ilk çalıştırmayı elle başlatın.
   Log'da `[iddaa] ok=True alınan=... geçersiz=0` görmelisiniz.
5. Bundan sonra `.github/workflows/archive.yml` içindeki cron (varsayılan her 30 dk) bilgisayarınız
   kapalıyken de çalışır. Her çalıştırma `data/exports/*.csv` dosyalarını repoya commit eder.

**Kendi bilgisayarınızda sorgulamak için:**
```powershell
git pull
python -m iddaa_arsiv restore-csv
python -m iddaa_arsiv serve
```
(veya Actions → son çalıştırma → Artifacts → `iddaa-arsiv-sqlite` indirip `data/` içine koyun.)

**Kota:** Workflow repo türünü kendisi algılar. Private repo'da ayda 2000 dk ücretsiz: `*/30` tek tur ≈ 1490 dk/ay. Public repo'da dakika sınırsızdır: iş ~5 sa 40 dk sürekli takip yapar ve bitince kendini yeniden başlatır,
`*/10` yapabilirsiniz. GitHub zamanlanmış işleri yoğunlukta birkaç dakika–20 dk geciktirebilir.

**Bilinmesi gereken risk (test edilemedi):** GitHub sunucuları ABD/Avrupa IP'lerinden çalışır.
iddaa.com ileride Türkiye dışı IP'leri engellerse Actions log'unda `HTTP 403` veya
`hiçbir uç noktadan veri alınamadı` görürsünüz; iş kırmızı yanar, GitHub e-posta atar ve repodaki
önceki arşiv bozulmadan kalır. O durumda B yöntemine (Türkiye'de bir VPS) ya da evdeki her zaman
açık bir cihaza (Raspberry Pi vb.) geçin.

---

## B) VPS / Docker + cron veya systemd

Herhangi bir Linux sunucu (Türkiye lokasyonlu bir VPS IP engeli riskini ortadan kaldırır).
Ücretsiz seçenek: Oracle Cloud "Always Free" VM.

### B1) Docker + cron

```bash
git clone https://github.com/<kullanici>/<repo>.git /opt/iddaa-arsiv
cd /opt/iddaa-arsiv
docker build -t iddaa-arsiv .
docker volume create iddaa-data

# Panel (sürekli açık, http://SUNUCU_IP:8000 — dışarı açacaksanız önüne şifreli bir proxy koyun)
docker run -d --name iddaa-panel --restart unless-stopped -p 127.0.0.1:8000:8000 \
  -v iddaa-data:/data iddaa-arsiv

# Toplayıcı: her 5 dakikada bir (crontab -e)
*/5 * * * * docker run --rm -v iddaa-data:/data iddaa-arsiv collect >> /var/log/iddaa-arsiv.log 2>&1
```

### B2) Docker'sız: systemd timer

```bash
sudo useradd -r -m -d /opt/iddaa-arsiv iddaa
sudo -u iddaa git clone https://github.com/<kullanici>/<repo>.git /opt/iddaa-arsiv/app
sudo -u iddaa python3 -m venv /opt/iddaa-arsiv/venv
sudo -u iddaa /opt/iddaa-arsiv/venv/bin/pip install fastapi uvicorn
```

`/etc/systemd/system/iddaa-collect.service`
```ini
[Unit]
Description=iddaa arşiv toplayıcı
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=iddaa
WorkingDirectory=/opt/iddaa-arsiv/app
ExecStart=/opt/iddaa-arsiv/venv/bin/python -m iddaa_arsiv collect
```

`/etc/systemd/system/iddaa-collect.timer`
```ini
[Unit]
Description=iddaa arşiv her 5 dakikada

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
Persistent=true

[Install]
WantedBy=timers.target
```

`/etc/systemd/system/iddaa-panel.service`
```ini
[Unit]
Description=iddaa arşiv paneli
After=network.target

[Service]
User=iddaa
WorkingDirectory=/opt/iddaa-arsiv/app
ExecStart=/opt/iddaa-arsiv/venv/bin/python -m iddaa_arsiv serve --host 127.0.0.1 --port 8000
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now iddaa-collect.timer iddaa-panel.service
journalctl -u iddaa-collect -n 50     # son çalıştırma logu
```

Panele kendi bilgisayarınızdan güvenli erişim: `ssh -L 8000:127.0.0.1:8000 kullanici@SUNUCU_IP`
sonra tarayıcıda http://127.0.0.1:8000

### Yedek
Her `collect` sonrası `data/exports/*.csv` güncellenir ve `data/backups/last_good.sqlite` tutulur.
Günlük ek yedek için crontab: `0 4 * * * cp /opt/iddaa-arsiv/app/data/exports/*.csv /yedek/$(date +\%F)/`

### PostgreSQL'e geçiş
SQL bilinçli olarak sade tutuldu. `db.py` içindeki şemada `INTEGER PRIMARY KEY AUTOINCREMENT` →
`BIGSERIAL PRIMARY KEY`, sorgulardaki `?` → `%s` yapıp `psycopg` bağlantısı vermek yeterlidir;
veriyi taşımak için `data/exports/*.csv` dosyalarını `COPY ... FROM ... CSV HEADER` ile yükleyin.

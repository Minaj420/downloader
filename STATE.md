# Durum — iş akışı: `docs/WORKFLOW.md`
## Şu an
- Mod: Normal; Claude-only döneminden bekleyen GPT incelemesi kapandı.
- Lead/reviewer/implementer tanımı GPT‑6.2 Sol (implementer pasif); Luna/Claude değişmedi. ARCH-A tamam: smoke/kapanış STATE'te; ARCH bayat durumları güncellenir, karar çatışmasında durulur.
- M6 kapandı: kullanıcı Compose smoke ve macOS tam gate; M6 kapsamında plansız v0.1 zorunluluğu yok.
- M6.5 kapandı: metin etiketi, sunum UI ve temel hata metinleri; bu kapsamda plansız v0.1 zorunluluğu yok.
- Uzlaştırma yedek dalı korunur; push yalnız açık kullanıcı talebi ve hedefle.
## Sıradaki iş
- M7-PlexLayout kapandı; kapsamda plansız v0.1 zorunluluğu yok. Önceki homelab Compose/Plex smoke PASS; kullanıcı Unicode düzeltmesinde otomatik testi yeterli buldu. Should-fix: diğer iki FFmpeg timeout testinin marker yarışı ve Retry test adı.
- M6.7 kapandı: kullanıcı Compose kapak 3/3; Clear History 23 kayıt, Library korundu; plansız v0.1 zorunluluğu yok. Should-fix: ARCH §14 eski yalnız-etiket tekrar denemesi.
- v0.1 UI (§59.10) uygulandı; Audio Source Compose 3/3 PASS. Should-fix: SPEC §17 tarih/rozet ve SSE replay testi. SEC-AUDIT: doğrulanmış sürüm engeli yok; takip FFmpeg girdi sınırı, analiz iptali ve sessiz staging temizliği. SEC-04a kapandı: Fedora Compose indirmeler/History PASS; 3 Aralık homelab boşta temiz restart PASS. Sırada §59.12 tam gate ve toplu Compose kabulü.
- Toplu Compose smoke bekliyor: menüsüz algılama/rozet, URL tıklamada tümünü seçme, yapıştırma/Analyze; YouTube Music Audio varsayılanı, Video/kalite geçişi ve yeniden analiz; History tarih-saati (UTC dışı), kesin alan adı rozeti ve kesintisiz sıra; Queue tek açık kart, History paneli ve odak; Activity tekil/koleksiyon doğru yazma satırı, parça numarası, tekrar yok, WAV'da satır yok.
- Bulgu 3a kapandı: Fedora Compose ffprobe 7.1.5; tekil 720p, dikey 1080p; ağ hatalı öğe Retry ile indi (4/4), sıra korundu. Hedefli 817 PASS/1 SKIP, Ruff/mypy ve review temiz; göreli girdi testi should-fix.
- Q3b-2 ve 3c Already exists v0.1 sonrası; güvenli numara ve çözünürlük eki kalır. Aday ve açık review bulguları `wip/already-exists` dalında.
- M6-Q20 kapandı: Compose seçici/Ses PASS, Shorts 4/4, 1080×1920 doğrulandı; tavan dışı yedek otomatik PASS, uygun canlı kaynak yok, kullanıcı kapanışı onayladı. Katalog eşleşmesi (§16) gerekirse önce koleksiyonlarda.
- Q3 `main`'de; deneysel dal M7'yi engellemiyor. Compose Q3 UI PASS: 18/20 önizleme, varsayılan ve iptaller dahil silme, restart sonrası eski önizleme reddi, Library katalog kaydı; düğme geometrisi ve oynatma denenmedi.
- M7-StartupProbe kapandı (28 Kasım macOS Compose smoke PASS). M7-S1 hedefli kontroller ve review temiz.
- M7-S1: Fedora Compose 3/3 PASS. M7-PlexDownload: homelab Compose 4/4 PASS (tarama hariç). 0009 kullanıcı Compose 3/3 PASS. Accepted: doğrulanamayan kopya diskte kalabilir; yayın ile katalog commit'i arasında kesinti olursa Retry dosyaları ezmeden fazladan fiziksel kopya bırakabilir.
- M7-LibraryCopyAPI/Collection yerel `main`'de; 30 Kasım macOS 349 hedefli test, Ruff/mypy ve review PASS, kullanıcı Docker Compose smoke 3/3 PASS. Should-fix: kalıcı koleksiyon Retry entegrasyon testi, SPEC §11/ARCH §19 durum metni ve eski katalog testinde zaman aşımı bağımlılığı.
- M7-LibraryCopyUI: 30 Kasım kullanıcı Docker Compose smoke 4/4 PASS (görünürlük, sıfırlama, tekil, koleksiyon). Should-fix: Plex geçici kaybolursa opt-in temizliği; işaret kaldırma/bekleyen POST testi.
- M7-PlexLayout should-fix: S3 gate sayıları tutarsız. Boşta restart HTTP kapanış zaman aşımı Fedora Compose'da gözlendi, homelab SEC-04a denemesinde görülmedi; kök neden doğrulanmadı. LibraryDelete homelab Compose/Chromium smoke 3/3 PASS.
- M6.5 metin etiketi Compose PASS: Opus/MP3 etiket 2/2, MP3 oynatma, WAV 2/2 uyarısız, Shorts 2/2 oynatma/sıra, ses iptal 1/2 → Retry 2/2 kopyasız. ARCH §14 probe başlığı notu should-fix.
- Accepted (M6.5-T2): düşen/yinelenen TXXX değişmeden reddedilebilir (ID3v2.4 dahil). Should-fix: seek hata ayrıntısı ve ses-önce çoklanmış Ogg testi.
- Toplu UI Compose smoke (28 Kasım) kullanıcı PASS 4/4: gezinme/F5 ve Load more; Details/History Retry ve Cancel; Private öğe seçilemiyor, Select All ve sayaç dışında; ağ hatalı playlist öğesinde Queue detayı ve New Download'da yalnız anlaşılır hata mesajı.
- M6-LastSelection kullanıcı Compose PASS 3/3: F5 sonrası URL/taslak boş, yeniden analizde 720p ve MP4 geri geldi, ses kaynağında varsayılan kullanıldı. Should-fix: aynı sayfada tekrarlanan analiz kimliğiyle tekil MP3 geçiş testi.
- Kullanıcı Compose PASS: Q2 Retry kaldığı yerden tamamlandı; Q3-ACT Activity/Library ve F5 sonrası geçmiş korundu. M6.5-UI-AutoPlatform (28 Kasım) PASS: YouTube → SoundCloud → YouTube etiketleri doğru; SoundCloud parçası indirildi.
## Açık kararlar
- M6.6 güvenilir albüm grubu/ön hazırlık ve çoklu album_artists klasör değeri; M6.7 cover.jpg seçimi açık.
- M6.9 yalnız seçim ekranından kullanıcı isterse; MB/CAA aday, hak/API/embed koşulları o işte netleşecek.
- Mutagen lisansı kişisel kullanıma engel değil; dağıtım uyumu notu sürer. M9 kalite/boyut bekler.
- M7-PlexDownload should-fix: yayında yazma reddini root altında deterministik EACCES ile test et; S2 v0.1 sonrası.
- M6.5 platform ikonları: YouTube Music/Shorts görsel PASS, Other yalnız otomatik test. Lisans/marka doğrulaması ertelendi.
## Açık bulgular
- should-fix: eski conversion durumları (SPEC §8–9, ARCH M6); yeni silme onayında önceki Library refresh uyarısı kalabilir.
- should-fix: collection başarılı convert/caller-cancel testi sleep(0) ile deterministik değil; single başarılı convert+iptal ek testi eksik. Üretim hatası bulunmadı.
- Q3 should-fix: hata zincirinde yol gizleme ve fstat hatasında fd kapanış testi. M9-L tıklanabilirlik ve popup/satır içi genişleme açık.
- New Download adı v0.1'de kalır; K2 v0.2. M6.5-UI-History should-fix: yeniden bağlantıda taşınan panel içindeki klavye odağı kaybolabilir.
- UI-NEW-DOWNLOAD should-fix: Enter/geçersiz URL ve Retry null hint testleri; UI_DIRECTION platform referansları, SPEC §5 View Activity ve §6 akış şeması.
- UI-MEDIA-KIND should-fix: tekil YouTube Music URL + null hint isteği ve iki ses akışında variant seçimi/sıfırlama testleri.
- Kullanıcı Compose smoke PASS (28 Kasım): Preview/kalite 1080×1920; çoklu History/Activity, Retry ve üst panel kapatma. Test takibi: yalnız canlı Activity olayı ve Retry'a uygun toplu fixture.
- network_error/Deno bağı kanıtsız. Analiz +25/hepsi v0.2. Should-fix M6.5-UI-Errors: Queue detayında çocuk hata metni için doğrudan test.
- Fedora Python 3.14: child storage pidfd hedefli test geçti. SEC-04a should-fix: gerçek async SQLite kilit testi, genişletilmiş/LOCKED kod testi, sıfır/negatif yoklama ayarında pozitif hata beklemesi.
- should-fix: child Skip Existing Activity uyarısı yok; ayrı lifecycle/transaction işi. Queue satırsız kayıp Retry yanıtı + polling testi açık.
- should-fix: modelsiz implement resume CLI hatasının belgelenmesi ve izleyici partial-line testinin deterministikliği açık; restart/model reload ve farklı-rol resume izolasyonu kanıtsız.
- should-fix: lead.md eski bootstrap referansı.
- Takip: scripts/claude-agent.py review prompt'unu yeni review sınıf sınırıyla eşitle; ARCH §59 zamanlaması erteleme kararı öncesinden.
- should-fix: geniş git diff/log izinleri --output seçeneğini dışlamıyor; yalnız salt-okunur biçimler kullanılır, config bakımı ayrı.
- gh PR wildcard'ları repo/hedef/body-file sınırını sağlamaz; açık repo/base/head ve düz metin body kullanılmalı.
- Canlı slash yüklenmesi ve tüm ask/deny/yol dışı izin sınırları doğrulanmış değil.
- Teknik takip: non-root UID/GID→M7/S1 ayrı Opus işi; yt-dlp sabitleme, Python3.12 CI.
## Son gate
- 2026-11-28 macOS Docker Desktop/Linux VM Q3 smoke: Storage 3/3 PASS (harf duyarlı test bind'leri), API 3/3 PASS (named volume, host bind yok; kullanıcı sonucu). Homelab doğrulanmadı; fail-closed koruma desteklenen kurulumda yanlış ret verebilir.
- 2026-11-19 kullanıcı Fedora Compose runtime6 PASS: Deno2.9.8/yt-dlp2026.10.26/EJS0.8.0 algılandı; UI video PASS.
- Network script/Q19 son tek-satır/tekrarsız/detail≤500 PASS; eski audio restart BLOCKED sonucu aşıldı.
- 2026-11-20 kullanıcı Compose video/Original restart PASS20s: failed, Exit0/OOMyok, shutdown, retryable, recovery.
- 2026-11-17 kullanıcı Fedora Compose Q18 PASS: single/collection5.5s, idle0.8s, Exit0/OOMfalse, exec doğrulandı.
- Mix4 sabit seçim/completed korundu, auto-resume yok, Retry46→48; MKV VP9/Opus200s tam decode kullanıcı PASS.
- Host RPM Fusion FFmpeg smoke 23 PASS/0 SKIP; container libx264 ayrıca görüldü. Sonraki skip'i bildir.
- 2026-12-02 M6.7 gate 8/8 PASS: yerel Linux 7 kontrol (frontend 427 test, kontrast 20/20); kullanıcı Linux Docker Python 3.12 tam pytest 3921 geçti/3 atlandı/4 uyarı. Compose smoke ayrı.
## Bilinen riskler
- Accepted: YouTube'da aynı gerçek başlık ve eksik availability yanlışlıkla elenebilir. Queue Retry hatası yüzey kaybolunca tekrar seslendirilebilir.
- Accepted: smoke idle kontrolü atomik değil; testte başka iş başlatılmaz; kullanıcı ağ/restart kurtarma PASS.
- Accepted: Original remux EXIT_STATUS içindeki disk/izin hatası genel uyarıda kalabilir (PRODUCT_SPEC §14).
- Accepted: commit anında iptal canlı child uyarısını kaçırabilir; kayıt DB'de kalır, Activity sorgusu veya cursorla replay'den erişilir.
- Accepted: private staging lstat/FFmpeg açılışı, stat/unlink ve inode'a yerinde yazma mutlak race koruması değil; eski token'lı çıktılar cleanup'a kadar disk kullanır.
- Accepted: kill sonrası 5 sn reap + en fazla 1 sn waiter drain; D-state garantisi yok,
  ek iptaller özgün kesintiyi değiştirmez; process-group kapsam dışı.
- Accepted: eski snapshot AAC/profil bilgisi düzeltilmedi; MPEG 69/6b/40.34 layer belirsiz;
  eksik/bozuk/diğer H.264 ve interlaced copy her cihazda uyumlu olmayabilir.
  Kaynak etiketi doğrulanmaz; timeout 3600 sn. Bozuk profil DTO/SSE'yi bozabilir; sessiz Original fallback yok.
- Gerçek ağ/container kurtarma denendi; collection remux ve dönüşüm iptali kullanıcı smoke'unda denenmedi.
- M6.2 containment planlama anında; nested yazmadan önce writer kök/parent doğrulamalı;
  root içi symlink davranışı TOCTOU koruması değil. Container root, yt-dlp pinsiz; hard link gerekli.
- Claude izinleri OS sandbox değil; built-in plugin'ler kalır, log kaynak metni içerebilir;
  izleyiciyi kapatmak işi durdurmaz, ana çağrı açık kalmalı.
- Accepted: Delete File stat/unlink penceresi, bazı terminal parent retryable alanları,
  ertelenmiş cancel 404/event temizliği; Elisa M4A sorunu oynatıcıya özgü.
- Accepted: HTTP5s iptali, Compose30s ve migration stop kurtarma sınırı. Q3 §59: sistemik SQLite COMMIT hatasında taze okuma yok, 500 dönülür ve sonraki işler korunur; kayıt kaldıysa Retry baştan başlayabilir. DB düzelince yeni Clear önizlemesi; kod işi yeniden açılmaz.
- Accepted (M7-StartupProbe): probe stat→unlink penceresinde yabancı dosya silinebilir; attacker already has write access; random probe name, deleted immediately.
- Starlette httpx→httpx2 deprecation uyarısı: şimdi iş değil, bağımlılık bakımında ele alınacak.
